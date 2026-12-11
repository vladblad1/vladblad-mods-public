# Claude ↔ Codex Mirror

**English** · [По-русски](README.ru.md) · [Release notes](CHANGELOG.md) · [Install](#install)

**Claude Code and Codex** · 0.2.0 · macOS · Windows (beta) · Python 3.11+ · [MIT](../../LICENSE)

> **Windows is beta.** The plugin is built and used daily on macOS. On Windows it was tried once, on a test PC (Windows 11 on ARM, Claude Code 2.1.345, Codex 0.177.1, Python 3.15, Git for Windows 2.56), without signing in to the accounts. What worked there: installing the plugin into both apps; skills, slash commands, subagents and rules moving across; a skill made in Codex moving to Claude; a Claude hook running from Codex through Git Bash.
>
> Not tried on Windows: a real session start after signing in, approving the hook in Codex `/hooks`, Windows on Intel or AMD processors, Windows 10, a user folder with spaces or non-Latin letters in its name.
>
> If something breaks on Windows:
> 1. Stop the plugin as described in [Turn off without removing](#turn-off-without-removing). What the mirror already moved stays in place; overwritten files are in the `backups` folder (see [Paths](#paths)).
> 2. Open an issue in this repository with your Windows version, the output of `py -3 scripts/codex-mirror.py status` and the last lines of `mirror.log` from `%LOCALAPPDATA%\codex-mirror`. Remove personal paths and names first.
> 3. A fix is welcome as a pull request. The author does not test on Windows, so Windows fixes come from Windows users.

If you use both Claude Code and Codex, you keep the same things in two places: project rules, skills, slash commands (your own `/name` commands), subagents (helper assistants) and MCP servers (connections of the assistant to outside tools). This plugin keeps them equal. It runs when a session starts, in either app, and copies what changed from one side to the other. You edit in the app you like and the other one sees the result.

## Example

You wrote the rules of a project in `CLAUDE.md` for Claude Code. Then you open the same project in Codex.

| Without the plugin | With Claude ↔ Codex Mirror |
|---|---|
| Codex does not read `CLAUDE.md`. You write `AGENTS.md` and keep two files equal by hand. | Codex is told to read `CLAUDE.md` too. No second file is needed. |
| A skill you wrote for Claude Code is missing in Codex. | The skill appears in Codex. Edit it once, in `.claude/skills`. |

## What moves where

The plugin works on three places: your home settings (`~/.claude` and `~/.codex`), the project of the session you just opened, and any folders you list in `always_projects` (see [Settings file](#settings-file)). A project is the git folder; for a folder outside git it is the folder itself. Your home folder and a disk root are never treated as a project.

| What | Claude Code | Codex | Direction |
|---|---|---|---|
| Project rules | `CLAUDE.md` | `AGENTS.md` | See below |
| Home rules | `~/.claude/CLAUDE.md` | `~/.codex/AGENTS.md` | Both ways |
| Skills | `.claude/skills/<name>/` | `.agents/skills/<name>/` | Claude → Codex. A skill created in Codex as a real folder is moved to Claude, and Codex keeps a link to it under the same name (see below) |
| Slash commands (rituals) | `.claude/commands/<name>.md` | a skill `<name>` in `.agents/skills/` that tells Codex to follow the command file | Claude → Codex |
| Subagents | `.claude/agents/<name>.md` | `.codex/agents/<name>.toml` | Both ways |
| MCP servers | `~/.claude.json` (home), `.mcp.json` (project) | `config.toml`, a block between `# >>> codex-mirror` and `# <<< codex-mirror` | Claude → Codex. Types `stdio` and `http`; others (such as `sse`) are skipped |
| Hooks (checks that run on events) | `settings.json` | `hooks.json` | Claude → Codex, run in Codex through an adapter (see below) |

**Rules in detail.**

- A project with only `CLAUDE.md`: the plugin makes sure `config.toml`, the settings file of Codex (format TOML), has `project_doc_fallback_filenames` with `"CLAUDE.md"`, so Codex reads it. No `AGENTS.md` is created. A line marked `# codex-mirror` is added before the first table in the file, or `"CLAUDE.md"` is appended to a one-line list. If the key is written over several lines, or the file is not valid TOML, the file stays untouched and you get a line telling what to type. A backup of the file is made before any edit.
- A project with only `AGENTS.md`: a `CLAUDE.md` with the single line `@AGENTS.md` is created.
- A project with both files and different texts: nothing is changed and you get one line about it.
- Home rules: if only one file exists, the other becomes a symbolic link to it (a file system shortcut that points to the original) where links are allowed, otherwise a copy that is kept equal in both directions. If both exist with different texts and the plugin has no earlier record, nothing is changed and you get one line.

**Skills in detail.** On macOS each skill in Codex is a symbolic link to the skill folder of Claude. On Windows it is a junction (a folder shortcut made by the system, no administrator rights needed); if a junction is not possible, a copy with a file `.codex-mirror-copy` inside. A copy is refreshed from Claude. If you edit a copy in Codex, the previous text goes to the backups folder, you get one line "edit in `.claude/skills/<name>`", and the copy is refreshed from Claude. A skill you created in Codex as a real folder is moved (not copied) to `.claude/skills/<name>`, and a link with the same name stays in Codex, so it keeps working there. If the system cannot make links, the skill is not moved, and you get one line about it.

**Conflicts.** If both sides of a file changed since the last run, in different ways, the plugin changes neither file and tells you in the chat of the session. With `conflict_report` in the settings file such lines can go to your own command instead.

**Hooks.** Hooks are checks that an app runs on events, for example at the start of a session or before a tool call.

- Claude hooks now work in Codex. The plugin writes a call to a fixed launcher in its state folder into Codex `hooks.json`; the Claude hook text sits in the entry as base64. An adapter turns Codex input into the Claude form, runs the hook with bash and turns the hook answer back.
- A plugin update does not change the hook entries in `hooks.json`, so Codex does not ask you to approve the mirrored hooks again. A new or changed Claude hook changes its entry, and Codex shows it for approval in `/hooks`.
- A hook that runs past its timeout is stopped together with its child processes. A failing hook or adapter never ends the Codex session: you get one line instead.
- **On Windows, Claude hooks need bash from [Git for Windows](https://git-scm.com/download/win) (Git Bash).** The adapter takes only the `bash.exe` that belongs to the Git found on your `PATH` (`Git\bin\bash.exe`); it never looks in the current folder. Without it the hooks do not run and the plugin says so once; the rest of the mirror keeps working. On macOS `/bin/bash` is used.
- Hooks added by other Claude plugins (with `CLAUDE_PLUGIN_ROOT` in the command) are not mirrored.
- Hooks that Codex already has stay in its `hooks.json` and are never copied into Claude; you get one line about them. A `hooks.json` that git tracks is not written, because the entry contains a path of your machine; you get a line instead.
- The `adapter_policy` setting is a path to your own Python file with rules for running hooks (see [Settings file](#settings-file)). Without it hooks run as they are.

**Subagents.** The `model` line in a Codex subagent comes only from `codex_model` in the settings file, or from a Claude subagent that names a `gpt-` model. Without them Codex uses its own default.

**Git.** Files created inside a project are added to `.git/info/exclude`, so they do not show up as changes. The plugin does not write a path of your machine into a file that git tracks; it tells you instead.

## What it does not do

- **It writes nothing the first time it sees a place** (your home settings, or a project). It only shows a plan, up to ten lines in the chat. The next session writes. If nothing is shown at the start, there was nothing to do.
- It does not touch a file that changed differently on both sides, a `config.toml` it cannot edit safely, or a file that git tracks when the new text would contain a path of your machine. You get a line instead.
- It does not move Codex hooks into Claude, does not mirror hooks of other Claude plugins, and does not delete your files when you uninstall it.

## Install

Where to type: **on Windows** open PowerShell (Start menu → type "PowerShell" → Enter). **On macOS** open Terminal (Cmd+Space → "Terminal" → Enter). Commands starting with `/` (such as `/plugin`) are not for the terminal: type them into the chat of Claude Code.

### Python first

The plugin needs **Python 3.11 or newer**. It uses only the standard library.

- **macOS:** in Terminal run `python3 --version`. It must print 3.11 or higher. If it does not, download Python from [python.org](https://www.python.org/downloads/).
- **Windows**, step by step:
  1. Open [python.org](https://www.python.org/downloads/windows/) → Downloads → the yellow button for the latest Python 3. Do not take Python from the Microsoft Store: it has no `py` command, which Codex on Windows uses.
  2. Run the installer. On its first screen tick **Add python.exe to PATH**. Leave the **py launcher** option on (it is on by default).
  3. Open a new PowerShell window and run `py -3 --version`. It must print 3.11 or higher.
- **Git for Windows.** Claude hooks in Codex run with Git Bash, the bash of [Git for Windows](https://git-scm.com/download/win). The setup guide of Claude Code for Windows lists it as a requirement too, so if Claude Code already runs on your PC, you have it. Without it the mirror still copies rules, skills, commands, subagents and MCP servers, but Claude hooks do not run in Codex, and the plugin says so once.

With an older Python or none the mirror does not run. Claude Code then shows a hook error, and the plugin tells you "Python 3.11+ needed" when it can.

### Claude Code

**Paste this request into the chat of Claude Code** (the text, not into the terminal). If you use both apps, do this once in each. A ZIP download cannot track GitHub updates.

```text
Install or update codex-mirror@vladblad-mods-public for my Claude Code user from the unpinned GitHub catalog (marketplace) vladblad1/vladblad-mods-public. Verify the catalog address and enable automatic updates for this catalog. Check the installed version and that the SessionStart hook (it runs when a session starts) is listed. Leave permissions unchanged.
```

Alternatively type these commands in the terminal, one at a time. Skip the first if the catalog is already added.

```text
claude plugin marketplace add vladblad1/vladblad-mods-public
claude plugin install codex-mirror@vladblad-mods-public
```

If the terminal says `claude` is not found, Claude Code's command line is not installed or not on your PATH: use the request above instead. Inside the chat the same two commands are `/plugin marketplace add …` and `/plugin install …`.

To enable automatic updates by hand: type `/plugin` in the chat, open **Marketplaces**, choose **vladblad-mods-public**, choose **Enable auto-update**.

### Codex

**Paste this request into the chat of Codex.**

```text
Install or update codex-mirror@vladblad-mods-public in Codex from the unpinned GitHub catalog (marketplace) vladblad1/vladblad-mods-public. Verify the catalog address. Show me the plugin hook from codex/hooks.json for review. Leave my other hooks and settings unchanged.
```

Alternatively type these in the terminal. Skip the first command if this catalog is already configured.

```sh
codex plugin marketplace add vladblad1/vladblad-mods-public
codex plugin add codex-mirror@vladblad-mods-public
```

If the terminal says `codex` is not found, use the request above instead.

### Codex asks you to approve the hook

This is expected. Codex runs a plugin's hooks only after you trust them. Type `/hooks` in the chat of the Codex command-line app (Codex CLI), read the Claude ↔ Codex Mirror command and approve it. **Codex asks again after every update of the plugin**, because the definition changed. Mirrored Claude hooks are approved the same way: a new or changed Claude hook shows up in `/hooks`, a plugin update does not. Until you approve, the mirror does not start from Codex sessions. It still starts from Claude Code sessions, so if you use both apps, files stay in sync either way.

### Do not turn on OpenAI's own import with auto-update

Do not use "Settings → Import" with automatic updates in the ChatGPT app for the same files. Two programs would write the same files and overwrite each other.

## Verify

1. Start a new session in either app, in a project that has `CLAUDE.md`, a skill or a subagent. If this place is new to the plugin, you see a plan of at most ten lines ("create link … → …"). Nothing is written yet.
2. Start another session. Look in Codex's skill folder `~/.agents/skills` (on Windows `C:\Users\<you>\.agents\skills`): your Claude skills are there. In a project, `.git/info/exclude` lists what was created.
3. The plugin keeps its record in a state folder (on Windows paste the path into the Explorer address bar): `state.json`, `mirror.log`, and a `backups` folder after the first overwrite.
   - macOS: `~/.local/state/codex-mirror`
   - Windows: `%LOCALAPPDATA%\codex-mirror`

To run the mirror by hand or look at its state, ask your assistant in the chat: "Find the folder of the installed codex-mirror plugin and run `python3 scripts/codex-mirror.py status` there" (or `sync`; on Windows `py -3` instead of `python3`). Normally you do not need this: the mirror runs by itself at session start.

## Turn off without removing

There is no on/off switch inside the plugin. To stop it, disable the plugin: in Claude Code run `claude plugin disable codex-mirror@vladblad-mods-public` in the terminal; in Codex either remove it with `codex plugin remove codex-mirror@vladblad-mods-public` or simply do not approve its hook in `/hooks`. Everything the mirror already moved stays where it is.

## Settings file

Optional. Without it everything runs with the defaults. A broken field is replaced by its default, and the chat gets one line about it.

- macOS: `~/.config/codex-mirror/settings.json`
- Windows: `%APPDATA%\codex-mirror\settings.json`

```json
{
  "always_projects": ["~/work/site", "C:/work/shop"],
  "conflict_report": "chat",
  "codex_model": null
}
```

| Field | Meaning | Default |
|---|---|---|
| `always_projects` | Folders mirrored at every run, not only the project of the open session. A missing folder is skipped; the log gets a line. | `[]` |
| `conflict_report` | `"chat"`, or a command that receives the lines about two-sided edits on its input (UTF-8, 30 seconds). If the command fails, the lines stay in the chat and one more line says it failed. | `"chat"` |
| `codex_model` | Model written into Codex subagents. | none |
| `adapter_policy` | Path to your own Python file with rules for running Claude hooks in Codex. It may define any of `actor_id`, `requires_live_tool_state`, `plan_hook`, `resolve_scope`, `health_context`, `event_run`, `before_run`; the header of `scripts/codex-hook-adapter.py` describes them. A missing function falls back to the default. Without the file hooks run as they are; a broken file gives one line and hooks run without it. | none |

## Paths

| | macOS | Windows |
|---|---|---|
| Claude Code home | `~/.claude`, or the folder in `CLAUDE_CONFIG_DIR` | `%USERPROFILE%\.claude`, or `CLAUDE_CONFIG_DIR` |
| Codex home | `~/.codex`, or the folder in `CODEX_HOME` | `%USERPROFILE%\.codex`, or `CODEX_HOME` |
| Shared skills of Codex | `~/.agents/skills` | `%USERPROFILE%\.agents\skills` |
| State, log, backups | `~/.local/state/codex-mirror` | `%LOCALAPPDATA%\codex-mirror` |
| Settings | `~/.config/codex-mirror/settings.json` | `%APPDATA%\codex-mirror\settings.json` |

If one of the two apps has no folder, the home layer is skipped and nothing is created. Backups keep up to 10 copies per file.

## Update

- **Claude Code** checks the catalog when a session starts. Open a new session to pick up changes. If the version is stale, type `/plugin` in the chat and update the catalog and the plugin there.
- **Codex** refreshes Git catalogs at startup. If the version is stale, run in the terminal `codex plugin marketplace upgrade vladblad-mods-public`, repeat `codex plugin add codex-mirror@vladblad-mods-public` and approve the hook again in `/hooks`.

## Data and permissions

No key, account or server is involved. The plugin reads and writes only the settings files listed above. It reads `~/.claude.json` and `config.toml`, which may contain keys, and copies MCP server entries between them, including their `env` and header values, because that is what mirroring means. Keep them out of shared folders. On macOS the files the plugin writes anew (such as `config.toml`, `state.json`, `mirror.log`) are created readable only by you, and a backup copy keeps the permissions of its original.

## Uninstall

1. Ask your assistant in the chat: "Find the folder of the installed codex-mirror plugin and run `python3 scripts/codex-mirror.py uninstall` there" (on Windows `py -3`). It removes the plugin's own helper files from the state folder and any entries the mirror wrote into Codex's `hooks.json`.
2. Remove the plugin: `claude plugin uninstall codex-mirror@vladblad-mods-public` and `codex plugin remove codex-mirror@vladblad-mods-public` in the terminal.

What stays: every file the mirror already moved (rules, skills, subagents, MCP entries, the `# codex-mirror` line in `config.toml`) stays where it is. Remove them by hand if you do not want them. The previous versions of files the mirror changed are in the `backups` folder of the state folder (paths in the table above).
