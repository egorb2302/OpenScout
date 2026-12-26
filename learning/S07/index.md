# S07 — Карьерная матрица (учебный пакет)

Статус обучения: `pending` (отметку «понял» ставит только Егор после разбора и практики).

## Что нового в модуле

- Датированные снимки карьерных отчётов: `POST /api/v1/spaces/{id}/career-reports` с обязательным `Idempotency-Key`, фиксирует фильтры и версии источников.
- Структурированное извлечение вакансий через LangChain LCEL + Pydantic (`langchain-core==1.9.6`), офлайн и без внешних вызовов: `role`, `employer`, `work_mode`, `language`, `posted_at`, `salary_range` с валютой, требования.
- Версионируемый словарь навыков `scout-skills-v1`: `C#`, `C++`, `.NET`, `Node.js`, `SQL Server` защищены от ложных совпадений (`Java` ≠ `JavaScript`, `LangChain` ≠ `LangGraph`).
- Приоритеты `required/preferred/ambiguous`, уровень `basic/working/strong/unspecified`, альтернативы `Java or Kotlin` с общим `group_id`, конфликты при повторе навыка и ручные поправки.
- Фильтры по направлению, языку, формату работы и периоду; объём выборки до и после удаления точных дублей; знаменатель `N` — уникальные вакансии с проверенным извлечением.
- SQL-подсчёты по полному набору выборки: одна вакансия — максимум один голос за навык; доля = число обязательных / `N`, при `N=0` проценты не считаются.
- Независимый поиск по профилю (только `resume`, `project`, `course`, без `note`) с квотой 5 фрагментов на навык и консервативной классификацией: курс — только `learning_only`, не коммерческая практика.
- Ручная поправка `PATCH /api/v1/requirements/{id}` с `expected_version` и `expected_global_version`, снимок отчёта не меняется чужими PATCH, новая версия материала с тем же содержимым подхватывает поправку.
- Markdown-экспорт: дата, фильтры, зафиксированные версии, объём выборки, матрица, рекомендации по критериям, альтернативы, конфликты, доказательства профиля, незакрытые проверки; контакты, приватные ссылки и телефоны вырезаются, HTML/Markdown экранируются.
- Удаление источника: двухфазная очистка, дубликаты сохраняют группу, при удалении представителя он повышается из выжившего дубликата с пересчётом страниц/метаданных и переносом поправок.

## Теория коротко

**Зачем отдельный слой извлечения.** Эмбеддинги и FTS ищут фрагменты, но матрица требований должна считать голоса по вакансиям, а не по чанкам. Детерминированный парсер читает текст вакансии один раз на уникальный `content_hash`, проверяет каждую цитату по точным смещениям в неизменяемой версии и складывает результат в Pydantic-схему. LangChain здесь — это LCEL-цепочка `RunnableLambda -> PydanticOutputParser`, а не вызов внешней LLM.

**Знаменатель `N`.** Сначала активные текущие версии вакансий фильтруются по атрибутам (текст важнее metadata/title, у атрибутов хранится происхождение `text/title/metadata/missing`), затем группируются по `content_hash`. Точная копия A не создаёт вторую вакансию. `N` = число уникальных групп с валидным извлечением. Одна вакансия даёт не больше одного голоса за навык, даже если Python упомянут трижды; при разных приоритетах берётся самый строгий (`required > preferred > ambiguous`), конфликт показывается отдельно.

**Альтернативы.** `Java or Kotlin` — это одна группа с двумя ветками, а не два обязательных навыка. `Python and (Java or Kotlin)` оставляет Python прямым требованием, а Java/Kotlin — альтернативой. Прямой приоритет считается только по упоминаниям вне OR-групп. Некорректные или вложенные OR-выражения получают `review_required` на уровне упоминания и не отменяют валидные упоминания того же навыка.

**Профиль и курс.** По каждому навыку матрицы выполняется отдельный лексический поиск S06 по `resume/project/course`, квота 5 фрагментов, пул 20. Внутри предложения сначала проверяются блокирующие признаки: учебный курс/обучение, отрицание, намерение/будущее/условие, неудавшаяся попытка. Подтверждает только явный глагол действия или причастие в той же смысловой части, связанное с навыком, и без слов вроде `plan/list/ideas/course`. Поэтому «Completed a RAG course» — `learning_only`, «I will build a RAG pipeline» — `intention`, «Built Python services; RAG skills» подтверждает Python, но не RAG. Статус `confirmed` ставится только при живом `resume_experience`/`project_practice`.

**Снимок и поправка.** У требования в отчёте есть снимок `reviewer_value`, `effective_priority`, `expected_version`, `applied_override_version`. PATCH проверяет версию снимка и отдельно текущую глобальную версию поправки под advisory-lock; новая версия = `max(global, expected_version)+1`. Глобальная таблица `requirement_overrides` хранит последнюю поправку для `(workspace, source, content_hash, skill, dictionary_rev)`, поэтому новый отчёт с тем же содержимым её подхватит, а старые отчёты и экспорт останутся неизменными. Если снимок отстал от глобальной версии, GET показывает `override_outdated` и `latest_override_version`, после чего клиент может явно согласовать версии.

**Удаление и дубликаты.** Если у группы A есть точная копия A-copy, удаление копии лишь помечает её версию потерянной, доказательства группы остаются. Если удалён представитель, выбирается выживший дубликат с минимальным `(source_created_at, source_id)` (единый порядок с созданием отчёта), атрибуты и страницы пересчитываются по его версии/`page_map`, глобальные поправки переносятся на каждого выжившего представителя во всех отчётах; конфликт одинаковых версий с разными значениями повышает версию. Если не выжил никто — цитаты, смещения, страницы, заголовки и hash очищаются, остаётся маркер утраты.

## Поток данных

1. `POST /spaces/{id}/career-reports` → `src/scout/career.py::create_career_report`: проверка ключа идемпотентности, `FOR SHARE` на workspace, advisory-lock по ключу, повтор/409.
2. `_build_report`: выборка активных текущих версий вакансий; лимиты сканирования (2000 версий / 5 млн символов); группировка по `content_hash`; `parse_vacancy_text` + `build_extraction` (LangChain/Pydantic) для каждой версии; фильтры по версии; выбор представителя; лимиты результата (500 версий / 300 документов / 2 млн символов / 10k упоминаний).
3. `_aggregate_requirements`: прямой приоритет только по не-OR упоминаниям, уровни, конфликты, `review_required`; снимок глобальной поправки; пакетная вставка документов/версий/требований/доказательств.
4. `_build_profile_evidence`: независимый `search_corpus(strategy="lexical", kinds=("resume","project","course"))` на навык; `_sentence_bounds` защищает email/URL/навыки; `classify_profile_evidence` ставит класс; квота 5.
5. `_career_report_out`: SQL `COUNT(*) FILTER` по снимкам требований, доли только при `N>0`, статус профиля по живым положительным доказательствам, альтернативы/конфликты/незакрытые проверки, рекомендации.
6. `PATCH /requirements/{id}` → `patch_requirement`: workspace `FOR SHARE`, advisory-lock поправки, проверка снимка и глобальной версии, обновление только целевого снимка и глобального шаблона.
7. `_purge_source` → `scrub_career_reports_for_source`: фаза A по всем отчётам (выжившие/потерянные документы, продвижение представителя, пересчёт страниц), фаза B перенос/слияние поправок на всех выживших представителей, фаза C удаление старых поправок и очистка потерянных выгрузок/профильных доказательств.
8. `GET /reports/{id}/export` → `get_career_export`: экранирование всех недоверенных полей, редакция контактов, фиксированные версии, матрица, рекомендации, альтернативы/конфликты/профиль/незакрытые проверки, индекс цитат.

## Файлы и символы

- `src/scout/skills.py`: `SKILL_DICTIONARY_REV`, `CAREER_EXTRACTOR_REV`, `CAREER_SCHEMA_REV`, `SKILLS`, `match_skills`, `skill_query_text`.
- `src/scout/career_extract.py`: `VacancyExtraction`, `SalaryRange`, `RequirementMention`, `EvidenceSpan`, `EXTRACTION_CHAIN`, `EXTRACTION_CHAIN.invoke`, `parse_vacancy_text`, `build_extraction`, `extract_vacancy`, `verify_extraction_evidence`.
- `src/scout/career.py`: `create_career_report`, `_build_report`, `_aggregate_requirements`, `_build_profile_evidence`, `classify_profile_evidence`, `_sentence_bounds`, `_clause_bounds`, `_association_practice`, `_matrix_rows`, `get_career_report`, `get_skill_detail`, `list_career_reports`, `patch_requirement`, `scrub_career_reports_for_source`, `_promote_representative`, `_merge_override_to_target`, `escape_export_text`, `redact_contacts`, `get_career_export`.
- `src/scout/models.py`: `CareerReport`, `CareerReportDocument`, `CareerReportVersion`, `CareerReportRequirement`, `RequirementEvidence`, `RequirementOverride`, `CareerReportProfileEvidence`.
- `alembic/versions/0008_s07_career_matrix.py`: таблицы, CHECK/FK, guard-триггеры (`career_reports_guard`, `career_report_documents_guard`, `career_report_versions_guard`, `career_report_requirements_guard`, `requirement_evidence_guard`, `career_report_profile_evidence_guard`, no-delete), `downgrade`.
- `alembic/versions/0012_s07_override_shape.py`: ужесточает CHECK снимка поправки (не-null `applied_override_version`/`effective_priority` при заданном `reviewer_value`) и чинит старые неполные снимки при обновлении, включая потерянные строки.
- `src/scout/contacts.py`: `contact_spans`, `trim_quote_contacts`, `redact_contacts` — URL/email/телефоны/приватные ссылки и защита tech-цепочек вроде `Node.js/Python`.
- `src/scout/api/career_routes.py` + `src/scout/api/schemas.py`: `CareerReportRequest/Out`, `SkillDetailOut`, `RequirementOut`, `RequirementPatchRequest`, маршруты и лимиты.
- `src/scout/workspaces_service.py`: вызов `scrub_career_reports_for_source` при удалении источника.
- `tests/test_s07_*.py`, `tests/s07_support.py`: извлечение, контрольная история A/A-copy/B/C, фильтры/матрица/лимиты/профиль/экспорт/поправки/удаление/миграция.

## Воспроизводимая трасса

```powershell
# 1. Поднять dev-базу (если ещё не запущена)
docker compose -p scout_s07_dev -f compose.yaml -f compose.dev.yaml up -d db

# 2. Прогнать тесты S07
$env:SCOUT_DATABASE_URL = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"
$env:SCOUT_TEST_DATABASE_URL = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test"
uv run pytest tests/test_s07_extraction.py tests/test_s07_reports.py tests/test_s07_api.py tests/test_s07_scrub.py tests/test_s07_matrix.py tests/test_s07_limits.py tests/test_s07_profile.py tests/test_s07_migration.py -q

# 3. Посмотреть извлечение контрольной вакансии A
$env:PYTHONIOENCODING = "utf-8"
uv run python -c "from scout.corpus.generator import load_corpus; from scout.career_extract import extract_vacancy; d=next(x for x in load_corpus() if x.slug=='vacancy-control-a'); o=extract_vacancy(d.content,title=d.title,metadata=d.metadata); print(o.extraction.role, o.extraction.employer, o.extraction.work_mode, [(r.skill_id,r.priority,r.review_required) for r in o.extraction.requirements])"
```

Ожидаемо для A: `Applied AI Engineer`, `Northwind Analytics`, `hybrid`, требования `python/required/False` и `rag/preferred/False`; точная копия A не увеличивает `N`; B добавляет `rag/required`; C добавляет `typescript/required`. В контрольном отчёте `N=3`, Python `2/3`, обязательный RAG `1/3`, желательный RAG `1/3`, после исключения B `N=2` и обязательный RAG `0/2`.

## Практика с Егором

### 1. Одна вакансия упоминает Python дважды

В вакансии:

```text
Requirements (required):
- Python engineering experience.
- Python service development.
Nice to have (preferred):
- Python scripting.
```

Посчитай вручную: сколько голосов за Python даёт эта вакансия? Какой приоритет попадёт в матрицу? Что покажет `conflicts` и сколько будет доказательств? Объясни, почему знаменатель `N` считает вакансии, а не упоминания, и почему `required_count` не равен 2. Проверь себя тестом `test_s07_matrix.py::test_duplicate_python_mentions_alternatives_conflicts_and_review`: `required_count=1`, `preferred_count=0`, `conflict_count=1`, три ссылки на доказательства, `effective_priority=required`.

### 2. Курс и намерение не подтверждают RAG

Есть профиль:

```text
Completed a RAG course.
RAG project ideas.
Interested in RAG.
I will build a RAG pipeline.
Built Python services; RAG skills.
```

Для каждого предложения предскажи класс (`learning_only`, `unclassified`, `intention`, ... ) и итоговый `profile_status` для RAG. Почему `Built Python services; RAG skills` подтверждает Python, но не RAG? Что изменится, если в резюме написать «Built RAG evaluation pipelines»? Проверь тестом `test_s07_limits.py`/`test_s07_profile.py` и объясни, почему `course` всегда `learning_only`, даже если в нём есть глагол «собрал».

### 3. Поправка и старый отчёт

Создай два отчёта на одних версиях, исправь RAG в одном отчёте с `expected_version=1`, `expected_global_version=null`, затем сделай новый отчёт. Почему старый отчёт не изменился? Какой `PATCH` вернёт 409 и как его согласовать после GET? Как удалить дубликат A-copy и сохранить доказательства A, а потом удалить представителя и увидеть пересчёт страницы/зарплаты и перенос поправки? Проверь `test_s07_scrub.py`.

## Пять вопросов на собеседовании

1. Почему знаменатель матрицы — число уникальных вакансий после dedup и фильтра, а не число чанков или упоминаний? Как точная копия A влияет на `N`?
2. Чем OR-альтернатива `Java or Kotlin` отличается от двух обязательных навыков в SQL-подсчёте? Почему `Python and (Java or Kotlin)` не делает Python альтернативой?
3. Почему одного слова `project` или `experience` недостаточно для подтверждения практики в профиле? Как устроен приоритет блокировок (курс → отрицание → намерение → неудача → действие)?
4. Зачем хранить снимок `applied_override_version`/`effective_priority` в требовании отчёта, если есть глобальная таблица поправок? Что произойдёт при PATCH в другом отчёте и как работает согласование?
5. Как безопасно удалить источник, если это точная копия, представитель с дубликатом или последний экземпляр? Какие поля очищаются и почему поправки переносятся до очистки?

## Что изменится, если…

- **Добавить новый навык или синоним:** вырастет `SKILL_DICTIONARY_REV`; старые отчёты сохраняют свои `skill_id`/`dictionary_rev`, новые override-ключи не переиспользуются со старой версией словаря; нужна новая миграция/бэкфилл при желании пересчитать старые отчёты.
- **Изменить формулу приоритета/конфликта:** нужно поднять `extractor_rev` и пересчитать отчёты; старые снимки остаются воспроизводимыми, а новые отчёты сравнимы только при одинаковой версии извлечения.
- **Подключить живую LLM для извлечения:** понадобится provider seam, бюджеты/таймауты/стоимость, запрет сетевых вызовов в тестах и отдельная проверка точных цитат; офлайн-цепочка должна остаться fallback.
- **Разрешить несколько OR-групп в одном навыке или вложенные альтернативы:** потребуется более богатая структура групп/веток; сейчас такие упоминания уходят в `review_required`, чтобы не угадывать.
- **Включить реальные контакты в экспорт:** придётся пересмотреть `redact_contacts`/`escape_export_text`; сейчас по умолчанию контакты вырезаются, а весь недоверенный текст экранируется.

## Компромиссы и ограничения

- Извлечение детерминированное, словарное, не NER и не LLM; нераспознанные документы и строки показываются отдельно, а не превращаются в ложные требования.
- Профиль классифицируется консервативно по правилам; возможны ложные отказы (`unclassified`), зато курс, намерение и отрицание не подтверждают опыт. Это не семантическое следствие и не единый порог сходства.
- Лимиты сканирования/результата жёсткие и fail-closed; огромный корпус требует сузить фильтр или увеличить лимиты осознанно.
- Отчёты доступны только в личном пространстве; фиксированное demo-пространство остаётся read-only, как в S05/S06.
- Нет UI (S09), harness оценки (S08), удаления рабочего пространства/бэкапов (S10); статус обучения остаётся `pending` до практики с Егором.
