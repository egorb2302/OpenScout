[high] src/scout/contacts.py:15 — F1 C10. Экспорт сохраняет приватные приглашения `https://discord.com:443/invite/abcxyz` и контакты LinkedIn с явным портом — распознавать порт сразу после домена, до проверки пути, добавить регрессионные тесты.
[high] src/scout/career.py:236 — F2. `Alice has built a RAG pipeline` и `Alice successfully built a RAG pipeline` получают `resume_experience`, подтверждая чужой опыт — учитывать вспомогательные глаголы и наречия между субъектом и действием.
[high] src/scout/career.py:126 — F3. `I am ready to build a RAG pipeline` получает `resume_experience`, хотя работа ещё не выполнена — распознавать `ready to` с формами `be` как намерение и добавить тесты.
[medium] src/scout/career.py:233 — F4. `I built a RAG pipeline by hand` и `I built a RAG pipeline by combining tools` получают `unclassified` — различать исполнителя пассивной конструкции и способ выполнения действия.

Блокируют выпуск F1, F2 и F3. Все четыре замечания воспроизведены точечными вызовами Python. Сохранённый отчёт содержит 403 успешных теста. Полный набор повторно не запускал. Файлы не изменял.

Verdict: fix first (0 critical, 3 high, 1 medium, 0 low)