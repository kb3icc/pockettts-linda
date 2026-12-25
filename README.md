# Pocket TTS for Linda

This add-on makes Pocket TTS, the small neural voice by Kyutai, a voice of
the Linda screen reader. It runs on the processor, with no graphics card and
no internet once the model is downloaded.

It comes with the 27 voices of Pocket TTS, and with one more voice, "Jason's
tts voice on Logitech G535", recorded and shared by Jason (kb3icc). You can
add your own voices too.

## What you need

- Linda, version 2026.1 or newer.
- The pocket-tts program, installed on the computer (see below).
- About 400 MB of disk space for the model. Pocket TTS downloads it the first
  time it starts, into ~/.cache/huggingface.
- About 1.1 GB of free memory while the voice is chosen. A computer with
  4 GB or more is comfortable; with 2 GB it may be slow.
- A 64-bit Intel or AMD processor. With AVX2 (most from 2013 on) the voice
  uses a quantized model, more than twice as fast. Older processors get the
  model as it is, on two threads, which is slower and may lag on a weak
  computer. The add-on chooses by itself; Linda's log says which it chose.

## Installing pocket-tts

On Sona (NixOS): add the program pocket-tts in Sona Manager's All Software.

On Arch, or any other Linux: install it with pipx, and keep its tokenizers
library below version 1.0:

    sudo pacman -S python-pipx
    pipx install pocket-tts --pip-args="--extra-index-url https://download.pytorch.org/whl/cpu"
    pipx runpip pocket-tts install "tokenizers<1"

The extra index gives PyTorch's processor-only version, which is much
smaller than its graphics card version and all Pocket TTS needs. The last
line matters ("pipx inject" does not work for it, as tokenizers is already
there). pocket-tts 4.0.1 asks for "tokenizers 0.21 or newer",
and tokenizers 1.0 changed what Pocket TTS uses, so a fresh install fails to
start with "'tokenizers.Tokenizer' object has no attribute
'get_vocab_size'". That is Pocket TTS's own problem, with or without this
add-on. These three lines were tested on Arch on December 25, 2026.

The add-on finds pocket-tts on Linda's PATH, in ~/.local/bin (pipx and uv
put it there, even when it is not on PATH), in the system's program folders,
or, on NixOS, in the system profile.

## Install

Copy the folder "addon" into Linda's add-on folder, named pocketTTS:

    cp -r addon ~/.config/linda/addons/pocketTTS

Then restart Linda. Press Linda+Control+S and choose Pocket TTS. Choosing it
takes about five seconds while the model loads. After that, speech starts in
about a tenth of a second.

## Settings

- Voice: the 27 Pocket TTS voices, then the voices that come with the add-on,
  then your own voices, marked "(own voice)".
- Rate: 20 is the voice's own speed. Each 40 steps doubles it, so 60 is twice
  as fast and 100 is four times as fast. 0 is a little slower than normal.
- Pitch: 50 is the voice's own pitch. 0 is an octave lower, 100 an octave
  higher. Linda's higher pitch for capitals works.
- Volume: 0 to 100.

Pocket TTS has no speed or pitch of its own. They are done with Sonic, the
library NVDA uses for its rate boost. A copy of Sonic comes with the add-on.

## Your own voices

Put a recording in the folder ~/.local/share/pocket-tts-voices. Each file is
one voice, named after the file. Underscores become spaces. WAV, MP3, FLAC and
OGG recordings work, and so do ready-made Pocket TTS voice files
(.safetensors). The voice appears in Linda's voice list the next time you
open the voice settings.

The first time a recording is chosen, Pocket TTS turns it into a voice. That
takes a few seconds. The result is kept in ~/.cache/pocket_tts/own-voices, so
later it loads at once. A changed recording is made again.

### Good recordings

- 15 to 30 seconds of one person speaking. Anything after 30 seconds is not
  used.
- A quiet room, with no music, no television, no fan and no other voices.
- Speak naturally, the way the voice should sound. The voice copies the mood
  too: a cheerful reading gives a cheerful voice.
- Keep the same distance from the microphone. A headset microphone works
  well. Avoid breathing right into it.
- End with a short pause, not in the middle of a word.
- If the recording is quiet, make it louder before use. For example, with
  SoX this cuts the silence at both ends and raises the volume:

      sox in.wav out.wav silence 1 0.05 0.5% reverse silence 1 0.05 0.5% reverse norm -1 pad 0.1 0.4

### Recordings need the voice cloning model

To make a voice from a recording, Pocket TTS needs Kyutai's voice cloning
model. It is free too, but it needs a Hugging Face account:

1. Make a free account at https://huggingface.co/join.
2. Sign in, go to https://huggingface.co/kyutai/pocket-tts, and accept
   Kyutai's terms. Access is given at once.
3. Make a token at https://huggingface.co/settings/tokens. The type "Read"
   is enough.
4. Save the token in the file ~/.cache/huggingface/token, with nothing else
   in it, and make the file readable only by you (chmod 600). Then restart
   Linda.

Without the cloning model, Pocket TTS uses its model without voice cloning.
Then a recording cannot be used: Linda says so once, in the voice Alba, and
Alba speaks instead. Ready-made .safetensors voices, like the one that comes
with the add-on, work without the cloning model and without an account.

Kyutai asks that nobody copies a person's voice without that person's
permission. Use your own voice, or a voice whose owner agrees.

### If the Hugging Face sign-up page does not let you in

The sign-up page is protected by Amazon's bot check (AWS WAF). Its audio
puzzle can be hard with a screen reader, and may only say "Error". Things to
try:

- Before typing, switch Linda to focus mode (Linda+Space).
- Type every word you hear, in order, in small letters with single spaces.
- Press Tab to the confirm button and Space on it, instead of Enter.
- Answer within about a minute of playing the audio.
- A sighted helper through Be My Eyes or Aira can solve it in a minute.
- Hugging Face's support can be asked to make the account. The address
  people use is website@huggingface.co.

## How it works

Linda runs on its own Python. Pocket TTS needs another Python, with PyTorch,
so Linda cannot load it. The driver (synthDrivers/pockettts/__init__.py)
starts worker.py with the Python of the installed pocket-tts program. It finds
that Python by reading the pocket-tts program. On NixOS it reads the
.pocket-tts-wrapped script next to it. The two talk through pipes. Requests go
in as lines of JSON, and the sound comes back as frames. worker.py describes
the protocol. The helper ends when Linda closes the pipe, so it is never left
behind.

The model is loaded with int8 quantization. On an Intel Core i5-4690 that
makes 1 second of speech in 0.42 seconds, and the first sound comes after
about 0.1 seconds. Without quantization it was slower than real time and
would stutter.

Text with nothing to say in it, such as punctuation alone, is not sent,
because Pocket TTS makes up sounds for it. A letter on its own in character
mode is sent as a capital with a full stop, so that it is read by its name.

The helper's messages go to ~/.local/state/linda/pockettts.log.

## Testing

tests/driver_test.py runs the real driver and helper with stand-ins for
Linda's modules. Nothing is played: the sound goes to WAV files. Run it with
Linda's own Python:

    LINDA_PYTHON -I tests/driver_test.py addon /tmp/NAME

To test the voices folder, set POCKETTTS_VOICES_DIR to a folder with one
recording and one .safetensors file. An exit code of 0 does not prove that
anything was said. Turn the WAV files into text with whisper.cpp and read
them. That was done for every change:

- Index marks in order, then "done speaking".
- Rate 100 about four times as short as rate 20.
- Cancel in the middle of a sentence, then new speech: only the new speech
  follows.
- A letter on its own, a voice change, and a pause.
- Punctuation alone stays silent.
- A recording cloned with the cloning model. Without it, the spoken notice
  comes once, then Alba.
- Jason's ready-made voice, with the cloning model and offline with only the
  model without cloning.
- The helper ends when the driver ends.

tests/finder_test.py checks that pocket-tts is found however it was
installed: the NixOS wrapper, pipx or uv in ~/.local/bin, pip's long-path
"trampoline", "#!/usr/bin/env python3", and programs that cannot be used.

Where it was tested, on December 25, 2026:

- Sona on NixOS, with Linda 2026.3.1 and pocket-tts 4.0.1 from nixpkgs, on
  an Intel Core i5-4690: everything above, and in the real Linda.
- Arch Linux (Arch's own Python 3.14 and C library, no Nix), in a private
  container made from Arch's bootstrap image, with pocket-tts 4.0.1 and
  processor-only PyTorch 2.16 installed with the pipx lines above: the finder,
  Sonic, and the whole driver test, with no Hugging Face account. The
  speech was turned into text and was right, Jason's voice included.
- An emulated Intel processor of 2008 without AVX (QEMU, "Nehalem"): the
  helper chose the model without quantization by itself, and spoke. Forced
  to quantize there, the helper crashes with "Illegal instruction"; then the
  driver starts it once more without quantization.

## The recording

recordings/ holds the original recording of Jason's voice (20.7 seconds),
already cut and made louder. The ready-made voice in the add-on was made from
it. With a new Pocket TTS model, make it again from this recording.

## Licenses

- The add-on's code: GNU General Public License version 3 (LICENSE).
- Pocket TTS's voice model: Kyutai, Creative Commons Attribution 4.0.
- The Pocket TTS program: MIT. It is not part of this add-on.
- Sonic (libsonic.so): Bill Cox, Apache License 2.0
  (addon/synthDrivers/pockettts/libsonic-LICENSE.txt).
- Jason's voice and recording: shared by Jason (kb3icc), Creative Commons
  Attribution 4.0.

addon/CREDITS.txt has the same in short.
