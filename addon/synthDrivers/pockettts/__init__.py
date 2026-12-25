# Pocket TTS voice for Linda.
#
# Pocket TTS (Kyutai) is a small neural voice that runs on the processor. It
# needs PyTorch and its own Python, which Linda cannot load, so this driver
# starts worker.py with the Python of the installed pocket-tts program and
# talks to it through pipes (the protocol is described in worker.py). The
# model is loaded once, when the voice is chosen, and stays loaded.
#
# Pocket TTS has no speed or pitch of its own. Rate, pitch and volume are
# done here with Sonic (libsonic.so, next to this file), the library NVDA
# uses for its rate boost.
import ast
import ctypes
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import threading
import time
from collections import OrderedDict

import config
import nvwave
import synthDriverHandler
from logHandler import log
from speech.commands import BreakCommand, CharacterModeCommand, IndexCommand, PitchCommand

_HERE = os.path.dirname(os.path.abspath(__file__))
_WORKER = os.path.join(_HERE, "worker.py")
_SONIC = os.path.join(_HERE, "libsonic.so")
# Voices of the person's own: recordings of clear speech (10 to 30 seconds),
# or .safetensors files made by "pocket-tts export-voice". Each file is one
# voice, named after the file.
_VOICES_DIR = os.environ.get("POCKETTTS_VOICES_DIR") or os.path.join(
	os.path.expanduser("~"), ".local", "share", "pocket-tts-voices"
)
# Voices that come with the add-on, made from recordings whose speakers
# agreed to share them. They are .safetensors, so they work without the
# voice cloning model.
_BUNDLED_VOICES_DIR = os.path.join(_HERE, "voices")
_OWN_VOICE_TYPES = (".wav", ".mp3", ".flac", ".ogg", ".safetensors")
_LOG = os.path.join(os.path.expanduser("~"), ".local", "state", "linda", "pockettts.log")
# Loading the model takes about ten seconds; the first time ever, it is also
# downloaded (about 370 MB), so allow for a slow connection.
_READY_TIMEOUT = 300

# The voices that come with Pocket TTS. The last six are speakers of other
# languages; with the English model they speak English with their accent.
_VOICES = (
	"alba", "marius", "javert", "jean", "fantine", "cosette", "eponine", "azelma",
	"anna", "vera", "charles", "paul", "george", "mary", "jane", "michael", "eve",
	"bill_boerst", "peter_yearsley", "stuart_bell", "caro_davy",
	"giovanni", "lola", "juergen", "rafael", "daan", "estelle",
)

_HEADER = struct.Struct("<BII")
_READY, _AUDIO, _DONE, _ERROR, _VOICE_FAILED = 0, 1, 2, 3, 4


def _ownVoices(folder=None):
	"""(path, name) for each voice file in a voices folder, in name order."""
	folder = folder or _VOICES_DIR
	try:
		names = sorted(os.listdir(folder), key=str.lower)
	except OSError:
		return []
	found = []
	for fileName in names:
		stem, ext = os.path.splitext(fileName)
		path = os.path.join(folder, fileName)
		if ext.lower() in _OWN_VOICE_TYPES and os.path.isfile(path):
			found.append((path, stem.replace("_", " ")))
	return found


def _findPocketTts():
	"""The Python and site folders of the installed pocket-tts program, or None."""
	candidates = [
		shutil.which("pocket-tts"),
		"/run/current-system/sw/bin/pocket-tts",
		os.path.expanduser("~/.nix-profile/bin/pocket-tts"),
		os.path.expanduser("~/.local/bin/pocket-tts"),
	]
	for candidate in candidates:
		if not candidate or not os.path.exists(candidate):
			continue
		real = os.path.realpath(candidate)
		# On NixOS the program is a shell wrapper around .pocket-tts-wrapped.
		wrapped = os.path.join(os.path.dirname(real), ".pocket-tts-wrapped")
		for script in (wrapped, real):
			try:
				with open(script, "r", encoding="utf-8", errors="replace") as f:
					head = f.read(20000)
			except OSError:
				continue
			first = head.split("\n", 1)[0]
			if not (first.startswith("#!") and "python" in first):
				continue
			parts = first[2:].split()
			python = parts[1] if os.path.basename(parts[0]) == "env" and len(parts) > 1 else parts[0]
			if os.path.basename(parts[0]) == "env":
				python = shutil.which(python) or python
			sites = []
			match = re.search(r"site\.addsitedir\(p, k\), (\[[^\]]*\])", head)
			if match:
				sites = ast.literal_eval(match.group(1))
			return python, sites
	return None


_BOOTSTRAP = (
	"import json, runpy, site, sys\n"
	"for p in json.loads(sys.argv[1]): site.addsitedir(p)\n"
	"sys.argv = [sys.argv[2]]\n"
	"runpy.run_path(sys.argv[0], run_name='__main__')\n"
)


class _Sonic:
	"""A Sonic stream: changes speed, pitch and volume of 16-bit mono sound."""

	_lib = None

	@classmethod
	def load(cls):
		if cls._lib is None:
			lib = ctypes.CDLL(_SONIC)
			lib.sonicCreateStream.restype = ctypes.c_void_p
			lib.sonicCreateStream.argtypes = [ctypes.c_int, ctypes.c_int]
			lib.sonicDestroyStream.argtypes = [ctypes.c_void_p]
			lib.sonicWriteShortToStream.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
			lib.sonicReadShortFromStream.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
			lib.sonicFlushStream.argtypes = [ctypes.c_void_p]
			for name in ("Speed", "Pitch", "Volume"):
				getattr(lib, "sonicSet" + name).argtypes = [ctypes.c_void_p, ctypes.c_float]
			cls._lib = lib
		return cls._lib

	def __init__(self, sampleRate, speed, pitch, volume):
		self._l = self.load()
		self._s = self._l.sonicCreateStream(sampleRate, 1)
		self._l.sonicSetSpeed(self._s, speed)
		self._l.sonicSetPitch(self._s, pitch)
		self._l.sonicSetVolume(self._s, volume)
		self._buf = ctypes.create_string_buffer(2 * 8192)

	def _drain(self):
		out = []
		while True:
			n = self._l.sonicReadShortFromStream(self._s, self._buf, 8192)
			if n <= 0:
				return b"".join(out)
			out.append(self._buf.raw[: 2 * n])

	def process(self, data):
		self._l.sonicWriteShortToStream(self._s, data, len(data) // 2)
		return self._drain()

	def flush(self):
		self._l.sonicFlushStream(self._s)
		return self._drain()

	def close(self):
		if self._s:
			self._l.sonicDestroyStream(self._s)
			self._s = None


class SynthDriver(synthDriverHandler.SynthDriver):
	name = "pockettts"
	# Translators: Description for a speech synthesizer.
	description = _("Pocket TTS")

	supportedSettings = (
		synthDriverHandler.SynthDriver.VoiceSetting(),
		synthDriverHandler.SynthDriver.RateSetting(),
		synthDriverHandler.SynthDriver.PitchSetting(),
		synthDriverHandler.SynthDriver.VolumeSetting(),
	)
	supportedCommands = frozenset([IndexCommand, PitchCommand, CharacterModeCommand, BreakCommand])
	supportedNotifications = frozenset([synthDriverHandler.synthIndexReached, synthDriverHandler.synthDoneSpeaking])

	@classmethod
	def check(cls):
		if _findPocketTts() is None:
			return False
		try:
			_Sonic.load()
		except OSError:
			log.warning("Pocket TTS: cannot load libsonic.so", exc_info=True)
			return False
		return True

	def __init__(self):
		super().__init__()
		try:
			os.makedirs(_VOICES_DIR, exist_ok=True)
		except OSError:
			pass
		self._notices = []
		self._voice = "alba"
		self._rate = 50
		self._pitch = 50
		self._volume = 100
		self._proc = None
		self._frames = None
		self._nextId = 0
		self._startHelper()
		self._player = nvwave.WavePlayer(
			channels=1,
			samplesPerSec=self._sampleRate,
			bitsPerSample=16,
			outputDevice=config.conf["audio"]["outputDevice"],
		)
		self._cancelEvent = threading.Event()
		self._queue = queue.Queue()
		self._stopSignal = object()
		self._thread = threading.Thread(target=self._run, name="PocketTtsSpeakThread", daemon=True)
		self._thread.start()

	# --- the helper process ---

	def _startHelper(self):
		found = _findPocketTts()
		if found is None:
			raise RuntimeError("pocket-tts is not installed")
		python, sites = found
		os.makedirs(os.path.dirname(_LOG), exist_ok=True)
		with open(_LOG, "wb") as logFile:
			self._proc = subprocess.Popen(
				[python, "-I", "-c", _BOOTSTRAP, json.dumps(sites), _WORKER],
				stdin=subprocess.PIPE,
				stdout=subprocess.PIPE,
				stderr=logFile,
				close_fds=True,
			)
		log.info(f"Pocket TTS helper started, process {self._proc.pid}, with {python}")
		frames = self._frames = queue.Queue()
		threading.Thread(
			target=self._readFrames, args=(self._proc.stdout, frames), name="PocketTtsReader", daemon=True
		).start()
		deadline = time.monotonic() + _READY_TIMEOUT
		while True:
			try:
				frame = frames.get(timeout=max(0.1, deadline - time.monotonic()))
			except queue.Empty:
				self._stopHelper()
				raise RuntimeError(f"Pocket TTS did not start in time; see {_LOG}")
			if frame is None:
				self._stopHelper()
				raise RuntimeError(f"Pocket TTS stopped while starting; see {_LOG}")
			kind, _ident, payload = frame
			if kind == _READY:
				self._sampleRate = json.loads(payload)["sampleRate"]
				return
			if kind == _ERROR:
				log.error("Pocket TTS: " + payload.decode("utf-8", "replace"))

	@staticmethod
	def _readFrames(pipe, frames):
		try:
			while True:
				header = pipe.read(_HEADER.size)
				if len(header) < _HEADER.size:
					break
				kind, ident, length = _HEADER.unpack(header)
				payload = pipe.read(length) if length else b""
				frames.put((kind, ident, payload))
		except (OSError, ValueError):
			pass
		frames.put(None)

	def _send(self, request):
		try:
			self._proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
			self._proc.stdin.flush()
			return True
		except (OSError, ValueError, AttributeError):
			return False

	def _helperAlive(self):
		return self._proc is not None and self._proc.poll() is None

	def _stopHelper(self):
		proc, self._proc = self._proc, None
		if proc is None:
			return
		try:
			proc.stdin.close()
		except OSError:
			pass
		try:
			proc.wait(timeout=3)
		except subprocess.TimeoutExpired:
			proc.kill()
			proc.wait()

	# --- the speaking thread ---

	def _run(self):
		while True:
			item = self._queue.get()
			if item is self._stopSignal:
				return
			self._cancelEvent.clear()
			try:
				if not self._helperAlive():
					log.warning("Pocket TTS helper had stopped; starting it again")
					self._stopHelper()
					self._startHelper()
				self._speakSequence(item)
				while self._notices and not self._cancelEvent.is_set():
					self._speakText(self._notices.pop(0), self._pitch, False, voice="alba")
			except Exception:
				log.error("Pocket TTS speak failed", exc_info=True)
			if not self._cancelEvent.is_set():
				try:
					self._player.idle()
				except Exception:
					log.debugWarning("Pocket TTS idle failed", exc_info=True)
				synthDriverHandler.synthDoneSpeaking.notify(synth=self)

	def _speakSequence(self, speechSequence):
		textParts = []
		pitchOffset = 0
		pitchMultiplier = 1.0
		charMode = False

		def flush():
			nonlocal textParts
			text = "".join(textParts)
			textParts = []
			self._speakText(text, self._pitch * pitchMultiplier + pitchOffset, charMode)

		for item in speechSequence:
			if self._cancelEvent.is_set():
				return
			if isinstance(item, str):
				textParts.append(item)
			elif isinstance(item, IndexCommand):
				flush()
				if self._cancelEvent.is_set():
					return
				index = item.index
				# A whisper of silence that reports the index once it has played.
				self._player.feed(
					b"\0\0" * 24,
					onDone=lambda index=index: synthDriverHandler.synthIndexReached.notify(synth=self, index=index),
				)
			elif isinstance(item, PitchCommand):
				flush()
				pitchOffset = item.offset
				pitchMultiplier = item.multiplier
			elif isinstance(item, CharacterModeCommand):
				flush()
				charMode = item.state
			elif isinstance(item, BreakCommand):
				flush()
				self._player.feed(b"\0\0" * int(self._sampleRate * item.time / 1000))
		flush()

	def _noteVoiceFailed(self, failed):
		name = self._voiceName(failed.get("voice", ""))
		if failed.get("reason") == "cloning":
			self._notices.append(
				f"Pocket TTS cannot use the voice {name} yet. It needs the voice cloning model, "
				"and that needs a Hugging Face sign-in. Alba speaks instead."
			)
		else:
			self._notices.append(
				f"Pocket TTS could not load the voice {name}. Alba speaks instead. "
				"The reason is in the Pocket TTS log."
			)

	def _speakText(self, text, pitchPercent, charMode, voice=None):
		text = " ".join(text.split())
		if charMode and len(text) == 1 and text.isalpha():
			# A letter on its own is read as a word ("a" as "uh"); a capital
			# with a full stop is read by its name.
			text = text.upper() + "."
		# Pocket TTS makes up sounds for text with nothing to say in it.
		if not any(c.isalnum() for c in text):
			return
		self._nextId += 1
		ident = self._nextId
		if not self._send({"op": "speak", "id": ident, "text": text, "voice": voice or self._voice}):
			return
		sonic = _Sonic(self._sampleRate, self._speed(), self._pitchFactor(pitchPercent), self._volume / 100.0)
		frames = self._frames
		try:
			while not self._cancelEvent.is_set():
				try:
					frame = frames.get(timeout=0.05)
				except queue.Empty:
					continue
				if frame is None:
					log.error(f"Pocket TTS helper stopped; see {_LOG}")
					return
				kind, frameId, payload = frame
				if kind == _VOICE_FAILED:
					self._noteVoiceFailed(json.loads(payload))
					continue
				if frameId != ident:
					continue
				if kind == _AUDIO:
					out = sonic.process(payload)
					if out and not self._cancelEvent.is_set():
						self._player.feed(out)
				elif kind == _ERROR:
					log.error("Pocket TTS: " + payload.decode("utf-8", "replace"))
				elif kind == _DONE:
					out = sonic.flush()
					if out and not self._cancelEvent.is_set():
						self._player.feed(out)
					return
		finally:
			sonic.close()

	# --- SynthDriver ---

	def speak(self, speechSequence):
		self._queue.put(list(speechSequence))

	def cancel(self):
		self._cancelEvent.set()
		try:
			while True:
				self._queue.get_nowait()
		except queue.Empty:
			pass
		self._send({"op": "cancel"})
		self._player.stop()

	def pause(self, switch):
		self._player.pause(switch)

	def terminate(self):
		self.cancel()
		self._queue.put(self._stopSignal)
		self._thread.join(timeout=5)
		self._stopHelper()
		self._player.close()

	# --- settings ---

	def _get_availableVoices(self):
		# Read again each time, so that a voice put in the folder shows up the
		# next time the voice settings are opened.
		voices = OrderedDict(
			(v, synthDriverHandler.VoiceInfo(v, v.replace("_", " ").title())) for v in _VOICES
		)
		for path, name in _ownVoices(_BUNDLED_VOICES_DIR):
			voices[path] = synthDriverHandler.VoiceInfo(path, name)
		for path, name in _ownVoices():
			voices[path] = synthDriverHandler.VoiceInfo(path, f"{name} (own voice)")
		return voices

	@staticmethod
	def _voiceName(voice):
		if os.path.isabs(voice):
			return os.path.splitext(os.path.basename(voice))[0].replace("_", " ")
		return voice.replace("_", " ").title()

	def _get_voice(self):
		return self._voice

	def _set_voice(self, value):
		if value in _VOICES or (os.path.isabs(value) and os.path.isfile(value)):
			self._voice = value

	def _get_rate(self):
		return self._rate

	def _set_rate(self, value):
		self._rate = value

	def _speed(self):
		# 20 is Pocket TTS's own speed; each 40 steps doubles it, up to 4
		# times as fast at 100. At 0 it is 0.7 times as fast.
		return 2.0 ** ((max(0, min(100, self._rate)) - 20) / 40.0)

	def _get_pitch(self):
		return self._pitch

	def _set_pitch(self, value):
		self._pitch = value

	def _pitchFactor(self, percent):
		# 50 is the voice's own pitch; 0 is an octave lower, 100 an octave higher.
		return 2.0 ** ((max(0, min(100, percent)) - 50) / 50.0)

	def _get_volume(self):
		return self._volume

	def _set_volume(self, value):
		self._volume = value
