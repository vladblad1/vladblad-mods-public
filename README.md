# vladblad-mods-public

Open mods (plugins) for **Claude Code** and **Codex** by Vlad Blad.

This repo holds our own mods and modified versions of other people's mods.

## Mods

| Mod | What it does | Works in |
|---|---|---|
| [**token-economy**](plugins/token-economy) | Spend less of your subscription limit: one long session with compaction and a session note instead of starting over, guards against re-reading unchanged files, full-size screenshots and endless shell loops. | Claude Code, Codex |

[Token Economy 1.1.0 — changes and measurements · Что изменилось и как измеряли](plugins/token-economy/CHANGELOG.md)

## Install

Open the mod's page above — it has install steps for Claude Code and for Codex.

Quick start in Claude Code:

```
/plugin marketplace add vladblad1/vladblad-mods-public
/plugin install token-economy@vladblad-mods-public
```

Then run the mod's installer — see [token-economy → Install](plugins/token-economy#install).

## На русском

Описание мода по-русски — [token-economy/README.ru.md](plugins/token-economy/README.ru.md).

## License

MIT — see [LICENSE](LICENSE).

## Maintainer release check

For a dual installation, finish each release on the maintainer's Mac. Confirm that the release commit is on GitHub `main`, follow [both update steps](plugins/token-economy/README.md#update), then run `python3 tools/check-token-economy.py` from that clean checkout. The check compares the installed Claude Code files, the catalog used by Codex and the configured Codex hooks. Verify any local skill overrides separately. Start fresh sessions to pick up updated skills. Do not report the installation as current if the check fails.
