# Clear Writing

[По-русски](README.ru.md) · [Changes](CHANGELOG.md)

Write messages, explain tables, hand work to a colleague and justify decisions in English or Russian. Use Claude Code or Codex on its own. No separate API key, background service or company glossary is required.

**Version 0.1.12** · [Install](README.md#install) · [Try it](README.md#try-it)

## A handoff in practice

Fictional example.

**Before** — “I'm out tomorrow. Check returns, especially order 17.”

**Clear Writing asks** — “Where is the returns list? What should your colleague check for order 17, and by when?”

**After you answer** — “By noon tomorrow, open the Returns tab in the orders sheet and check whether the refund for order 17 went through. If it did, mark it Refunded. Otherwise, send the order number to Accounting.”

For a purchase request, the plugin compares the full cost and delivery dates, shows the math and explains the recommendation. If the purpose and offers are missing, it asks for them first.

## Install

Choose your app and paste the command or request into its chat. If prompted, check the plugin name and source before confirming.

**Claude Code**

```text
/plugin install clear-writing --marketplace vladblad1/vladblad-mods-public
```

Open `/plugin` → **Marketplaces** → **vladblad-mods-public** and enable **Auto-update** once for this marketplace. If your version of Claude Code does not recognize the install command, use this request instead.

> Install only Clear Writing (clear-writing) from https://github.com/vladblad1/vladblad-mods-public using Claude Code’s plugin manager. Connect the Git marketplace without pinning a version. Show me where to enable Auto-update for the marketplace. Show the installed plugin name, version and enabled state. If installation is unavailable, tell me why.

**Codex**

> Install only Clear Writing (clear-writing) from https://github.com/vladblad1/vladblad-mods-public using Plugins in Codex. Connect the Git marketplace without pinning a version. Show the installed plugin name, version and enabled state. If installation is unavailable, tell me why.

### Check the installation in either app

Find **Clear Writing** in your installed plugins and make sure it is enabled. Open a new chat and ask “Clear Writing, what version is loaded? Verify all bundled files.” Compare the result with the version at the top of this page. See [updates](README.md#updates-and-removal) if files are missing or versions differ.

Now try “Clear Writing, simplify ‘Please proceed with the collection of samples before lunch.’” Expect “Please collect the samples before lunch.”

## Try it

- “Clear Writing, prepare a handoff for my vacation. Here are my notes…”
- “Caption this table for my manager. Explain the change and flag missing data.”
- “Ask an independent reader what they would do after reading this and where they would have to guess.”
- “Rewrite the email in English. Give me feedback in Russian.”
- “Clear Writing, I did not understand your answer. Explain it with an example and tell me what I need to do.”

Attach a file or select a source in the request. Switch with “Use only the attached sheet B.” Disconnect with “From now on, use only the text in this message.” This leaves existing permissions and chat history intact. The plugin prepares drafts. It does not send messages or edit originals.

## When a second reader helps

Simple edits use the main model. Handoffs, decisions, high-impact instructions and explicit review requests call for one independent response. That uses your current plan. Subscription costs have yet to be measured reliably.

Claude Code uses a dedicated reader configured without file, shell or network tools. In Codex the plugin can start a short, restricted session through the installed app. This option is available on macOS with the app in /Applications. It accepts up to 64,000 bytes per request, including formatting. Larger requests get a warning and are never silently truncated. Only this reader option requires Python 3.9+ and an active ChatGPT sign-in with access to GPT-6.2 Sol. Regular editing works without Python. Codex may ask for permission to run the reader. If you decline, you get a draft without independent review. If the text exceeds the limit, select an excerpt and ask for a separate review of that excerpt. No permanent service is installed. In a read-only session, with limited network access, or if the helper is unavailable before launch, the app can use its built-in reader where permitted. A failed check is never retried automatically.

**You can review real internal messages.** Paste your draft and ask “Clear Writing, read this as my colleague. What would you do, by when, and what would you need to ask me?”

The plugin gives a second reader in the same app the recipient-facing text with actual names, amounts, dates and links. It leaves out unrelated conversations and the author’s private notes. The reader does not open links. If the recipient needs figures from a table, include the relevant rows, headers and units.

The app may add its own general instructions. Keep passwords and access keys out of the draft. The plugin reports when the reader was unavailable or saw only part of the text.

## Updates and removal

In Claude Code, turn on **Auto-update** once for **vladblad-mods-public**. This setting applies to the entire marketplace. Codex checks a connected Git marketplace at startup.

If you tried a local copy, first install the GitHub version. Then disable the old copy in the plugin list. Keep only **clear-writing@vladblad-mods-public** enabled for this plugin.

Ask in a fresh chat, “Clear Writing, what version is loaded? Verify all bundled files.” Compare it with the intended release. Look for matching versions for the skill, reader and Codex helper, 14 of 14 references and 2 of 2 manifests. If stale, ask the app to update the installed plugin through its manager and repeat in a fresh chat. If no update is offered, reinstall only this plugin from the same marketplace.

Select **Clear Writing** in installed plugins and choose **Disable** or **Uninstall**. Open a new chat. You can keep the other plugins.

## Local checks

From the repository root, run `python3 plugins/clear-writing/tests/check.py`, `python3 plugins/clear-writing/tests/regression.py` and `python3 -B plugins/clear-writing/tests/test_reader.py` with Python 3.10+. Check each client separately. A file comparison cannot establish which version a running session loaded.
