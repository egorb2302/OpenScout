[high] src/scout/contacts.py:6 — C10: экспорт Markdown сохраняет контактные ссылки `https://m.me/alice.smith` и `skype:alice.smith?chat` — расширить распознавание контактных URI и добавить тесты экспорта.
[high] src/scout/career.py:778 — `Built dashboards for https://example.org/RAG` ошибочно подтверждает опыт RAG — исключать совпадения внутри всех URL до классификации профиля, добавить регрессионный тест.
[high] src/scout/career.py:1040 — `My colleague built a RAG pipeline` подтверждает опыт владельца резюме, хотя работу выполнил другой человек — проверять субъект действия и оставлять чужой опыт неподтверждённым.
[medium] src/scout/career_extract.py:851 — `Python, contact rag@example.org` создаёт обязательное требование RAG из адреса электронной почты — исключать контактные интервалы до разбора требований и подсчёта упоминаний.
[medium] src/scout/career_extract.py:1010 — заголовок `Not required:` наследует предыдущий `Required:`, поэтому необязательные навыки увеличивают обязательную долю — сбрасывать активный приоритет при отрицательном заголовке, добавить тест последовательных секций.

Verdict: fix first (0 critical, 3 high, 2 medium, 0 low)