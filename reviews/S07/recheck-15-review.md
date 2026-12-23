[high] src/scout/contacts.py:124 — F1 C10. Экспорт сохраняет приватные ссылки Zoom с параметром `pwd` и приглашения Google Meet — удалять контактные URL до Markdown-экранирования, добавить регрессионные тесты на оба сервиса.
[high] src/scout/career.py:1056 — F2. Фразы `I have yet to build a RAG pipeline` и `I was considering building a RAG pipeline` получают `resume_experience`, ошибочно подтверждая опыт — исключить незавершённые намерения до проверки глаголов практики.
[high] src/scout/career.py:1039 — F3. Фразы `A developer built a RAG pipeline` и `I saw a RAG pipeline built by Alice` подтверждают чужой опыт как собственный — проверять субъект действия и исполнителя пассивной конструкции, при неопределённости возвращать `unclassified`.
[medium] src/scout/career_extract.py:705 — F4. В `Either Java or Kotlin, and either Python or Go` вторая пара теряет группу альтернатив и получает `review_required` — закрывать первую неявную группу перед независимой конструкцией `and either`, проверить две группы в SQL-матрице.
[medium] src/scout/career_extract.py:704 — F5. В `Python; Java or Kotlin` обязательный Python попадает в группу альтернатив и теряет прямой голос — разделять независимые выражения по точке с запятой до разбора OR.

Блокируют выпуск F1, F2 и F3. Все пять случаев воспроизведены точечными вызовами Python. Проверены миграции по C5 и сохранённый результат 400 тестов. Полный набор повторно не запускал. Файлы не изменял.

Verdict: fix first (0 critical, 3 high, 2 medium, 0 low)