# Communication Culture

**English** · [По-русски](README.ru.md) · **Version 0.2.0** · [Install](README.md#install) · [Changes](CHANGELOG.md)

Draft a work message and see what people have agreed to. Communication Culture identifies whose reply is still missing and helps you update everyone waiting for an outcome.

**Clear Writing is now part of Communication Culture.** If you use `clear-writing`, [switch to the new name](README.md#install) once in each app.

## When you're still waiting for an answer

Fictional example. An event organizer asked you to book a studio for Friday. It's 11 am. The photographer expects an address by noon. The studio hasn't replied. You plan to call and update both people by 3 pm.

**Before** — “The shoot's still up in the air. I'll be in touch.”

**After**

- **To the organizer** — “The studio hasn't confirmed Friday's booking yet. We may miss the noon deadline. I'll call them and update you and the photographer by 3 pm.”
- **To the photographer** — “The studio hasn't replied. I may not have the address by noon. Would an update by 3 pm work for you?”

Once the studio confirms, let both people know. The organizer may need the booking number. The photographer needs the address, arrival time and a contact at the studio.

The plugin drafts messages. It doesn't send them, monitor conversations or store commitments. It comes with no integrations for email, calendars or messaging apps.

## Try it

Paste a conversation and ask “What have we agreed to? Whose reply is missing? Draft a short message for each person.”

| What you need | What a useful response looks like |
|---|---|
| Acknowledgment | “Seen” or a reaction everyone understands. No need to acknowledge the acknowledgment. |
| An answer | Answer the question or say what you'll check and when you'll reply. |
| Approval | Everyone named responds individually. Agree, disagree or ask a question. A request for more time leaves the decision open. |
| Someone to take the task | “I'll take it and report back by Friday.” If you can't take it, explain why promptly. |
| An update about a delay | Warn everyone waiting as soon as the deadline is at risk. Check back when promised, even without news. |
| A handoff | Name the next person and share the goal, materials, remaining work and deadline. You're responsible for the handoff until they explicitly accept. |
| A result | Tell the person who asked what happened and what comes next. Give the partner the details relevant to them. |

Silence leaves the question open. “Seen” confirms receipt. “I'll take it” means someone has accepted the task. The person communicating with a partner keeps them informed until someone explicitly takes over that role.

### Other requests to try

- **Respect for time.** “Shorten this email. What can we settle in writing before the meeting?”
- **Disagreement.** “Show what I disagree with and why. Remove guesses about my colleague's motives.”
- **Meetings.** “Separate decisions from proposals. What did each person take on? What's still open?”
- **Ethics and corrections.** “I got the amount wrong. Draft a correction for everyone who saw the error. Keep the private conversation out of it.”

## Clear Writing

Edit messages and instructions in English and Russian. Explain tables, check calculations, hand off work and justify decisions. For a purchase, compare total cost and delivery dates. For a stock request, check what's included in the total and how much is available to use.

- “Caption this table for my manager. What changed? What data is missing?”
- “Prepare a handoff for my vacation. Here are my notes…”
- “I didn't understand your explanation. Use an example to show what I need to do.”
- “Rewrite the email in Russian. Give me feedback in English.”

Every draft in another language comes with a full translation into your language, even after a small edit. You can ask to skip the translation.

## Install

Use either Claude Code or Codex with plugin support and access to GitHub. If you use both, install and verify the plugin separately in each.

**Upgrading from Clear Writing 0.1.13?** The plugin ID changed from `clear-writing` to `communication-culture`. Refresh the marketplace and look for the new name. If it's missing, install it manually. Wait until verification succeeds before removing any old entry yourself. The requests below also work for a first installation.

### Claude Code

Claude Code versions that support [plugin renames](https://code.claude.com/docs/en/plugins/host-marketplace#migrate-users-with-a-renames-map) may transfer your setting without installing the new files. Check the installed version even if the setting changed. Paste this request into Claude Code.

```text
Open the unpinned GitHub marketplace vladblad1/vladblad-mods-public in Claude Code.
If already connected, verify the source and refresh it.
If communication-culture@vladblad-mods-public is missing, install only that plugin.
Show the source, version and enabled state.
Show where to turn on Auto-update for the whole marketplace. Leave that choice to me.
Show me how to verify the installed plugin in a new chat.
Preserve other plugins, personal settings and files. Leave any remaining old entry in place.
```

To install manually, enter these commands one at a time in Claude Code chat. If already connected, refresh the marketplace in `/plugin` and skip the first command.

```text
/plugin marketplace add vladblad1/vladblad-mods-public
/plugin install communication-culture@vladblad-mods-public
```

### Codex

Refreshing the marketplace alone can leave `clear-writing` active. Add `communication-culture` first, verify it and then remove the old entry. Paste this request into Codex.

```text
Open the unpinned GitHub marketplace vladblad1/vladblad-mods-public in Codex.
If already connected, verify the source and refresh it.
If communication-culture@vladblad-mods-public is missing, install only that plugin.
Show the source, version and enabled state.
Show me how to verify the installed plugin in a new chat.
Preserve other plugins, personal settings and files. Leave any remaining old entry in place.
```

To install manually, open **Plugins** or run these commands in a terminal. If already connected, run `codex plugin marketplace upgrade vladblad-mods-public` instead of the first command.

```sh
codex plugin marketplace add vladblad1/vladblad-mods-public
codex plugin add communication-culture@vladblad-mods-public
```

### Verify in a new chat

1. Find **Communication Culture** from `vladblad-mods-public` in installed plugins. Check that it's enabled.
2. Ask “Communication Culture, what version is loaded? Verify all bundled files.” Compare the answer with the [latest release](CHANGELOG.md). This release is **0.2.0**. Look for matching versions of the skill, reader and Codex helper, 15 of 15 references and both manifests.
3. Ask “Two people were asked to approve a design. One said ‘Seen’ and the other hasn't replied. Who approved it?” Neither has approved it. One acknowledged receipt and the other hasn't answered.
4. Ask to simplify “Please proceed with the collection of samples before lunch.” One possible answer is “Please collect the samples before lunch.”
5. If upgrading, you can now disable or remove just the old `clear-writing` entry. Keep the marketplace, other plugins and personal files. Open a fresh chat and check that only one copy of Communication Culture is active.

If you choose removal in Codex after verification, run `codex plugin remove clear-writing@vladblad-mods-public`. Skip it if the old entry is gone.

If verification fails, keep the old entry and [update the plugin](README.md#updates-and-removal).

## Data and permissions

Text in the chat is enough. You can attach a file or name a source you have access to. Switch with “Use only the attached sheet B.” Stop using sources with “From now on, use only the text in this message.”

The plugin leaves originals and permissions unchanged. Switching sources and uninstalling the plugin leave chat history intact. Retention depends on your app and service settings. Keep passwords and access keys out of drafts.

## When a second reader helps

Simple edits need only one response. Handoffs, decisions, high-impact instructions and explicit requests for review call for one independent read. You can ask to skip it.

**You can review real internal messages.** Try “Read this as my colleague. What would you do, by when, and what would you need to ask me?”

A reader in the same app receives the recipient-facing text with actual names, amounts, dates and links. The plugin leaves out the author's private notes and unrelated conversations. The app may add its own general instructions. The reader doesn't open links. Include the relevant rows, headers and units when asking for a table review.

- **Claude Code** runs a reader without file, shell or network tools.
- **Codex** can run a separate restricted session. This option requires macOS, Codex in the standard Applications folder, Python 3.9+ and a ChatGPT sign-in with access to GPT-6.2 Sol. The request limit is 64,000 bytes including formatting. Larger requests get a warning. You can ask for a separate review of a selected excerpt. When the helper is known to be unavailable before launch, Codex can use its built-in reader if permitted.

If you decline the launch or the check fails, you get a draft with a notice that independent review didn't take place. There's no automatic retry. Ordinary editing needs no Python, separate API key or background service.

Review uses your current plan. Usage varies with the model and text length.

## Updates and removal

- **Claude Code.** For automatic updates, open `/plugin` → **Marketplaces** → **vladblad-mods-public** and enable **Auto-update**. This applies to the entire marketplace. The first message in an interactive chat starts a delayed check.
- **Codex.** Builds that support Git marketplace refresh check at startup.

Updates require a connected, unpinned GitHub marketplace. ZIP files and standalone folders don't track GitHub. After a download, open a new chat and [verify again](README.md#verify-in-a-new-chat). If the previous version remains, update the marketplace and the installed plugin through the manager. If no update is offered, reinstall only `communication-culture@vladblad-mods-public`.

To disable or remove the plugin, select **Communication Culture** → **Disable** or **Uninstall**. Open a new chat. You can keep the other plugins.

## Local checks

From the repository root, run `python3 plugins/communication-culture/tests/check.py`, `python3 plugins/communication-culture/tests/regression.py` and `python3 -B plugins/communication-culture/tests/test_reader.py` with Python 3.10+. Check each client separately. A file comparison cannot establish which version a running session loaded.

[MIT license and copyright](https://github.com/vladblad1/vladblad-mods-public/blob/main/LICENSE) · [Changes and credits](CHANGELOG.md)
