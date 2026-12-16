# Book Narrator

## 0.1.1 · 2026-12-16

Save one approved M4B to a destination you choose. The new `spoken-book-finish.py` command checks the completed book against the plan, export record and saved copy. It leaves files in place unless you request cleanup with `--remove-work`. Verify cloud delivery separately.

Вы выбираете, где сохранить один готовый файл M4B. Новая команда `spoken-book-finish.py` проверяет книгу по плану и отчёту о сборке, затем сравнивает её с сохранённой копией. Команда удаляет рабочие файлы только с параметром `--remove-work`. Загрузку в облако проверяйте отдельно.

## 0.1.0 · 2026-12-15

First public version for macOS. It prepares TXT and simple EPUB plans, resumes saved-voice narration, checks each part with an external Transcriber and assembles a chaptered M4B. The public package includes a read-only progress page and a 2 GiB working cache limit. The voice, models, Transcriber and scheduling integration are separate.

Первая открытая версия для macOS. Программа готовит текст из TXT и простых EPUB, продолжает озвучку с места остановки, проверяет запись через внешний Transcriber и собирает M4B с главами. В комплекте есть страница прогресса. Для рабочих файлов отведено 2 ГиБ. Голос, модели, Transcriber и планировщик подключаются отдельно.
