# Token Economy

**English** · [По-русски](README.ru.md) · [Release notes](CHANGELOG.md) · [Install](#install)

**Claude Code and Codex** · 1.5.0 · Python 3.8+ available as `python3` · [MIT](../../LICENSE)

Keep long tasks moving without repeatedly loading the same files. Token Economy remembers successful reads and helps restore your decisions and reply language when the app compresses the conversation.

## Example

You ask an assistant to find an error in a short report. After checking a formula, it tries to load the same report again.

| Without the plugin | With Token Economy |
|---|---|
| The full report can enter the chat twice. | A matching second read is blocked. The assistant can use its first result. |
| You edit the report and ask for a new check. | The modification lets the assistant read it again. |

This check covers Claude Code's `Read` tool and simple `cat file` commands in Codex. Other tools may bypass it. Read history expires after 30 minutes or at compaction.

## Large files in Claude Code

When a text file exceeds **24,000 characters**, the first whole-file `Read` stops with a hint. The assistant can search with `grep`, pass `offset` or `limit`, or repeat the exact request once. The retry belongs to the same agent and session and requires an unchanged file. After a successful read the usual duplicate check applies. Compaction clears pending retries.

A request with [`allow_large: true`](https://code.claude.com/docs/en/tools-reference#read-tool-behavior) skips the size check (Claude Code 2.1.296+). The size check also skips images, PDFs, notebooks and unreadable files. The duplicate check and Claude Code’s own limits still apply.

To change the threshold, set `READ_GUARD_MAX_CHARS` in the environment. Set it to `0` to turn off only the size check. In a one-week sample, 21 whole-file reads exceeded 24,000 characters. None exceeded 1,000 lines.

### Optional limit for command output

In Claude Code 2.1.261 or later, try adding `"bashOutputMaxChars": 8000` to your `settings.json`. The plugin leaves this setting alone. For successful Bash and PowerShell commands above the limit, Claude Code saves up to 64 MiB and sends the path and up to 2,000 preview characters. [Failures follow separate rules](https://code.claude.com/docs/en/tools-reference#output-limits). This [setting](https://code.claude.com/docs/en/settings-reference#bashoutputmaxchars) takes precedence over `BASH_MAX_OUTPUT_LENGTH`.

In the same sample, 778 outputs over 8,000 characters accounted for 52% of Bash text. Only 55 exceeded 400 lines. The built-in limit keeps the file available for searches, so the plugin adds no [output rewrite](https://code.claude.com/docs/en/hooks#posttooluse-decision-control). Savings depend on how often the assistant opens the file.

### Codex

In Codex the duplicate check covers `cat` with one file and no options. It skips commands like `cat -n a` and `cat a b`. The plugin adds no file-size check or output changes there. Codex has its own [token budget for tool results](https://developers.openai.com/codex/config-reference/). Its [hooks](https://developers.openai.com/codex/hooks/) can deny a command before it runs or replace the result with feedback afterwards. They do not offer Claude Code’s `updatedToolOutput` field.

## On-demand cache audit

Ask “Compare token use before and after this change using these two logs.” Provide the files and the time range. The `cache-audit` skill runs in either client only on request.

- `usage` totals cached input and flags zero reads less than five minutes apart, including those following recorded compaction.
- `prefix` measures the exact shared start of two UTF-8 requests in characters and bytes.
- `compare` reports before and after totals and changes per request. Match tasks, model and output quality before attributing savings.

The script reads explicit local files and returns counts without prompt content. Cache share alone cannot measure subscription savings. Missing usage is reported. [Commands and input formats](skills/cache-audit/SKILL.md)

## Install

**Paste one request into your app.** If you use both apps, do this once in each. A ZIP download cannot track GitHub updates.

### Claude Code

```text
Install or update token-economy@vladblad-mods-public for my Claude Code user from the unpinned GitHub marketplace vladblad1/vladblad-mods-public. Verify the source and enable automatic updates for this marketplace. Check the version, three skills and nine hooks. Leave permissions unchanged.
```

Alternatively run these commands one at a time. Skip the first for an existing marketplace. For an installed plugin choose Update in `/plugin` instead of the second command.

```text
/plugin marketplace add vladblad1/vladblad-mods-public
/plugin install token-economy@vladblad-mods-public
```

In `/plugin`, choose **Marketplaces → vladblad-mods-public → Enable auto-update**. This setting covers installed plugins from this marketplace.

### Codex

```text
Install or update token-economy@vladblad-mods-public in Codex from the unpinned GitHub marketplace vladblad1/vladblad-mods-public. Verify the source. Show me the nine plugin hooks for review. If I used setup.py before, retire only Token Economy's old registrations after I trust the native hooks, by running python3 setup.py --check in the newly installed directory, then python3 setup.py --remove only if the preview lists solely legacy Token Economy items. Verify three skills and no duplicate hooks.
```

Alternatively run these in a terminal. Skip the first command if this Git source is already configured.

```sh
codex plugin marketplace add vladblad1/vladblad-mods-public
codex plugin add token-economy@vladblad-mods-public
```

For either method open `/hooks` in the Codex CLI. Review the Token Economy commands and trust only those you have checked. Skills are available before approval. Codex skips untrusted hooks and requires another review when hook definitions or bundled scripts change.

**Upgrading from setup.py.** First verify nine trusted plugin hooks from the new package's `codex/hooks.json`. Look for Installed plugin root in the Codex installation output. In that directory run `python3 setup.py --check`. If it lists only old Token Economy entries, run `python3 setup.py --remove`. Personal skills and notes stay in place. Skip this step on fresh installs.

Before removal, verify that the new loop check runs and that the notes directory matches. If the preview reports a different folder, preserve the old registrations and set SESSION_NOTES_DIR in the app first. Windows users need a working python3 command.

## Verify

Start a new chat. Look for `token-saving`, `cache-audit` and `subagent-models`. Ask for two identical reads of a small unchanged file. If the assistant actually attempts both reads with a supported tool, the second should be blocked. Reusing the first result without a second attempt does not exercise the guard.

## Update

- **Claude Code** checks after the first message in an interactive session. The check can take up to ten minutes to start. Open a new session to pick up changes. If the version is stale, refresh both marketplace and plugin in `/plugin`.
- **Codex** builds with Git marketplace refresh check at startup. Allow time for the download and start a fresh chat. If stale, verify an unpinned GitHub source, then run `codex plugin marketplace upgrade vladblad-mods-public` and repeat `codex plugin add token-economy@vladblad-mods-public`.

Compare the installed version with the [changelog](CHANGELOG.md). Both apps need GitHub access when they check for updates.

## Token use

The plugin also catches some unbounded shell loops and oversized screenshots in supported tools. It helps preserve task decisions before compaction and restores language guidance afterwards. The app controls when compaction runs.

The two original skill files in version 1.2.0 used **353 tokens, down from 532** in 1.1.0, a 34% reduction when both load. Notes and reminders also consume context. Total savings vary by task. [Measurement details](CHANGELOG.md)

## Data and permissions

No knowledge base, extra subscription or API key is required. Local Python scripts process commands, paths and conversation excerpts. There is no plugin server. Restored notes enter the model's context.

The assistant keeps the next step first in the note and up to seven reusable facts with sources last. Use a dedicated writable notes directory, default `~/.session-notes` or `SESSION_NOTES_DIR`. The plugin can save up to six recent user messages of up to 600 characters each. Cleanup removes old note files after 14 days. After a successful read, the plugin removes history files and empty retry markers in `~/.claude/state/read-guard` that have not changed for over two days.

## Uninstall

Use `/plugin uninstall token-economy@vladblad-mods-public` in Claude Code or `codex plugin remove token-economy@vladblad-mods-public` in the terminal for Codex. Start a new chat. Local notes and settings from the older installer remain. Review old note permissions and `autoCompactWindow` separately. Restoring a whole settings backup could overwrite newer preferences.
