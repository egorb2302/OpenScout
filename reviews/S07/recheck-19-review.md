[high] src/scout/career.py:234 — F1. `The RAG pipeline was built by hand by Alice.` получает `resume_experience`. Первое `by` поглощает второе вместе с исполнителем — проверять каждую конструкцию `by` отдельно, добавить регрессионный тест.
[high] src/scout/career.py:339 — F2. `The RAG pipeline was built by the design team.` получает `resume_experience`. Исключение для `design` скрывает чужого исполнителя — проверять всю именную группу, добавить тест на `unclassified`.
[medium] src/scout/career.py:346 — F3. `I built a RAG pipeline by fine-tuning a model.` получает `unclassified`. Новый фильтр отклоняет неизвестные способы выполнения работы — различать исполнителя и описание метода, добавить положительный тест.

Все три случая воспроизведены точечными вызовами Python. Сохранённый отчёт показывает 403 пройденных теста. Полный набор повторно не запускал. Блокируют выпуск F1 и F2.

Verdict: fix first (0 critical, 2 high, 1 medium, 0 low)