<!-- autopilot:start -->
# vladblad-mods-public

Открытый каталог модов для Claude Code и Codex: Token Economy, Communication Culture, Claude ↔ Codex Mirror (`plugins/codex-mirror`), Book Narrator, Health Guardian. Python 3.11+, только стандартная библиотека.

## Команды

Установки и сборки нет. Мод ставится из каталога (`.claude-plugin/marketplace.json`, `.agents/plugins/marketplace.json`).

```
python3 tools/test-codex-mirror.py          # все испытания зеркала (на Windows — в GitHub Actions)
python3 tools/test-token-economy.py         # соседний мод не сломан
python3 tools/check-codex-mirror.py <папка установленного мода>   # сверка с исходниками, PASS/FAIL
claude plugin marketplace add <клон> && claude plugin install codex-mirror@vladblad-mods-public
codex plugin marketplace add <клон> && codex plugin add codex-mirror@vladblad-mods-public
echo '{"cwd":"<проект>"}' | python3 plugins/codex-mirror/scripts/codex-mirror.py session-start --host claude
python3 plugins/codex-mirror/scripts/codex-mirror.py status   # также: sync [--project PATH], uninstall
```

Одно испытание (имя файла с дефисом, `-m` не работает; вместо `Projects` — класс из `tools/test-codex-mirror.py`, можно `Projects.test_имя`):

```
python3 -c "import importlib.util,sys,unittest;s=importlib.util.spec_from_file_location('t','tools/test-codex-mirror.py');m=importlib.util.module_from_spec(s);sys.modules['t']=m;s.loader.exec_module(m);unittest.main(module=m,argv=['x','Projects'])"
```

Запуск мода и его установка — только с пробными `HOME`, `USERPROFILE`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `CODEX_MIRROR_STATE`, `CODEX_MIRROR_CONFIG` во временной папке: иначе он правит настоящие настройки.

## Где что лежит

- `plugins/codex-mirror/scripts/codex-mirror.py` — вход (session-start, sync, status, uninstall); `scripts/codex_mirror/` — модули; `scripts/codex-hook-adapter.py` — переходник проверок Claude для Codex.
- Архитектура зеркала (поток данных, модули, запускатель, `adapter_policy`, файл настроек): `docs/architecture.md`.
- Решения «почему так»: `docs/adr/`; словарь: `CONTEXT.md`.
- `plugins/codex-mirror/hooks/hooks.json` (Claude) и `codex/hooks.json` (Codex) — проверки начала сессии; для людей — `README.md`, `README.ru.md`, `CHANGELOG.md` рядом.
- `tools/` — испытания и сверки модов; `.github/workflows/codex-mirror.yml` — испытания на windows-latest и macos-latest.

## Подводные камни

- Репозиторий открытый: в коде и документах мода нет личных путей, почты, имён владельца и слов личной системы; испытание `test_no_personal_traces` ищет их только в зеркале, остальные моды перед коммитом просмотри сам (глобальный git у владельца может сам отправлять сохранения).
- Запись файлов — только `platform.write_atomic`; ветвление по `os.name`/`sys.platform` — только в `platform.py` и переходнике; пути — `pathlib`.
- Каждый исполняемый файл в начале переводит вывод в UTF-8 (`reconfigure` в `try`), иначе русский текст роняет программу на Windows.
- `python3` на Windows может быть заглушкой Магазина: в хуках запасные `py -3` и `python`.
- Проверки Claude в Codex на Windows идут через bash из Git for Windows; зависшая проверка гасится заданием Windows (Job Object), `taskkill /T` дерево MSYS не находит.
- Первый прогон слоя только показывает план (пробный прогон): «ничего не записано» не значит поломку.
- `GuardedMirror` не пишет путь этой машины в файлы, которые отслеживает git; `__pycache__` в папке мода запрещён (`sys.dont_write_bytecode`).
- `plugins/token-economy`, `plugins/communication-culture` при работе над зеркалом не трогать.

## Окружение

- `CODEX_MIRROR_STATE`, `CODEX_MIRROR_CONFIG` — папки состояния и настроек вместо стандартных.
- `CODEX_MIRROR_BASH` — путь к bash для проверок Claude в Codex (только он, без поиска).
- `CODEX_MIRROR_FORCE_COPY=1` — копия навыков вместо ссылки (испытания).
- `HOME`, `USERPROFILE`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME` — переопределяют домашние папки программ.

## Как здесь работает Autopilot

Сборка ведётся навыком `/autopilot`. Требования, спецификация и таски — в `.autopilot/`.
Прогресс — `.autopilot/dashboard.html`. Требование из `manifest.md` может снять
только пользователь. Прерванную сборку продолжает «продолжи автопилот».

### Правка без автопилота

Мелкий баг или доводка после сборки — обычная сессия, без прогона.

Сначала прочитай:
1. `.autopilot/PROGRESS.md`, если он есть в твоей копии (в открытый каталог папка не входит), — что не доделано, известные баги, о чём договорились с пользователем.
2. Что правили после последней сборки — первая строка таблицы в «История git».
3. Только если правка их касается: почему сделано так — `docs/adr/`; что значат слова — `CONTEXT.md`;
   что именно просили — `manifest.md` в папке сборки (указана в начале `PROGRESS.md`).

После правки:
- коммит — по правилам из «История git»;
- строка в «Правки без автопилота» в `PROGRESS.md`: дата — что — почему;
- починенный пункт из «Не доделано» или «Известные баги» — удали;
- договорились с пользователем о том, что следующая сборка не должна пересматривать, —
  строка в «Договорились», его словами.

### История git

Целиком не читай — бери срез под вопрос:

| Вопрос | Команда |
|---|---|
| что правили после последней сборки | `git log --oneline "$(git log -1 --format=%h --grep='^Autopilot: сборка сдана')"..HEAD -- . ':(exclude).autopilot'` |
| всё, что делали ради требования | `git log --oneline --grep="R02"` |
| история файла | `git log --oneline -10 -- <файл>` |
| когда появился или исчез код | `git log --oneline -S "<фрагмент>"` |
| почему строка такая | `git blame -L <с>,<по> <файл>`, затем `git show <sha>` |
| что внутри коммита | `git show --stat <sha>` |

Срез длиннее ~30 коммитов — отдай его субагенту и возьми выжимку в десять строк.

Коммит: заголовок — что (`fix: даты в одном формате`), тело — почему, трейлер
`--trailer "Requirements: R02"`, если правка касается требования из `manifest.md`.
Заголовок `Autopilot: сборка сдана` пишет только автопилот — по нему находят последнюю сборку.
<!-- autopilot:end -->
