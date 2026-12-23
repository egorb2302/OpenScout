[high] src/scout/contacts.py:14 — F1 C10. Экспорт сохраняет приватные ссылки Zoom и Google Meet с явным портом `:443`, включая пароль встречи — учитывать порт при распознавании URL и добавить тесты экспорта.
[high] src/scout/career.py:1048 — F2. `Alice built a RAG pipeline` и `The RAG pipeline was built entirely by Alice` получают `resume_experience`, подтверждая чужой опыт — проверять субъект действия и пассивного исполнителя с учётом наречий.
[high] src/scout/career.py:122 — F3. `I was about to build a RAG pipeline` и `I am preparing to build a RAG pipeline` получают `resume_experience` — распознавать подготовку и намерение до проверки практического опыта.
[medium] src/scout/career_extract.py:968 — F4. В `Python; (Java or Kotlin` ошибка второго сегмента выставляет `review_required` также корректному Python — ограничить обработку ошибок индексами атомов текущего сегмента.
[medium] src/scout/career.py:223 — F5. Новый фильтр профессий отклоняет собственный опыт `As a developer I built a RAG pipeline` — учитывать явный субъект `I` после вводного оборота.

Блокируют выпуск F1, F2 и F3. Все пять замечаний воспроизведены точечными вызовами Python. Сохранённый отчёт содержит 402 успешных теста. Полный набор повторно не запускал. Файлы не изменял.

Verdict: fix first (0 critical, 3 high, 2 medium, 0 low)