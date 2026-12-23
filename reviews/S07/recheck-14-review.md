[high] src/scout/contacts.py:123 — F1 C10. Экспорт Markdown сохраняет приватные приглашения `https://join.slack.com/t/private/shared_invite/zt-xyz` и контактные ссылки Calendly. Экранирование оставляет адрес восстановимым — удалять контактные URL до экранирования, добавить регрессионные тесты экспорта.
[high] src/scout/career.py:1040 — F2. Фразы `Previously, my colleague built a RAG pipeline.` и `I watched my colleague build a RAG pipeline.` получают `resume_experience`, ошибочно подтверждая опыт владельца — проверять субъект действия во всей конструкции, при неопределённости возвращать `unclassified`.
[medium] src/scout/career_extract.py:654 — F3. В требовании `Python and either Java or Kotlin` все три навыка попадают в одну группу альтернатив, обязательный Python теряет прямой голос — учитывать `either` как начало подвыражения OR и добавить тест SQL-подсчёта.

Блокируют выпуск F1 и F2. Все три случая воспроизведены точечными вызовами Python. Полный набор тестов не запускал согласно правилам ревью.

Verdict: fix first (0 critical, 2 high, 1 medium, 0 low)