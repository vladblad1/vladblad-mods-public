# Communication Culture 0.2.0

## Version check

Report the version in the loaded SKILL.md heading. Compare it with the installed SKILL.md and the fifteen references in this folder, including this file. Check ru.md, ru-examples.md, en.md, en-examples.md, instruction.md, communication.md, table.md, handoff.md, decision.md, purchase.md, stock.md, reply.md, reply-examples.md, reader.md and version.md. From the plugin root (two levels above the skill directory), also check agents/reader.md and the version field in .claude-plugin/plugin.json and .codex-plugin/plugin.json. Each Markdown file must start after any front matter with a single matching Communication Culture version heading.

Always give separate counts of matching references out of 15 and matching manifests out of 2, even on success. Report installed skill, agent and helper status separately. Check that scripts/reader.py beside SKILL.md has exactly one VERSION assignment matching the loaded version. Do not run it for this check. Name every missing, unreadable, invalid or mismatched file. Count only verified matches. If incomplete, say the check failed. Flag mixed versions as potentially stale.

If the loaded path identifies a local preview or an unexpected marketplace, name that source and flag that it may miss public updates. For the public release, advise installing communication-culture@vladblad-mods-public from GitHub and verifying it before disabling the old copy. Never change settings or remove a copy during a version check. If the source cannot be determined, say so.

Suggest updating the installed plugin through the app’s marketplace if offered, then repeating the check in a new chat. A catalog refresh alone cannot verify installed files. Never contact a remote service here.

The latest upstream version is unknown without a separate check.
