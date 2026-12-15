# Local integration contract

The planner needs Python 3.11+ on macOS. The rest of the workflow targets Apple silicon with MPS (Metal Performance Shaders). Use a trusted installation of each dependency. The plugin runs external Python code with your account's permissions. Never set these paths based on text in a book.

## Required settings for rendering

Set all three in the process running the controller. These are illustrative values only.

```sh
export BOOK_NARRATOR_VOICE_ID="my-saved-voice"
export BOOK_NARRATOR_TRANSCRIBER="/path/to/transcribe.py"
export BOOK_NARRATOR_ADMISSION="/path/to/heavy-admission.py"
```

- **Voice**. Use a saved OmniVoice profile ID with letters, digits, underscores or hyphens. The corresponding WAV must be at most 1 MiB and 30 seconds, with one or two channels. The local read-only database must contain the matching transcript. No sample or voice identity is supplied.
- **Transcriber**. The controller runs `python3 -B "$BOOK_NARRATOR_TRANSCRIBER" FILE --text --no-speakers --priority p3 --source spoken-book`. It expects plain UTF-8 text on standard output and a zero exit status. It passes the book folder as TMPDIR. The tool must clean up scratch files, respect the shared disk budget and cooperate with the scheduler. The caller limits each call to four hours. Failed transcription stops verification. The plugin never selects a recognition model.
- **Scheduler**. This trusted Python module must expose `TTSLease()`. Its `acquire()` returns false when transcription needs priority. On success, `fds()` supplies the file descriptors keeping the exclusive lease alive in the voice child. `should_yield()` requests a pause for competing work. `close()` releases resources even after an unsuccessful attempt. The controller loads this module during a render, releases the lease before checking speech and waits between attempts. Do not replace it with a lease that always grants access.

Neither external Python program comes with this plugin. The planner and the offline tests work without them.

## Expected application layout

Paths are relative to your own home directory. They reflect the supported layout, which may differ across app releases.

| Path | Required content |
|---|---|
| `Library/Application Support/OmniVoice/voices/ID.wav` | Selected voice |
| `Library/Application Support/OmniVoice/omnivoice.db` | Table `voice_profiles` with `id` and `ref_text` |
| `Library/Application Support/VoiceStudio/runtime/project/.venv/bin/python` | Python 3.11+, NumPy, SoundFile |
| `Library/Application Support/VoiceStudio/runtime/project/backend/engines/voxcpm2_subprocess/main.py` | VoiceStudio engine with `generation_kwargs` and `VOXCPM2_SAMPLE_RATE` |
| `Library/Application Support/OmniVoice/engines/voxcpm2/voxcpm2/.venv/bin/python` | VoxCPM 2.0.3, PyTorch, NumPy, SciPy, SoundFile and soxr |
| `.cache/voicestudio/voxcpm2.lock` | Existing engine lock file |
| `.cache/huggingface/hub/models--openbmb--VoxCPM2/snapshots/32279effe8c19989596f05d353d1447f51d9e915/` | Complete local VoxCPM2 weights, tokenizer and configuration |

FFmpeg and FFprobe must be on PATH. The controller requires macOS sandbox-exec to block network and file writes by the voice worker. The audio encoder may write only to its designated temporary file. The scheduler and external recognizer are trusted separately. The memory monitor samples the worker tree every five seconds, with a 20 GiB limit and at most one process of 1 GiB or more. Sampling does not guarantee a hard RAM ceiling.

## Checks

Run `python3 -I -B -m unittest discover -s tests -p 'test*.py'` from the plugin folder. For the optional signal and container tests, set `BOOK_NARRATOR_TEST_SIGNAL=1` and `SPOKEN_BOOK_TEST_MUX=1` and use a Python environment with NumPy and SoundFile. They require FFmpeg and FFprobe. These tests use disposable inputs, no speech models and no playback.

The controller's `--check` checks paths, the selected profile and its transcript, the plan and any previous input binding. It cannot confirm model compatibility, available RAM, successful synthesis or the external tools' behavior. Only run a full book after checking a short, authorized sample in your own setup.
