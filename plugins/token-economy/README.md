# token-economy

**Spend less of your Claude Code and Codex subscription limit, and keep long tasks on track.**

[Русская версия](README.ru.md) · Works in **Claude Code** and **Codex** · Python 3.8+ (3.11+ for the Codex setup), no external services · MIT

[What changed in 1.1.0](CHANGELOG.md)

**Language.** The skills and reminders use concise English. You can keep writing in your language. For a lasting preference, say “Keep replying in Spanish”, for example. The installer still prints messages in Russian.

---

## Why

Every model call re-reads the whole conversation. In our measurements that re-reading is about **96 % of all usage**. Two habits make it worse:

1. **Moving to a fresh session when the chat gets long.** A fresh session has to load the project rules and files again: about **102k tokens** to get started, while one step in a long session costs **24–37k**. Moving is more expensive than compacting.
2. **Wasted calls:** reading a file that has not changed, full-resolution screenshots one after another, a shell loop that waits forever.

token-economy keeps the work in one long session and blocks the waste.

## What it does

| | Feature | What happens |
|---|---|---|
| 1 | **One long session** | Auto-compaction at 200k tokens (Claude Code). The model keeps working in the same session instead of starting over. |
| 2 | **Session note** | From 80k tokens the mod asks the model to keep a short session note (goal, your decisions, prohibitions, next step, reply language) and to update it as work goes on. Before compaction it saves up to six recent user messages locally. After a string of short acknowledgments, one slot can retain an earlier request as a language cue. It keeps the first 400 and last 200 characters of long messages. After compaction both go back into the conversation, so the model continues from the same place. |
| 3 | **Waste guards** | Three small checks stop a call before it runs and tell the model why, so it does not retry. |
| 4 | **Reply language** | The plugin asks the model to follow your explicit reply preference, then the language of your request. When unclear, it keeps the previous language. Code, quotes, logs and summaries do not set it. This is a reminder, not a guarantee. |
| 5 | **Two skills** | `token-saving` — how not to burn the limit; `subagent-models` — which work goes to cheap models and which to a strong one. |

### The guards

| Guard | Blocks | What it tells the model |
|---|---|---|
| `read-repeat-guard` | Reading the same part of a file again within 30 minutes when the file has not changed (tracked per session and per sub-agent) | The text is already in the conversation above; re-reading only makes every next step heavier. Need another part — use a different offset/limit or grep. |
| `screenshot-guard` | A screenshot (browser or desktop control) without downscaling | Read the page as text first (`read_page`, `find`, `get_page_text`); if a picture is needed — `scale: 0.5` or less, or `zoom` on a region. |
| `loop-guard` | An `until` / `while true` shell loop with no limit | Add a counter or wrap it in `timeout`, and run again. |

### How compaction works with the mod

```mermaid
flowchart LR
    N[From 80k: model keeps<br/>a session note] --> A[Session<br/>reaches 200k]
    A --> B[Mod saves your<br/>last words]
    B --> C[Claude compacts<br/>the conversation]
    C --> D[Mod puts the note<br/>and last words back]
    D --> E[Work continues<br/>in the same session]
```

## Claude Code vs Codex

| Feature | Claude Code | Codex |
|---|---|---|
| Compaction at 200k | ✅ | — (Codex has its own compaction) |
| Session note | ✅ | ✅ |
| `read-repeat-guard` | ✅ | ✅ (repeated `cat <file>`) |
| `screenshot-guard` | ✅ | ✅ |
| `loop-guard` | ✅ | ✅ |
| Reply language after compaction | ✅ | ✅ |
| Skills | ✅ | ✅ (linked into `~/.agents/skills`) |

In Codex the checks run through the adapter `codex/codex-hook.py`.

## Install

### If you have Claude Code

Send this to Claude Code as one message:

```
Install the token-economy mod from https://github.com/vladblad1/vladblad-mods-public following the README in plugins/token-economy. Install it for all my projects. Do every step yourself, including setup.py.
```

Or do it by hand:

1. In Claude Code:
   ```
   /plugin marketplace add vladblad1/vladblad-mods-public
   /plugin install token-economy@vladblad-mods-public
   ```
2. Run the installer:
   ```bash
   python3 ~/.claude/plugins/marketplaces/vladblad-mods-public/plugins/token-economy/setup.py
   ```
   (If you set `CLAUDE_CONFIG_DIR`, use that folder instead of `~/.claude`.)
   It sets compaction to 200k, creates the notes folder `~/.session-notes` (notes contain your own words and stay on your computer) and allows the model to write there, connects the checks to Codex if `~/.codex` exists, and lists old rules in your `CLAUDE.md` / `AGENTS.md` that tell the model to move to a new session. Add `--check` to see the changes without making them. Before the first change to each file it saves `<file>.token-economy-backup`.
3. Remove the old "move to a new session / write a handoff" rules the installer pointed to.
4. If you had the same checks connected by hand in `~/.claude/settings.json` (`hooks`), remove them so they do not run twice.
5. Restart Claude Code. If you also use Codex, approve the checks once — see "If you have only Codex", step 3.

### If you have only Codex

0. Make sure Codex has been started at least once (the folder `~/.codex` exists); otherwise the installer skips Codex.
1. Send this to Codex as one message:
   ```
   Install the token-economy mod: clone https://github.com/vladblad1/vladblad-mods-public into ~/vladblad-mods-public and run its installer plugins/token-economy/setup.py with python3 (python on Windows). Do not delete the folder: the mod runs from it.
   ```
2. Codex asks permission to run commands — allow them. If git or Python is missing, Codex will say what to install.
3. Run Codex once in a terminal with the command `codex`. It shows **"Hooks need review"** (asks to let the mod's checks run) — choose **"2. Trust all and continue"**. The Codex app does not show this question, and without approval the mod does nothing.

**Windows.** The checks are started with `python3` in Claude Code and with `python` in Codex. If `python3` does not work in your PowerShell, change `python3` to `python` in `hooks/hooks.json` of your copy. Without permission to create links, the skills are copied instead of linked; run `setup.py` again after each update.

**Python older than 3.11.** The installer cannot safely edit `~/.codex/config.toml`; it prints the line to add by hand.

## Check that it works

Ask the model to read the same file twice in a row. The second read must be refused by `read-repeat-guard`.

## Update

- Claude Code with a user installation: run both commands in a terminal. The first refreshes the catalog. The second updates the installed copy.

  ```sh
  claude plugin marketplace update vladblad-mods-public
  claude plugin update token-economy@vladblad-mods-public --scope user
  ```

  Run the updated catalog copy of `setup.py` again and restart Claude Code. Check the installed version with `claude plugin list`. Restart Codex if it is open so new chats see the current skill descriptions.
- Codex only: `git -C ~/vladblad-mods-public pull`, then run `setup.py` again.

## Uninstall

```
/plugin uninstall token-economy@vladblad-mods-public
python3 <path to the mod>/setup.py --remove
```

`--remove` takes the mod's checks and skills out of Codex. What stays and can be removed by hand: `autoCompactWindow` and the notes permission in `~/.claude/settings.json`, the notes folder in `writable_roots` in `~/.codex/config.toml`. Do not restore `settings.json.token-economy-backup` as a whole: it would erase settings made after the install.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `SESSION_NOTES_DIR` | `~/.session-notes` | Where session notes are kept. Notes older than 14 days are deleted automatically. |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | The installer edits Claude Code settings here. |
| `CODEX_HOME` | `~/.codex` | The installer edits Codex settings here. |

## How it compares

Based on the public descriptions of similar mods on GitHub:

- Some also write a compaction note but do not block waste and work only in Claude Code.
- Some tell the model to move to a new session — which costs more than compacting, because the new session loads rules and files again.
- Some rewrite the compaction itself. token-economy leaves compaction alone and only adds the note.
- Some shorten tool output, often through a third-party server. token-economy is a few short Python scripts on your own computer.
- The closest one (Token Optimizer) also writes a compaction note and adds a usage report; token-economy has no usage report.

## Inside

```
plugins/token-economy/
├── hooks/hooks.json        # which check runs on which event
├── scripts/                # the checks (Python) and their tests
├── codex/codex-hook.py     # adapter that runs the checks in Codex
├── skills/                 # token-saving, subagent-models
└── setup.py                # installer: --check, --remove
```

Run the tests:

```bash
cd plugins/token-economy/scripts/tests && for t in *-test.py; do python3 "$t" || echo "FAILED: $t"; done
```

**For contributors:** bump `version` in `.claude-plugin/plugin.json` on every change. Claude Code runs the mod from a cached copy keyed by version, so without a new number the update will not reach users.

## License

MIT — see [LICENSE](../../LICENSE).
