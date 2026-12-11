# Claude ↔ Codex Mirror 0.2.0

[English setup](README.md#install) · [Установка](README.ru.md#установка)

## Что изменилось

- Проверки Claude (hooks) теперь работают в Codex. В `hooks.json` Codex пишется вызов постоянного запускателя из папки состояния плагина, а текст проверки Claude лежит в записи в base64. Переходник переводит вход Codex в вид Claude и ответ проверки обратно.
- После обновления плагина записи проверок в `hooks.json` не меняются, поэтому Codex не просит заново одобрять перенесённые проверки. Новая или изменённая проверка Claude меняет запись — её Codex покажет на одобрение.
- Проверка, которая не уложилась в свой срок, останавливается вместе с дочерними процессами. Сбой проверки или переходника не обрывает сессию Codex: приходит одна строка.
- На Windows проверкам Claude нужен bash из Git for Windows (git-scm.com). Без него проверки не запускаются, и плагин один раз пишет об этом.
- Проверки, которые ставят другие плагины Claude (с `CLAUDE_PLUGIN_ROOT` в команде), не переносятся.
- Настройка `adapter_policy` — путь к своему файлу Python с правилами запуска проверок. Без него проверки выполняются как есть.

## Changes

- Claude hooks now work in Codex. The plugin writes a call to a fixed launcher in its state folder into Codex `hooks.json`; the Claude hook text sits in the entry as base64. An adapter turns Codex input into the Claude form and the hook answer back.
- A plugin update does not change the hook entries in `hooks.json`, so Codex does not ask you to approve the mirrored hooks again. A new or changed Claude hook changes its entry, and Codex shows it for approval.
- A hook that runs past its timeout is stopped together with its child processes. A failing hook or adapter never ends the Codex session: you get one line instead.
- On Windows, Claude hooks need bash from Git for Windows (git-scm.com). Without it the hooks do not run and the plugin says so once.
- Hooks added by other Claude plugins (with `CLAUDE_PLUGIN_ROOT` in the command) are not mirrored.
- The `adapter_policy` setting is a path to your own Python file with rules for running hooks. Without it hooks run as they are.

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
