# Архитектура мода Claude ↔ Codex Mirror

Корень мода — `plugins/codex-mirror/`. Решения «почему так» — `docs/adr/`, словарь — `CONTEXT.md`. Только стандартная библиотека Python 3.11+.

## Поток данных

1. Старт сессии Claude (`hooks/hooks.json`) или Codex (`codex/hooks.json`) запускает `scripts/codex-mirror.py session-start --host claude|codex`. Таймеров и служб нет (ADR 0006).
2. Вход берёт замок (`mirror.lock` в папке состояния), читает `settings.json`, обходит слои: общий, проект сессии, `always_projects`. Созданное в проекте дописывается в `.git/info/exclude`.
3. Слой — пара папок Claude и Codex. Шаги слоя по порядку: правила, навыки, ритуалы (команды `.claude/commands`), проверки, помощники, подключения (MCP). Сломанный шаг не останавливает остальные.
4. Каждый файл обрабатывает `Mirror.pair`: по хэшам из `state.json` видно, какая сторона изменилась. Главная — Claude. Изменились обе и переводы разные — файлы не трогаются, строка человеку (правка с двух сторон).
5. Первый прогон слоя — пробный: только строки плана и отметка в `state["planned"]`, настоящая запись со второго.
6. Из Codex в Claude не переносятся проверки и MCP (клонированный чужой репозиторий мог бы подложить их); навыки и помощники переносятся.
7. Строки человеку собирает `Report`; в чат уходит только то, что требует внимания, обычный прогон молчит.

## Модули `scripts/codex_mirror/`

| Файл | Границы |
|------|---------|
| `platform.py` | Всё, что зависит от системы: пути (`claude_home`, `codex_home`, `state_dir`, `config_dir`), замок, атомарная запись, резервные копии, связки папок (symlink, junction, копия с меткой). Ветвление по системе — только здесь и в переходнике |
| `settings.py` | Чтение `settings.json` из папки настроек; испорченное поле → умолчание и строка в `problems` |
| `report.py` | `Report.add/deliver`: виды строк, «показать один раз» по `once_key`, отправка строк о правке с двух сторон внешней командой |
| `core.py` | `Mirror`, `Layer`, `pair`, шаги слоя, перевод форматов (проверки, помощники в TOML, MCP) |
| `rules.py` | `CLAUDE.md` ↔ `AGENTS.md`; ключ `project_doc_fallback_filenames` в `config.toml` Codex (ADR 0007) |
| `projects.py` | Корень проекта, общий ключ рабочих копий git, `info/exclude`, «отслеживается ли файл» |
| `launcher.py` | Запускатель проверок (ниже) |

Вход `scripts/codex-mirror.py` содержит `GuardedMirror`: не пишет путь этой машины в файл, который отслеживает git.

## Проверки Claude в Codex (стадия Б)

- Проверки Claude переводятся в `hooks.json` Codex только при наличии переходника.
- В запись Codex пишется не путь внутри мода, а `launcher.py` из папки состояния (ADR 0001). Текст проверки — в `--cmd64` (base64, ADR 0002). Запускатель по `plugin-root.txt` зовёт переходник текущей версии, поэтому обновление мода не требует повторного одобрения в Codex.
- `scripts/codex-hook-adapter.py`: вход Codex → форма Claude → `[bash, "-c", cmd]` → ответ обратно. На Windows bash берётся только из Git for Windows, найденного от `git` на `PATH` (ADR 0003); зависшая проверка гасится заданием Windows, не `taskkill` (ADR 0004).

## Политика `adapter_policy`

- Необязательный внешний файл Python, путь — в `settings.json` (ADR 0005). Переходник грузит его через `importlib`; сбой загрузки не роняет сессию: проверки идут с заглушками `Stubs` и строкой человеку.
- Функции (все необязательные): `actor_id`, `requires_live_tool_state`, `plan_hook`, `resolve_scope`, `health_context`, `event_run`, `before_run`. Список — `POLICY_NAMES` в переходнике.
- Политика — исполняемый код с диска: править `settings.json` может только владелец.

## Файл настроек

`settings.json` в папке настроек (`CODEX_MIRROR_CONFIG`, иначе `~/.config/codex-mirror` или `%APPDATA%\codex-mirror`). Поля: `always_projects`, `conflict_report` (`"chat"` или команда), `codex_model`, `adapter_policy`. Описание для пользователя — раздел «Settings file» в `plugins/codex-mirror/README.md`.

## Состояние

Папка состояния (`CODEX_MIRROR_STATE`, иначе `~/.local/state/codex-mirror` или `%LOCALAPPDATA%\codex-mirror`): `state.json` (`files`, `shown`, `planned`), `mirror.log`, `backups/`, `launcher.py`, `plugin-root.txt`.
