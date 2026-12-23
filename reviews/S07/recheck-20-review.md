[high] src/scout/career.py:368 — F1. `The RAG pipeline was built by a consulting firm.` и `…by a Python contractor.` получают `resume_experience`. Суффикс `ing` или название технологии скрывает чужого исполнителя — проверять всю именную группу, добавить регрессионные тесты на `unclassified`.
[medium] src/scout/career.py:364 — F2. `I built a RAG pipeline by using client feedback.` получает `unclassified`. Слово `client` ошибочно считается исполнителем — различать исполнителя и объект действия, добавить положительный тест на `resume_experience`.

Оба дефекта воспроизведены точечными вызовами Python. Предыдущие F1–F3 исправлены. В сохранённом отчёте 403 теста прошли. Полный набор повторно не запускал. Блокирует выпуск F1.

Verdict: fix first (0 critical, 1 high, 1 medium, 0 low)