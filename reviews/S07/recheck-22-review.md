[high] src/scout/career.py:422 — F1. Чужой опыт засчитывается как собственный. `The RAG pipeline was built by a consulting firm last year.` и `The RAG pipeline was built by Alice using Python.` получают `resume_experience` — определять исполнителя до временных уточнений и описания метода, добавить оба регрессионных теста.
[medium] src/scout/career.py:422 — F2. `I built a RAG pipeline by working with a consultant.` получает `unclassified`, поскольку консультант ошибочно считается исполнителем — различать исполнителя и дополнение после `working with`, добавить тест на `resume_experience`.

Обе регрессии воспроизведены точечными вызовами Python. Предыдущие F1–F2 исправлены на исходных примерах. В приложенном отчёте 403 теста прошли. Полный набор повторно не запускал. Блокирует выпуск F1.

Verdict: fix first (0 critical, 1 high, 1 medium, 0 low)