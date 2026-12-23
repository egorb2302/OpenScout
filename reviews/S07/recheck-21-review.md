[high] src/scout/career.py:419 — F1. `The RAG pipeline was built by testing specialists.` и `…by Working Group members.` получают `resume_experience`. Проверка `METHOD_GERUNDS` пропускает чужого исполнителя — различать действие и именную группу, добавить регрессионные тесты на `unclassified`.
[medium] src/scout/career.py:422 — F2. `I built a RAG pipeline by fine-tuning a model on company data.` получает `unclassified`. Слово `company` ошибочно считается исполнителем — учитывать роль существительного в описании метода, добавить положительный тест на `resume_experience`.

Оба дефекта воспроизведены точечными вызовами Python. Предыдущие F1–F2 исправлены на исходных примерах. В сохранённом отчёте 403 теста прошли. Полный набор повторно не запускал. Блокирует выпуск F1.

Verdict: fix first (0 critical, 1 high, 1 medium, 0 low)