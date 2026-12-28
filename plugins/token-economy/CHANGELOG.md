# Token Economy 1.5.0 · 2026-12-28

**What changed**

- The session note now starts with the next step.
- It ends with up to seven reusable facts, each with its source.

**Why**

- After compaction the plugin restores only the first 5,000 characters of a note. The next step used to come last, so a long note could lose it.
- The assistant was never asked to keep findings outside the current step. A later question could require the same search again.

**Based on**

- Study [What Gets Lost in a Handoff?](https://arxiv.org/abs/2612.16320) (December 2026). With a 256-word limit, general summaries kept 61% of the full text's benefit on other questions. Summaries written for one question kept 25%. The study used research papers and did not let the model reopen the source.
- A count of 165 real notes on one computer: 3 had a section for facts or sources, 4 exceeded 5,000 characters.
- The effect on real chats has not been measured.

**Что изменилось**

- Заметка сессии теперь начинается со следующего шага.
- В конце заметки помощник пишет до семи фактов, которые пригодятся позже. У каждого указан источник.

**Почему**

- После сжатия плагин возвращает только первые 5000 знаков заметки. Раньше следующий шаг стоял последним и в длинной заметке мог пропасть.
- Помощника не просили сохранять находки, которые не нужны для текущего шага. Из-за этого поиск приходилось повторять.

**На основании чего**

- Исследование [What Gets Lost in a Handoff?](https://arxiv.org/abs/2612.16320) (декабрь 2026). При лимите 256 слов общая выжимка сохранила 61% пользы полного текста для других вопросов. Выжимка под один вопрос сохранила 25%. Опыт ставили на научных статьях, открыть исходный текст модель не могла.
- Подсчёт по 165 настоящим заметкам на одном компьютере: раздел с фактами или источниками есть в 3, длиннее 5000 знаков — 4.
- Пользу в настоящих переписках не измеряли.

**Evidence · Как проверяли**

Offline tests cover the order of note sections and restoring a long note. Hook definitions are unchanged. · Тесты без сети проверяют порядок разделов и возврат длинной заметки. Настройки автоматических проверок не менялись.

| Client · Программа | Automatic update at release · Автообновление на момент выпуска |
|---|---|
| Claude Code | Not verified for this version · Для этой версии не проверено |
| Codex | Not verified for this version · Для этой версии не проверено |

# Token Economy 1.4.0

- Claude Code and Codex now offer `cache-audit` on request. Check local usage, compare request prefixes and measure before and after. The nine existing hooks are unchanged.
- В Claude Code и Codex появился навык `cache-audit`. Он сравнивает начало запросов и расход токенов по журналам. Все девять автоматических проверок работают по прежним правилам.

# Token Economy 1.3.0

[English setup](README.md#install) · [Установка](README.ru.md#установка)

- **Claude Code.** Если текст длиннее 24 000 знаков, плагин предлагает прочитать часть или найти нужное место. Тот же помощник в том же сеансе может один раз повторить запрос, если файл не изменился. Порог задаёт `READ_GUARD_MAX_CHARS`, значение `0` отключает проверку размера. [Как настроить чтение и вывод команд](README.ru.md#большие-файлы-в-claude-code)
- **Claude Code.** The first whole-file read above 24,000 characters now suggests a range or search. One exact retry passes for an unchanged file. Set `READ_GUARD_MAX_CHARS` to change the limit or `0` to disable it. [Read and shell output settings](README.md#large-files-in-claude-code)
- **Claude Code и Codex.** При одновременном чтении двух файлов плагин теперь запоминает оба. Concurrent reads no longer overwrite each other’s history.
- **Codex.** Проверка размера не действует. Проверка повторов теперь пропускает `cat` с параметрами или несколькими файлами. The duplicate check now skips `cat` with options or multiple files. После обновления [снова одобрите изменённые проверки](https://developers.openai.com/codex/hooks/#plugin-bundled-hooks). The size check is Claude-only. Review changed plugin hooks again after updating.

---

# Token Economy 1.2.0

[English setup](README.md#install) · [Обновить вручную один раз](README.ru.md#установка)

## Что изменилось

- Claude Code и Codex теперь получают плагин из GitHub независимо. Для стороннего каталога в Claude Code включите автообновление. В Codex проверьте команды плагина и одобрите их. Старые подключения через setup.py можно убрать после перехода.
- На загрузку обеих инструкций уходит на 34% меньше токенов, чем в 1.1.0. Расход всего чата зависит от задачи.
- В Codex только обработчик заметок преобразует переписку. Остальные проверки пропускают эту работу.

## Changes

- Both clients can follow the GitHub marketplace independently. Enable auto-update for the third-party marketplace in Claude Code. Review native hooks in Codex before retiring the legacy adapter registrations.
- Shorter skill instructions save 179 tokens when both load in full. Only the Codex note handler converts transcripts now.

| o200k_base | 1.1.0 | 1.2.0 |
|---|---:|---:|
| Both complete SKILL.md files / Две инструкции целиком | 532 | 353 |
| Descriptions only / Только описания | 56 | 32 |

Each file was encoded separately. The first row includes the second. These figures measure text size. Total session savings vary.

---

# Token Economy 1.1.0

[По-русски](#ru) · [Update instructions](README.md#update)

## What changed and why

- **Shorter instructions.** Both skills and the messages that checks send to the model now use concise English. Short descriptions leave more room for the task when clients list available skills.
- **Reply language after compaction.** Previous versions counted Latin and Cyrillic letters and chose either English or Russian. A long English error could outweigh a short Russian question. The plugin now asks the model to follow the latest applicable language request, then the user's own request, then the previous conversation language. A translation target applies to that translation. The reminder covers progress updates too.
- **More context for the decision.** A question can come after a long pasted log. The plugin now keeps both ends of long messages and can restore saved context when the transcript rotates. The local limit remains six turns, with up to 600 original characters per turn. A model can still misinterpret ambiguous text.

No new service, permission or language package is required. Existing notes remain readable. The installer still uses Russian.

## Measurements

| Tokens in both skills | 1.0.6 | 1.1.0 | Reduction |
|---|---:|---:|---:|
| Description values alone | 321 | 56 | 83% |
| Complete files including descriptions | 1,566 | 532 | 66% |

We counted each UTF-8 `SKILL.md` separately with OpenAI's `o200k_base` encoding and summed the counts. For the first row we counted only the two unquoted description values. The rows overlap. These figures measure text size. Actual token use varies by model, client and task.

## Checks

All five local test suites passed, including simulated Claude Code and Codex compaction events. In one batched Codex comparison using synthetic transcripts, both versions produced the expected reply language in 12 of 12 cases. On 10 skill selection examples, the model chose the intended set 9 times with the old descriptions and 10 with the new ones. This was a classification exercise, not a test of automatic skill activation. We did not test live Claude replies.

<a id="ru"></a>

## Что изменилось и зачем

[Как обновить плагин](README.ru.md#обновление)

- **Сократили инструкции.** Оба навыка и подсказки для модели теперь на английском. Когда программа показывает модели список навыков, описания занимают меньше места.
- **Изменили выбор языка после сжатия переписки.** Раньше плагин считал буквы и выбирал только между русским и английским. Из-за длинного сообщения об ошибке на английском модель могла ответить по-английски на русский вопрос. Теперь плагин просит модель сначала учесть последнюю просьбу о языке, которая относится к текущему ответу. Если такой просьбы нет, модель ориентируется на язык вопроса. Если язык неясен, модель должна сохранить прежний язык разговора. Это касается и коротких сообщений о ходе работы. Просьба перевести текст меняет язык только для самого перевода.
- **Сохраняем начало и конец длинных сообщений.** После текста ошибки может стоять вопрос. Плагин сохраняет на компьютере до шести реплик, до 600 знаков из каждой. Если прежняя переписка недоступна, плагин может вернуть сохранённые реплики и заметку. Модель всё ещё может ошибиться при выборе языка.

Старые заметки подходят. Дополнительные разрешения, сервисы и языковые пакеты не нужны. Установщик остаётся на русском.

## Как измеряли

Счётчик OpenAI `o200k_base` показал, что два описания вместе сократились с 321 до 56 токенов (на 83%). Два полных файла вместе сократились с 1 566 до 532 токенов (на 66%). Описания уже входят в полные файлы. Сколько токенов уйдёт на задачу, зависит от модели и программы.

## Что проверили

Прошли все пять наборов автоматических проверок. В них программа воспроизводила сжатие переписки в Claude Code и Codex. Для каждой версии мы дали Codex по 12 вымышленных диалогов в одном запросе. С обеими версиями он ответил на ожидаемом языке во всех 12 случаях. Модель выбрала ожидаемый набор навыков в 9 случаях из 10 со старыми описаниями и в 10 из 10 с новыми. Автоматический запуск навыков в чате и ответы самой модели Claude не проверяли.
