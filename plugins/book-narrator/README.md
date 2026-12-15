# Book Narrator

[По-русски](README.ru.md) · **0.1.0** · [Install](#install) · [Changes](CHANGELOG.md)

Prepare a Russian book on a Mac, check the order of its chapters and turn approved text into a chaptered M4B with your saved voice. Book Narrator never plays audio.

**What works after installation?** With Python 3.11+ you can turn UTF-8 TXT or a simple EPUB into a local reading plan. Full narration requires a compatible VoiceStudio and OmniVoice setup, VoxCPM2, a Transcriber and a scheduler. The original Transcriber and scheduler are private and are **not included**. If you lack these tools, you can prepare and review the text but cannot run the complete pipeline with this download alone.

## Install

Use either app. If the marketplace is installed, replace the first command with `/plugin marketplace update vladblad-mods-public` in Claude Code or `codex plugin marketplace upgrade vladblad-mods-public` in Codex. Enter the Claude Code commands separately in chat, or use the Codex CLI commands in a terminal.

**Claude Code**

```text
/plugin marketplace add vladblad1/vladblad-mods-public
/plugin install book-narrator@vladblad-mods-public
```

**Codex CLI**

```sh
codex plugin marketplace add vladblad1/vladblad-mods-public
codex plugin add book-narrator@vladblad-mods-public
```

Confirm the source and version in the app's plugin list and start a new chat. Try this request with a fictional filename in either app.

> Book Narrator, prepare my local sample.txt. Show the number of sections and portions and any warnings. Do not start narration.

A file with two short sections headed “Глава 1” and “Глава 2” should produce two sections and two portions. Long sections split into multiple portions but stay together in the M4B.

## Try the planner without a model

In a new chat, ask the app to show the installed Book Narrator folder. In Terminal, type `cd `, drag that folder into the window and press Return. This fictional sample needs neither an account nor a voice.

```sh
work=$(mktemp -d)
printf 'Глава 1\nНа берегу шёл дождь.\nГлава 2\nУтром выглянуло солнце.\n' > "$work/sample.txt"
python3 -I -B scripts/spoken-book-source.py "$work/sample.txt" --name sample
root="$HOME/Library/Caches/book-narrator/sample"
python3 -I -B scripts/spoken-book-overnight.py --root "$root" --check
```

The first Python command prints the folder, counts and warnings. The second reports missing prerequisites or returns plan and voice fingerprints. It never loads a model. Existing projects cannot be overwritten. Choose another name for another input.

Review `render-plan.json` before rendering. Plain text uses one paragraph per line. Each nonempty XHTML document in EPUB reading order starts a section. Navigation, notes and hidden text may appear in the plan. Diagrams and complex layouts need manual review. Encrypted documents and custom DTDs are unsupported. English passages are retained and checked along with the Russian text. A mismatch can be a recognition error.

## Full setup and resume

Connect your Apple silicon Mac to power. You need FFmpeg, FFprobe, macOS sandbox-exec, the two local Python environments and the external tools described in [the integration contract](integration.md). Use only a book and voice you have permission to use. Configure the three environment variables there before running the check.

Copy each value from the successful check at the matching prompt in the same terminal.

```sh
printf 'plan_hash > '
read -r PLAN_HASH
printf 'voice_hash > '
read -r VOICE_HASH
```

This example allows up to eight hours for starting new work. A check or export in progress can finish later.

```sh
python3 -I -B scripts/spoken-book-overnight.py --root "$root" \
  --plan-hash "$PLAN_HASH" --voice-hash "$VOICE_HASH" --until "$(($(date +%s) + 8*3600))"
```

Run the same command to start a new eight-hour window. After reopening Terminal, set your folder, environment and hashes again. Changing the plan or voice requires a new project. For a read-only status page, run `python3 -I -B scripts/spoken-book-dashboard.py --root "$root" --port 0` in another terminal after setting `root` there too. Open the printed local address. Stop the page with Ctrl+C. It exposes titles and progress to local processes while running.

If the scheduler requests priority for transcription, the controller yields and retries after a minute while the time window is open. It checks each portion against the source and assembles `production/book.m4b`. Review `production/audit-*.json` for possible omissions, repetitions and signal problems. A preview, when available, is named `production/first-chapters.m4b`. An export awaiting review still needs a human decision.

## Data, updates and removal

Scripts share a 2 GiB working cache. New work pauses at 1.5 GiB. Installed models and any storage an external tool maintains elsewhere are separate. With the controller stopped, move completed projects out of `~/Library/Caches/book-narrator/` to free space. If the active book alone exceeds the limit, preserve it and plan smaller volumes. The cache contains book text, audio and short comparison excerpts. Save the final file outside the cache before removing a project. The plugin does not delete existing jobs, install a service or download models. Check the privacy and cost of the host app and your own tools. The plugin itself has no paid API calls.

Refresh the GitHub marketplace and update the plugin in your client. Claude Code offers optional auto-update for the whole marketplace. For Codex, check the installed version after refreshing. Local folder installations do not follow GitHub. Disable duplicate older copies before switching. To revert, disable this version and select a trusted earlier copy if available. Removal through the plugin manager leaves your projects, voice profiles and models intact. To disconnect the external tools, unset the three environment variables.

[MIT](../../LICENSE) covers this plugin. VoiceStudio, OmniVoice, VoxCPM2 and FFmpeg have separate licenses. No books, voice samples or model weights are distributed here.
