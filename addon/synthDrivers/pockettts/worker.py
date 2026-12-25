# Pocket TTS helper for Linda's "pockettts" voice.
#
# Linda runs on its own Python, and Pocket TTS needs another one (with
# PyTorch), so the voice runs here, as a child process of Linda. The driver
# starts this file with the Python of the installed pocket-tts program.
#
# Requests come in on stdin, one JSON object per line:
#   {"op": "speak", "id": 7, "text": "Hello.", "voice": "alba"}
#   {"op": "cancel"}       stops what is being said and drops what waits
# Answers go out on stdout as frames: struct "<BII" (kind, id, length), then
# length bytes.
#   kind 0  ready: JSON {"sampleRate": 24000}
#   kind 1  audio: 16-bit signed mono samples
#   kind 2  done: the request with this id is finished (or was dropped)
#   kind 3  error: UTF-8 text, for Linda's log
#   kind 4  a voice could not be loaded, Alba speaks instead:
#           JSON {"voice": NAME, "reason": "cloning" or "error"}
# A voice is a built-in name, or the full path of a file of the person's own
# (a recording, or a .safetensors made by "pocket-tts export-voice").
# When stdin closes (Linda quit or crashed) this process ends at once.
import hashlib
import json
import os
import queue
import struct
import sys
import threading
import traceback
from pathlib import Path

# Keep stdout for frames only: anything a library prints goes to stderr.
_out = os.fdopen(os.dup(1), "wb", buffering=0)
os.dup2(2, 1)
sys.stdout = sys.stderr

_outLock = threading.Lock()


def send(kind, ident, payload=b""):
	with _outLock:
		_out.write(struct.pack("<BII", kind, ident, len(payload)) + payload)


def main():
	import numpy
	import torch
	from pocket_tts import TTSModel

	from pocket_tts import export_model_state

	defaultVoice = "alba"

	def load(quantize):
		# Quantized, Pocket TTS is more than twice as fast, on one thread.
		# Not quantized, two threads help (on a 4-core Core i5 it was slower
		# than real time with one).
		threads = 1 if quantize else min(2, os.cpu_count() or 1)
		torch.set_num_threads(int(os.environ.get("POCKETTTS_THREADS", threads)))
		model = TTSModel.load_model(quantize=quantize)
		alba = model.get_state_for_audio_prompt(defaultVoice)
		# A first sentence, unheard: it shows that this processor can run the
		# model (quantization fails only when speaking starts, with "Your CPU
		# does not support FBGEMM" on processors without AVX2), and makes the
		# first real sentence come sooner.
		for _chunk in model.generate_audio_stream(alba, "Hello."):
			pass
		return model, alba

	# Quantization needs AVX2 (or newer) in the processor; older ones get the
	# model as it is. POCKETTTS_QUANTIZE=0 or 1 decides instead.
	capability = torch.backends.cpu.get_cpu_capability()
	choice = os.environ.get("POCKETTTS_QUANTIZE", "auto")
	quantize = choice == "1" or (choice == "auto" and capability in ("AVX2", "AVX512"))
	try:
		model, alba = load(quantize)
	except Exception:
		if not quantize:
			raise
		traceback.print_exc()
		print("Pocket TTS: it could not start quantized (the reason is above); trying without quantization", file=sys.stderr)
		quantize = False
		model, alba = load(False)
	print(
		f"Pocket TTS: processor {capability}, quantized {quantize}, threads {torch.get_num_threads()}",
		file=sys.stderr,
		flush=True,
	)
	voices = {defaultVoice: alba}
	cacheDir = os.path.join(os.path.expanduser("~"), ".cache", "pocket_tts", "own-voices")
	failedVoices = set()

	def ownVoice(path):
		"""The state for a voice file of the person's own: a recording or a .safetensors."""
		if path.endswith(".safetensors"):
			return model.get_state_for_audio_prompt(Path(path))
		# A recording is turned into a voice once, and kept as a .safetensors in
		# the cache, named after the file, its size and its time, so that a
		# changed recording is made again.
		info = os.stat(path)
		key = hashlib.sha256(f"{path}\0{info.st_size}\0{info.st_mtime_ns}".encode()).hexdigest()
		cached = os.path.join(cacheDir, key + ".safetensors")
		if os.path.exists(cached):
			return model.get_state_for_audio_prompt(Path(cached))
		state = model.get_state_for_audio_prompt(Path(path), truncate=True)
		try:
			os.makedirs(cacheDir, exist_ok=True)
			export_model_state(state, cached + ".part")
			os.replace(cached + ".part", cached)
		except OSError:
			traceback.print_exc()
		return state

	def voiceFor(name):
		voice = voices.get(name)
		if voice is not None:
			return voice
		if name in failedVoices:
			return voices[defaultVoice]
		try:
			voice = ownVoice(name) if os.path.isabs(name) else model.get_state_for_audio_prompt(name)
		except Exception as error:
			traceback.print_exc()
			failedVoices.add(name)
			reason = "cloning" if "voice cloning" in str(error) else "error"
			send(4, 0, json.dumps({"voice": name, "reason": reason}).encode())
			return voices[defaultVoice]
		voices[name] = voice
		return voice

	jobs = queue.Queue()
	state = {"stop": threading.Event()}
	lock = threading.Lock()

	def reader():
		for line in sys.stdin.buffer:
			try:
				request = json.loads(line)
			except ValueError:
				continue
			op = request.get("op")
			if op == "speak":
				with lock:
					jobs.put((request, state["stop"]))
			elif op == "cancel":
				with lock:
					state["stop"].set()
					state["stop"] = threading.Event()
					dropped = []
					try:
						while True:
							dropped.append(jobs.get_nowait())
					except queue.Empty:
						pass
				for request, _stop in dropped:
					send(2, request.get("id", 0))
		os._exit(0)

	threading.Thread(target=reader, daemon=True).start()
	send(0, 0, json.dumps({
		"sampleRate": model.sample_rate,
		"cloning": model.has_voice_cloning,
		"quantized": quantize,
		"processor": capability,
	}).encode())

	while True:
		request, stop = jobs.get()
		ident = request.get("id", 0)
		try:
			if stop.is_set():
				continue
			voice = voiceFor(request.get("voice") or defaultVoice)
			for chunk in model.generate_audio_stream(voice, request["text"], stop=stop):
				if stop.is_set():
					break
				samples = numpy.clip(chunk.numpy(), -1.0, 1.0)
				send(1, ident, (samples * 32767.0).astype("<i2").tobytes())
		except Exception:
			send(3, ident, traceback.format_exc().encode("utf-8", "replace"))
		finally:
			send(2, ident)


if __name__ == "__main__":
	try:
		main()
	except Exception:
		send(3, 0, traceback.format_exc().encode("utf-8", "replace"))
		raise
