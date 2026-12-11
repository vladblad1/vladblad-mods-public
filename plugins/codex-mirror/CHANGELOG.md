# Claude ↔ Codex Mirror 0.1.0

[English setup](README.md#install) · [Установка](README.ru.md#установка)

## Что изменилось

- Первая версия. Плагин в начале сессии Claude Code или Codex переносит между программами правила (`CLAUDE.md` и `AGENTS.md`), навыки, слэш-команды, помощников и подключения MCP. Работает на macOS и Windows, нужен Python 3.11+.
- Codex попросит одобрить проверку плагина командой `/hooks`: при установке и после каждого обновления.
- Первый запуск в новом месте только показывает план. Запись начинается со следующей сессии.
- Проверки Claude в Codex в этой версии не переводятся, проверки Codex в Claude не переносятся.
- Необязательный файл настроек: `always_projects`, `conflict_report`, `codex_model`.

## Changes

- First release. At session start in Claude Code or Codex the plugin mirrors rules (`CLAUDE.md` and `AGENTS.md`), skills, slash commands, subagents and MCP servers between the two apps. Runs on macOS and Windows and needs Python 3.11+.
- Codex asks you to approve the plugin hook with `/hooks`, at install and after every update.
- The first run in a new place only shows a plan. Writing starts with the next session.
- Hooks of Claude are not translated to Codex in this version, and hooks of Codex are not moved to Claude.
- Optional settings file: `always_projects`, `conflict_report`, `codex_model`.
