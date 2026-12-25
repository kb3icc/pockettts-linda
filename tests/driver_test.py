"""Runs the add-on's real driver and helper against stand-ins for Linda's modules.

Plays nothing: what would be played is written to WAV files in OUT_DIR.
usage: LINDA_PYTHON -I driver_test.py ADDON_DIR OUT_DIR
"""
import builtins
import os
import sys
import threading
import time
import types
import wave

addonDir, outDir = sys.argv[1], sys.argv[2]
os.makedirs(outDir, exist_ok=True)
builtins._ = lambda s: s
events = []
fed = bytearray()


class WavePlayer:
	def __init__(self, channels, samplesPerSec, bitsPerSample, outputDevice):
		self.rate = samplesPerSec
		self.pending = []
		self.lock = threading.Lock()

	def feed(self, data, size=None, onDone=None):
		with self.lock:
			fed.extend(data)
		time.sleep(len(data) / 2 / self.rate / 4)  # plays four times as fast as real
		if onDone:
			onDone()

	def idle(self):
		events.append(("idle",))

	def stop(self):
		events.append(("stop",))

	def pause(self, switch):
		pass

	def close(self):
		events.append(("close",))


class Notif:
	def __init__(self, name):
		self.name = name

	def notify(self, **kw):
		events.append((self.name, kw.get("index")))


class SynthDriver:
	@staticmethod
	def VoiceSetting():
		return "setting"

	RateSetting = PitchSetting = VolumeSetting = VoiceSetting

	def __init__(self):
		pass

	# Like Linda's AutoPropertyObject: synth.rate calls _get_rate and _set_rate.
	def __getattr__(self, name):
		getter = getattr(type(self), "_get_" + name, None)
		if getter is None:
			raise AttributeError(name)
		return getter(self)

	def __setattr__(self, name, value):
		setter = getattr(type(self), "_set_" + name, None)
		if setter is not None:
			setter(self, value)
		else:
			object.__setattr__(self, name, value)

	def _get_availableVoices(self):
		return self._availableVoices


class VoiceInfo:
	def __init__(self, id, displayName):
		self.id, self.displayName = id, displayName


class Log:
	def __getattr__(self, name):
		return lambda msg, *a, **k: print(f"log.{name}: {msg}", file=sys.stderr)


class IndexCommand:
	def __init__(self, index):
		self.index = index


class PitchCommand:
	def __init__(self, offset=0, multiplier=1.0):
		self.offset, self.multiplier = offset, multiplier


class CharacterModeCommand:
	def __init__(self, state):
		self.state = state


class BreakCommand:
	def __init__(self, time):
		self.time = time


def module(name, **attrs):
	m = types.ModuleType(name)
	m.__dict__.update(attrs)
	sys.modules[name] = m
	return m


module("config", conf={"audio": {"outputDevice": "default"}})
module("nvwave", WavePlayer=WavePlayer)
module(
	"synthDriverHandler",
	SynthDriver=SynthDriver,
	VoiceInfo=VoiceInfo,
	synthIndexReached=Notif("index"),
	synthDoneSpeaking=Notif("done"),
)
module("logHandler", log=Log())
module("speech")
module(
	"speech.commands",
	IndexCommand=IndexCommand,
	PitchCommand=PitchCommand,
	CharacterModeCommand=CharacterModeCommand,
	BreakCommand=BreakCommand,
)

sys.path.insert(0, os.path.join(addonDir, "synthDrivers"))
import pockettts  # noqa: E402

failures = []


def check(ok, what):
	print(("PASS " if ok else "FAIL ") + what, flush=True)
	if not ok:
		failures.append(what)


def waitDone(count, timeout=60):
	deadline = time.monotonic() + timeout
	while time.monotonic() < deadline:
		if sum(1 for e in events if e[0] == "done") >= count:
			return True
		time.sleep(0.02)
	return False


def save(name, rate):
	with wave.open(os.path.join(outDir, name + ".wav"), "wb") as w:
		w.setnchannels(1)
		w.setsampwidth(2)
		w.setframerate(rate)
		w.writeframes(bytes(fed))
	seconds = len(fed) / 2 / rate
	fed.clear()
	return seconds


check(pockettts.SynthDriver.check(), "check() finds pocket-tts and Sonic")
t = time.monotonic()
synth = pockettts.SynthDriver()
print(f"ready after {time.monotonic() - t:.1f} s, sample rate {synth._sampleRate}", flush=True)
rate = synth._sampleRate
check(sum(1 for v in synth.availableVoices if not v.startswith("/")) == 27, "27 built-in voices")

# 1. Plain speech with index marks; the marks come in order, then done.
t = time.monotonic()
synth.speak(["Hello, this is Pocket TTS.", IndexCommand(1), "It is speaking inside Linda.", IndexCommand(2)])
check(waitDone(1), "first speech finishes")
print(f"first speech took {time.monotonic() - t:.1f} s", flush=True)
marks = [e for e in events if e[0] in ("index", "done")]
check(marks == [("index", 1), ("index", 2), ("done", None)], f"index marks in order: {marks}")
normal = save("1-normal", rate)
check(normal > 1.5, f"normal speech has sound: {normal:.2f} s")

# 2. Rate 100 (four times as fast) is much shorter than rate 20 (own speed).
text = ["The quick brown fox jumps over the lazy dog."]
synth.rate = 20
synth.speak(text)
waitDone(2)
slow = save("2-rate20", rate)
synth.rate = 100
synth.speak(text)
waitDone(3)
fast = save("3-rate100", rate)
check(fast < slow * 0.45, f"rate 100 is faster: {slow:.2f} s against {fast:.2f} s")
synth.rate = 50

# 3. Cancel in the middle, then something new: only the new speech follows.
events.clear()
synth.speak(["This is a long sentence that is going to be cut off before it ever gets anywhere near its end, because the test cancels it."])
time.sleep(1.0)
synth.cancel()
cutOff = save("4-cutoff", rate)
synth.speak(["Cancelled. Now the weather."])
check(waitDone(1), "speech after cancel finishes")
check(cutOff < 4, f"cancelled speech stopped early: {cutOff:.2f} s")
save("5-after-cancel", rate)

# 4. A letter on its own in character mode, a voice change and a pause.
events.clear()
synth.voice = "george"
synth.speak([CharacterModeCommand(True), "w", CharacterModeCommand(False), BreakCommand(300), "George speaking."])
check(waitDone(1), "letter and voice change finish")
save("6-letter-george", rate)

# 5. Punctuation only: nothing is made up.
events.clear()
synth.speak(["...", " ", "?!"])
check(waitDone(1), "punctuation-only finishes")
check(save("7-punctuation", rate) == 0, "punctuation-only is silent")

# 6. Own voices from the folder in POCKETTTS_VOICES_DIR (if the test gave one).
if os.environ.get("POCKETTTS_VOICES_DIR"):
	own = {v.id: v.displayName for v in synth.availableVoices.values() if v.displayName.endswith("(own voice)")}
	print("own voices:", sorted(own.values()), flush=True)
	bundled = [v for v in synth.availableVoices if v.startswith(os.path.join(addonDir, "synthDrivers")) or "/synthDrivers/pockettts/voices/" in v]
	check(len(synth.availableVoices) == 27 + len(bundled) + len(own) and len(own) == 2, "two own voices are listed")
	# The voices that come with the add-on speak, without the cloning model.
	check(len(bundled) >= 1, f"voices that come with the add-on are listed: {[synth.availableVoices[v].displayName for v in bundled]}")
	for path in bundled:
		events.clear()
		synth.voice = path
		synth.speak(["This voice comes with the add-on."])
		check(waitDone(1), "a voice that comes with the add-on speaks")
		save("11-bundled-" + synth.availableVoices[path].displayName.split()[0].strip("'s"), rate)
	byName = {name: path for path, name in own.items()}
	# A .safetensors voice works without the cloning model.
	events.clear()
	synth.voice = byName["george copy (own voice)"]
	check(synth.voice == byName["george copy (own voice)"], "own .safetensors voice can be chosen")
	synth.speak(["This is my own voice file."])
	check(waitDone(1), "own .safetensors voice speaks")
	check(not synth._notices, "no notice for the .safetensors voice")
	save("8-own-safetensors", rate)
	# A recording needs the cloning model; without it, a notice and then Alba.
	events.clear()
	synth.voice = byName["My Recording (own voice)"]
	synth.speak(["Recording voice."])
	check(waitDone(1, timeout=90), "recording voice finishes")
	save("9-own-recording", rate)
	# The notice comes once only.
	events.clear()
	synth.speak(["Second time."])
	check(waitDone(1), "second speech with the recording voice")
	save("10-own-recording-again", rate)
	synth.voice = "/nonexistent/voice.wav"
	check(synth.voice == byName["My Recording (own voice)"], "a missing file is not taken as a voice")

pid = synth._proc.pid
synth.terminate()
time.sleep(0.5)
check(not os.path.exists(f"/proc/{pid}"), "helper process ended with terminate()")
print("FAILURES:", failures if failures else "none", flush=True)
sys.exit(1 if failures else 0)
