# Communication Culture · Культура коммуникации

## 0.2.0 · Communication Culture / Культура коммуникации

- Ask each person for the response the situation calls for. Distinguish receipt, approval, taking a task and reporting its outcome. Draft separate updates for the requester and a partner, including delays and handoffs.
- Prepare for meetings, disagree respectfully and correct mistakes without disclosing private details. Clear Writing remains part of the same plugin, including full translations and independent review.
- The plugin ID changed from `clear-writing` to `communication-culture`. [Check the new installation](README.md#install) once in each app before removing any old entry.
- Для каждого адресата плагин подскажет подходящий ответ. Получение, согласие, приём работы и результат различаются. При задержке или передаче дела можно подготовить отдельные сообщения инициатору и партнёру.
- Плагин помогает подготовиться к совещанию, выразить несогласие и исправить ошибку без разглашения личных сведений. Раздел «Ясная речь» сохраняет полный перевод и независимую вычитку.
- Имя плагина изменилось с `clear-writing` на `communication-culture`. [Проверьте установку](README.ru.md#установка) в каждой программе перед удалением прежней записи.

## 0.1.13 · Full translation every time / Полный перевод каждый раз

- A draft in another language always comes with a complete translation into your language, even when it is shown again after a small edit. You do not need to scroll back to an earlier message.
- Под черновиком на другом языке всегда стоит полный перевод на ваш язык. Он есть и при повторном показе после мелкой правки. Искать прежний перевод выше в переписке не нужно.

## 0.1.12 · Task-specific guides / Справки по задаче

- Load purchase, stock and handoff checks only when needed. A combined request uses all relevant guides. Load sample edits and chat replies only on request.
- Правила закупки, проверки остатков и передачи дел открываются по задаче. Если в просьбе несколько задач, плагин читает все нужные разделы. Примеры правок и ответов в чате открываются по просьбе.

## 0.1.11 · Chat replies / Ответы в чате

- Add rules for the assistant's own chat replies. The first and last lines say what happened and what you need to do. Length depends on what you must decide. Long tasks restate progress. After a second misunderstanding the reply starts over from a concrete example.
- Добавлены правила для ответов самой программы в чате. Из первой и последней строки ясно, что случилось и что делать вам. Длина зависит от того, сколько вам нужно решить. В долгой работе ответ напоминает, что уже готово. Если вы дважды не поняли одно и то же, объяснение начинается заново, с примера.
- Ideas adapted from [i-have-adhd](https://github.com/ayghri/i-have-adhd) and [i-really-have-adhd](https://github.com/alexh/i-really-have-adhd). The wording is our own. / Идеи взяты из этих двух навыков, формулировки написаны заново.

## 0.1.10 · Internal messages / Рабочая переписка

- Review the actual message, handoff, purchase request or table excerpt in Claude Code and Codex. No fictional substitute or public-only restriction.
- В Claude Code и Codex читатель проверяет сам рабочий текст. Можно сохранить имена, суммы, сроки, номера заказов и ссылки. Обезличивать сообщение не нужно.

## 0.1.9 · Installation and updates / Установка и обновления

- Install from the Claude Code chat in one step. The version check now flags a local preview that may miss GitHub updates.
- Установите плагин одной командой в чате Claude Code. При проверке версии плагин предупредит, если загружена местная копия, которая может остаться без обновлений с GitHub.

## 0.1.8 · First public version / Первый открытый выпуск

- Ask for the location of missing handoff records. Keep each item’s language when requested.
- Require direct evidence that quantities overlap, even when both are in the same place. Use everyday wording when asking for clarification.

## 0.1.7 · Local preview

- Require separate evidence for inclusion and permission when some of a resource may be set aside. Ask only for missing facts.

## 0.1.6 · Local preview

- Ask the Claude reader to verify which amounts overlap and how much the recipient may use. Increase its reasoning effort from low to medium.
- Keep the same reader permissions and a single call per review.

## 0.1.5 · Local preview

- Keep numeric labels separate from quantities. Preserve the full requested amount.
- Check whether quantities overlap and who can use them before taking action. Keep discovery text consistent across both clients.
- Add a single-use Codex reader for fictional and public text. It runs on the current ChatGPT subscription with restricted permissions and never falls back to an API key.
- Choose the native reader up front in restricted Codex sessions.
- Reject missing answers, incomplete reads, tool attempts and unsupported clients. Do not retry a failed check automatically.
- Check the helper version along with the skill and both manifests.

## 0.1.4 · Local preview

- Fix the Claude Code reader launch and let the client return a complete answer.
- Start a fresh Codex reader for public and fictional text. In both apps, omit sensitive details, avoid hints and label fictional checks whenever access restrictions are unverified.
- Specify the feedback language for the reader. Ask about reserve allocation and missing purchase requirements before recommending an action.
- Detect stale catalog entries and mismatched package versions in offline tests.

## 0.1.3 · Local preview

- Add a version check for both plugin manifests, the skill, the reader and eight supporting files.
