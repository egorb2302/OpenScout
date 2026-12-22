# S04 — Chunking and vectors: learning packet

- **Engineering status S04:** `verified` (implementation review on `69ba7fc` fix-first fixed in D-073; fix recheck-01 on `6a8ba70` fix-first fixed in D-074; fix recheck-02 on `e94b667` fix-first fixed in D-075; fix recheck-03 on `9c5267c` fix-first fixed in D-076; final commit marker is tracked in `docs/progress.md` and `.local/opencode/review-<sha12>.md`). Evidence: **264 tests** (218.35 s), **16/16** local acceptance checks, **10/10** isolated container acceptance checks in `scout_s04_acceptance_<suffix>` with API + worker + pgvector, in `reviews/S04/evidence/` (`summary.json`, `s04-vectors.json`, `container-acceptance.json`, `pytest.txt/xml`, `quality-gates.txt`).
- **Learning status:** `pending` → `walkthrough` → `practice` → `understood`. Stays `pending`; only Egor changes it after walkthrough and practice, and records the date in `docs/progress.md`.
- **Where to look:** design contract `reviews/S04/plan.md` (rev 4 + implementation note 5), decisions D-063…D-072 in `docs/decisions.md`, independent reviews in `reviews/S04/`. Learning review and history: `learning/S04/review.md`.
- **S04 after S05:** S05 adds search/RAG on top of active S04 generations (`0006_s05_search_rag`, `question_runs`, citations/loss markers, search/question/passages APIs); the S04 chunking/embedding/generation contract is unchanged; see `learning/S05/index.md`.
- **Key files:** `src/scout/chunking.py`, `embedding.py`, `vector.py`, `indexing.py`, `reindex.py`, `worker.py`, `models.py`, `api/index_routes.py`, `workspaces_service.py`, `alembic/versions/0005_s04_chunks_vectors.py`, `tests/test_s04_*.py`, `scripts/acceptance_local.py`, `scripts/acceptance_container.py`.
- **From the spec:** «Версионировать нарезку, подключить локальную модель эмбеддингов и pgvector. Реализовать переиндексацию по поколениям.» Acceptance: «Повтор не вызывает модель повторно. Смена размерности готовит отдельное поколение. Тест на RU и EN.» Practice: «Написать cosine similarity на трёх векторах, обработать нулевой и сравнить порядок с SQL.»

## 1. Краткая теория

### 1.1. Зачем резать документ на чанки

Поиск и будущий RAG не сравнивают документ целиком: длинный текст размывает сходство, а цитата должна указывать на небольшой точный кусок. Чанк — это версионированный фрагмент `source_version`, у которого есть:

- `position` — порядковый номер внутри версии (0..N-1);
- `heading` — ближайший заголовок Markdown-секции или `null`;
- `page` — физическая страница из `page_map` версии (или `null` для старых sync-текстов без page_map);
- `char_start`, `char_end` — полуоткрытый интервал `[start, end)` в нормализованном тексте версии (Python Unicode code points), чтобы цитата проверялась точным срезом;
- `normalized_text`, `token_count`, `content_hash = sha256(normalized_text)`, `parser_rev`.

Важно: S04 **не нормализует текст заново**. S01–S03 уже сохранили нормализованный текст (NFC, LF, без хвостовых пробелов) и `page_map`. Чанкер только режет этот текст; его собственный `normalization` в конфиге — это версия правил нарезки (`scout-normalize-v1`), а у модели есть отдельная нормализация входа (`scout-lower-v1`), которая не меняет offsets.

Правила `paragraph-heading-v1`:

1. Заголовки `^(#{1,6})[ \t]+(.+)$` (с `.strip()` у захваченного текста) начинают новую секцию; чанк не пересекает границы секций. Символы `#` в текст чанка входят, но `heading` хранится без них.
2. Пустая строка разделяет абзацы, **кроме** пустой строки, которая совпадает с границей страниц `page_map`: PDF-парсер S03 вставил `\n\n` между страницами, и это не новый абзац, а продолжение мысли.
3. Токены считаются regex `\w+|[^\w\s]` (слова и знаки пунктуации). Лимиты: `max_tokens` 250..800 (по умолчанию 450), `overlap_tokens` 0..60 (по умолчанию 60) и обязательно `< max_tokens`.
4. Окно (`start..end`) выбирает максимальную границу абзаца в пределах `start + max_tokens`. Если overlap завёл начало слишком далеко и следующий короткий абзац не помещается, overlap уменьшается (вплоть до 0), чтобы не разрезать короткий абзац. Иначе длинный абзац режется скользящим окном. `end` строго растёт, последний `end` доходит до конца секции, при `overlap_tokens=0` перекрытия нет.
5. Страничная граница внутри длинного абзаца: если `end` попадает ровно на первый токен следующей страницы, окно сдвигается на токен назад (или следующему чанку даётся хотя бы 1 токен контекста), чтобы короткое требование не разорвалось на границе страниц.
6. Предохранители: не больше `MAX_CHUNKS_PER_GENERATION = 2000` чанков, `chunks * dimension <= MAX_EMBEDDING_VALUES_PER_GENERATION = 2_000_000` и суммарный объём скопированных заголовков `<= MAX_CHUNK_HEADING_TOTAL_CHARS = 300_000` символов. Превышение — терминальная ошибка `index_limit_exceeded` до записи чанков/векторов.

### 1.2. Эмбеддинги и cosine similarity

Эмбеддинг — вектор фиксированной размерности `d` (в S04 `d` от 8 до 2048, по умолчанию 384). Косинусная близость двух ненулевых векторов:

```
cos(a, b) = (a · b) / (||a|| * ||b||) = Σ a_i b_i / (sqrt(Σ a_i^2) * sqrt(Σ b_i^2))
```

Она лежит в `[-1, 1]`, равна 1 для сонаправленных векторов и не зависит от длины вектора. Для нулевого вектора норма равна 0, деление невозможно: в S04 Python helper `cosine_similarity` возвращает `None`, SQL-выражение через `CASE WHEN vector_norm(v)=0 THEN NULL ELSE ... END` возвращает `NULL` и исключает нулевой вектор из ранжирования. В БД нулевые векторы не хранятся (trigger `vector_norm > 0`), поэтому `None/NULL` — это явная семантика «сходство не определено», а не `0.0`.

pgvector хранит вектор в типе `vector`. Оператор `<=>` — cosine distance, поэтому `1 - (embedding <=> query)` — косинусная близость. В S04 **точный** перебор (exact cosine), без ANN/HNSW/IVFFlat: корпус маленький, а точность важнее скорости. `embeddings.vector` объявлен без typmod (`vector`, не `vector(384)`), потому что в одной БД живут поколения разной размерности; размерность проверяет trigger по owning generation, и векторы разных поколений/размерностей никогда не сравниваются.

### 1.3. Локальная модель `local-hash-v1`

S04 не зовёт внешние модели и не тратит деньги. `LocalHashEmbeddingModel` — детерминированный offline-эмбеддинг на signed feature hashing:

- вход для модели: `normalize_text(text).lower()`;
- слова (`\w+`) дают признак `w:<token>` с весом 1.0;
- для каждого слова берутся character trigrams от `#token#` с весом 0.5 (ловит морфологию/опечатки);
- если слов нет, но есть непробельные символы (пунктуация/эмодзи), каждый символ даёт признак `c:<char>` с весом 1.0;
- SHA-256 от строки признака выбирает индекс `digest[0:8] mod d` и знак по `digest[8] & 1`; веса складываются;
- результат L2-нормализуется; если после сокращений норма неожиданно 0 для непустого текста, детерминированный fallback ставит 1.0 в индекс из SHA-256(`fallback:` + текст) и снова нормирует;
- пустой/пробельный вход даёт нулевой вектор, который storage отвергает.

Это **лексическая** модель: она хорошо ловит совпадение слов/триграмм и порядок «похожий текст vs несвязанный» на RU и EN, но не понимает синонимы и межъязыковой смысл. Это честно записано в README/REVIEW; протокол `EmbeddingModel` и фабрика `embedding_model_for` оставляют шов для будущей настоящей модели.

### 1.4. Поколения, активация и кэш

- Конфиг индекса = `{embedding_model, dimension, metric, tokenizer_id, chunker_revision, max_tokens, overlap_tokens, normalization}`; `index_config_id` — SHA-256 канонического JSON этого набора.
- На `(workspace_id, source_version_id, index_config_id)` создаётся не больше одного `index_generations`. Смена размерности/модели/лимитов даёт **новое поколение**; старая версия и старый активный индикатор не трогаются, пока новое не готово.
- Первое поколение для только что опубликованной версии активируется атомарно вместе с версией (`activation_revision=1`). Переиндексация по умолчанию создаёт `queued` поколение и после `ready` остаётся неактивной. Явный `POST .../activate` (или CLI `--activate` на готовом) переключает указатель и **всегда** увеличивает `activation_revision`. Флаг `activate_on_ready=true` включает автоактивацию, но только если в момент готовности активное поколение и `activation_revision` всё ещё совпадают со снимком, снятым при запросе/постановке в очередь. Поэтому ручное переключение/откат (A→B→A) не перетирается «поздним» старым билдом.
- Кэш `embedding_cache` хранит векторы по ключу `(workspace_id, embedding_model, dimension, normalization, text_hash)`, где `text_hash` — `content_hash` чанка. Текста в кэше нет. `embedding_cache_refs` говорят, какие активные job/generation используют запись, чтобы очистка не удалила вектор, нужный параллельному потребителю.
- Координация: на батч открывается одна транзакция, берутся отсортированные `pg_advisory_xact_lock` по недостающим ключам, кэш перечитывается, только реально недостающие тексты уходят в модель, затем `INSERT ... ON CONFLICT DO NOTHING`, lock строки job/generation `FOR UPDATE`, свежая проверка `claim_epoch/stage/lease`, refs, счётчики, commit. Второй воркер ждёт, перечитывает кэш и вызывает модель 0 раз. Блокировки живут до commit этой же транзакции — та же гарантия «до записи кэша и refs», что была в плане; при откате/падении они снимаются автоматически.
- `claim_epoch` — монотонный fencing-токен. Даже если явный requeue сбрасывает `attempt` в 0, старый воркер с прежним `claim_epoch` не сможет записать чанки, векторы, кэш или активный указатель.
- Счётчики `index_generations.model_input_count` и `ingestion_jobs.embedding_input_count` увеличиваются только на число текстов, реально отправленных в модель. Повторный reindex/replay/retry по persisted-кэшу даёт `+0`; worker пишет событие `embedding_model_call` с id/owner/count/model/dimension без текста, хэшей и векторов. Гарантия «не зовём модель повторно» относится к записям, дошедшим до commit кэша; падение до commit может пересчитать батч.

## 2. Поток данных

```text
POST /api/v1/spaces/{id}/sources (JSON | multipart)  [S03 routes]
  → ingestion_jobs (queued; index_config snapshot)
  → python -m scout.worker / loop:
      claim (attempt+1, claim_epoch+1, lease)
      parsing → checkpoint → chunking (build_chunks)
      → embedding:
          batch tx: pg_advisory_xact_lock(sorted cache keys)
                    recheck cache → model.embed(missing only)
                    insert embedding_cache (ON CONFLICT DO NOTHING)
                    lock job row FOR UPDATE + fresh lease/epoch check
                    insert embedding_cache_refs
                    UPDATE embedding_input_count += computed; COMMIT
      → publish tx: workspace → source → job (fresh fence)
          content upsert → source_version → chunk_slice + chunks
          → index_generation staging 'embedding' (slice id assigned)
          → embeddings rows → guarded UPDATE generation 'ready' (trigger checks completeness)
          → version_index_state(active=this generation, activation_revision=1)
          → source.current_version_id, job ready; cleanup refs/cache
  → GET /api/v1/jobs/{job_id}

POST /api/v1/spaces/{id}/sources/{sid}/reindex (Idempotency-Key, optional config)
  → create_reindex_request:
      workspace lock → index_requests dedup lookup (same hash replay before mutable checks)
      resolve config/defaults; reject archived/deleted/no-version/demo
      find generation (workspace, current_version, index_config_id)
      queued new / reuse building / reuse ready / requeue failed (claim_epoch stays monotonic)
      return 202 IndexGenerationOut
  → python -m scout.worker / loop (also processes one generation per cycle):
      claim generation → chunking → embedding (same fenced cache protocol)
      → publish tx: slice/chunks → embeddings → generation ready
         if activate_on_ready and active_generation_id + activation_revision match snapshot:
            set state.active_generation_id = this, revision += 1
  → GET .../index-generations (list) / GET /index-generations/{id}
  → POST .../index-generations/{id}/activate (ready only; always increments revision)

DELETE source
  → delete embedding_cache_refs for all jobs (including retained cancelled) + generations
  → delete source_versions (FK cascade removes chunk_slices/chunks/generations/embeddings/state/requests)
  → delete unreferenced workspace embedding_cache (no chunks, no refs)

python -m scout.reindex --all|--workspace|--source [--dimension N] [--activate] [--dry-run]
  → same indexing services for current versions; explicit demo indexing only through CLI; no auto-backfill in migration
```

## 3. Карта файлов и символов

| Файл | Что смотреть |
|---|---|
| `src/scout/chunking.py` | `CHUNKER_REVISION`, `TOKENIZER_ID`, `CHUNK_NORMALIZATION_ID`, `chunk_text`, `validate_chunk_config`, `validate_chunk_slice`, `ChunkDraft`; границы секций/абзацев, page-boundary context, строгий прогресс окна и caps |
| `src/scout/embedding.py` | `EmbeddingModel` Protocol, `LocalHashEmbeddingModel.embed_one`, `embedding_model_for`, `model_normalize`, `MODEL_NORMALIZATION_ID`, `MIN/MAX_EMBEDDING_DIMENSION` |
| `src/scout/vector.py` | `Vector` (SQLAlchemy UserDefinedType → `vector`), `vector_literal`, `parse_vector`, `cosine_similarity` (returns `None` for zero) |
| `src/scout/indexing.py` | `IndexConfig`, `resolve_index_config`, `config_snapshot_for_job`, `build_chunks`, `validate_embedding_vector`, `compute_reindex_request_hash`, `_cache_key`, `precompute_embeddings_with_session`, `embed_chunks_fenced`, `store_sync_cache`, `ensure_chunk_slice`, `publish_generation_rows`, `create_reindex_request`, `list_generations`, `get_generation`, `activate_generation` |
| `src/scout/worker.py` | S03 active stages parsing/chunking/embedding, `run_worker_once`, `process_claimed_generation`, `claim_next_generation`, `reap_exhausted_generations`, `_publish_generation`, `_fail_claimed_generation`, cache cleanup helpers; structured events `worker_job`, `index_generation`, `embedding_model_call` |
| `src/scout/models.py` | S04 ORM tables/constraints: `ChunkSlice`, `Chunk`, `IndexGeneration`, `Embedding`, `VersionIndexState`, `EmbeddingCache`, `EmbeddingCacheRef`, `IndexRequest`; `IngestionJob` additions |
| `alembic/versions/0005_s04_chunks_vectors.py` | `CREATE EXTENSION IF NOT EXISTS vector`, tables/indexes/checks, triggers (immutability/ready completeness/dimension/pointer revision/delete guards), downgrade refusal and extension preservation |
| `src/scout/api/index_routes.py` + `schemas.py` | `POST /reindex`, `GET .../index-generations`, `GET /index-generations/{id}`, `POST .../activate`; `ReindexRequest`, `IndexGenerationOut`, `IndexGenerationListOut` |
| `src/scout/workspaces_service.py` | sync import/append precompute+publish, `_purge_source` cache refs deletion + cache sweep + version cascade |
| `src/scout/reindex.py` | `run_reindex` and CLI `main` (`--all/--workspace/--source/--dimension/--activate/--dry-run`) |
| `src/scout/config.py`, `limits.py` | S04 settings validation (`SCOUT_EMBEDDING_*`, `SCOUT_CHUNK_*`, `SCOUT_EMBEDDING_CACHE_BATCH_SIZE`, cache batch size) and constants (`MAX_CHUNKS_PER_GENERATION`, `MAX_EMBEDDING_VALUES_PER_GENERATION`) |
| `tests/test_s04_*.py` | `chunking`, `embedding`, `api`, `worker`, `migration`, `cli`, `s04_support.py`; воспроизводимые проверки примеров ниже |
| `scripts/acceptance_local.py`, `scripts/acceptance_container.py` | `_run_s04_acceptance`, container S04 check, evidence `reviews/S04/evidence/s04-vectors.json` / `container-acceptance.json` |

## 4. Воспроизводимый пример: чанк → вектор → сходство

Запусти из корня проекта (Windows PowerShell; файл сохрани как `example_s04.py`, чтобы не спорить с кодировкой консоли):

```python
from scout.chunking import chunk_text
from scout.embedding import LocalHashEmbeddingModel
from scout.vector import cosine_similarity

text = "# Требования\n\nPython и SQL.\n\n# Опыт\n\nОценка RAG и поиска."
chunks = chunk_text(text, None, parser_rev="txt-v1", max_tokens=250, overlap_tokens=60)
for chunk in chunks:
    print(
        chunk.position,
        chunk.heading,
        chunk.char_start,
        chunk.char_end,
        repr(chunk.normalized_text),
        chunk.content_hash[:8],
    )
model = LocalHashEmbeddingModel(8)
vectors = model.embed([chunk.normalized_text for chunk in chunks])
print([round(value, 4) for value in vectors[0]])
print(round(cosine_similarity(vectors[0], vectors[1]), 4))
print(cosine_similarity([1.0, 0.0, 0.0], [0.0, 0.0, 0.0]))
```

Фактический результат на commit-базе:

```text
0 Требования 0 27 '# Требования\n\nPython и SQL.' e3c07664
1 Опыт 29 57 '# Опыт\n\nОценка RAG и поиска.' 30436427
[0.2357, 0.2357, -0.2357, -0.7071, 0.0, -0.2357, 0.2357, -0.4714]
0.4333
None
```

Что проверить руками:

1. `text[chunk.char_start:chunk.char_end] == chunk.normalized_text` для каждого чанка (точные offsets и будущая цитата).
2. `chunk.content_hash == hashlib.sha256(chunk.normalized_text.encode()).hexdigest()`.
3. У чанка 1 `char_start == 29`, потому что между секциями есть `\n\n` (символы 27–28 не входят ни в один чанк); заголовок `# Опыт` входит в текст чанка, но `heading == "Опыт"`.
4. Вектор первого чанка L2-нормирован: сумма квадратов компонент ≈ 1.0.
5. `cosine_similarity` с нулевым вектором — `None`, а не `0.0` и не `NaN`.

Чтобы увидеть это же через API и worker, используй `scripts/acceptance_local.py --evidence-dir reviews/S04/evidence` и смотри `s04-vectors.json`: там записаны чанки, размеры, `model_input_count`, дубликат с кэшем, поколение 16, активация/откат, SQL-порядок и логи без содержимого.

## 5. Практика: cosine similarity на трёх векторах, нулевой вектор и сравнение с SQL

**Задача (реши сам, до подсказок и до запуска готовых функций).** Даны три вектора размерности 3:

```
a = [1, 0, 0]
b = [0.9, 0.1, 0]
c = [0, 1, 0]
z = [0, 0, 0]
```

1. Напиши свою функцию `cosine(a, b)`: вернуть `None`, если норма любого вектора равна нулю; считать только по формуле, без готовых библиотек; проверить `cosine(a, a) == 1`, `cosine(a, c) == 0`, `0.99 < cosine(a, b) < 1`.
2. Отсорбировать `a, b, c` по убыванию сходства с `a`; объяснить, почему `b` не равен `1`, хотя близок.
3. В PostgreSQL (контейнер из quick start или локальный psql с pgvector) написано:

```sql
SELECT label, score
FROM (
    SELECT 'a' AS label, 1 - (CAST('[1,0,0]' AS vector) <=> CAST('[1,0,0]' AS vector)) AS score
    UNION ALL
    SELECT 'b', 1 - (CAST('[0.9,0.1,0]' AS vector) <=> CAST('[1,0,0]' AS vector))
    UNION ALL
    SELECT 'c', 1 - (CAST('[0,1,0]' AS vector) <=> CAST('[1,0,0]' AS vector))
) scores
ORDER BY score DESC;
```

Напиши, что вернёт запрос и совпадает ли порядок с Python. Затем допиши вариант с `z = [0,0,0]`: почему `1 - (z <=> [1,0,0])` нельзя использовать как обычное число? Проверь:

```sql
SELECT vector_norm(CAST('[0,0,0]' AS vector)) AS zero_norm,
       CASE WHEN vector_norm(CAST('[0,0,0]' AS vector)) = 0
            THEN NULL
            ELSE 1 - (CAST('[0,0,0]' AS vector) <=> CAST('[1,0,0]' AS vector)) END AS safe_score;
```

4. Объясни, почему exercise использует `vector(3)`/3D отдельно от поколений S04 с dimension 8..2048 и почему `embeddings.vector` в БД без typmod.

**Критерии зачёта (проверь себя):**

- [ ] своя `cosine` возвращает `None` при нулевой норме любого аргумента; не использует `math.acos`/библиотеки;
- [ ] порядок для `a,b,c`: `a` (1.0) > `b` (≈0.9939) > `c` (0.0);
- [ ] SQL-порядок тот же; для `z` `vector_norm=0`, безопасное выражение даёт `NULL`, а не `0.0`/деление на ноль;
- [ ] можешь объяснить, что `embeddings.vector` без typmod + trigger по поколению позволяет хранить 384 и 16 в одной БД, не сравнивая их;
- [ ] можешь назвать, где это проверяется: `tests/test_s04_embedding.py::test_cosine_similarity_three_vectors_zero_and_order`, `tests/test_s04_api.py` (SQL/trigger), `reviews/S04/evidence/s04-vectors.json`, `container-acceptance.json`.

**Ответ-ориентир (открывай после попытки):** `a` даёт 1.0; `b` даёт `(0.9)/sqrt(0.82) ≈ 0.9939`; `c` даёт 0; `z` имеет норму 0 → `None`/`NULL`, из ранжирования исключается. Полный разбор и SQL-результат есть в `reviews/S04/evidence/s04-vectors.json` (`sql_order`, `python_order`, `zero_score`, `python_cosine_zero`).

## 6. Пять вопросов для интервью

1. Почему нельзя просто разрезать нормализованный текст по фиксированному числу символов? Что сломается для цитат, RU/EN и PDF-страниц?
2. Зачем нужны `char_start`/`char_end` в чанке, если в БД уже лежит `normalized_text`? Как проверить цитату за O(length) и почему offsets — code points, а не байты?
3. Чем cosine similarity отличается от dot product и Евклидова расстояния? Почему для нормализованных векторов проще, и почему нулевой вектор нельзя просто вернуть как `0.0`?
4. Что такое поколение индекса и почему S04 хранит `embedding_model`, `dimension`, `max_tokens`, `overlap_tokens` на поколении? Почему смена `dimension` не должна смешивать векторы в одном поиске?
5. Зачем в кэше `embedding_cache_refs` и `claim_epoch`? Как гарантируется, что повтор/retry не вызовет модель повторно, но параллельное удаление источника не удалит чужой кэш?

## 7. «Что изменится, если…»

**Если переключить `local-hash-v1` на настоящую модель провайдера с другой размерностью и другим токенизатором/нормализацией, что произойдёт с существующими индексами и API?**

Ориентир для ответа: существующие поколения останутся валидными и активными (их конфиг/размерность хранятся в строке поколения и в embedding; поиск обязан фильтровать по поколению). Новый конфиг даст новый `index_config_id`, новый generation, новые ключи кэша (в ключе уже есть `embedding_model`, `dimension`, `normalization`), и потребуется новая миграция/адаптер модели и фабрики `embedding_model_for`; смена размерности не переиспользует старые векторы. Нужно продумать секреты/таймауты/деградацию внешнего вызова, а `EmbeddingModel` protocol уже задаёт шов. Автоактивация нового поколения по-прежнему должна проверять `activate_on_ready` snapshot/revision, чтобы не перетереть ручной откат. Что ещё изменится в acceptance (нельзя обещать offline-повтор без сети/ключей)? — сформулируй сам на walkthrough.

## 8. Компромиссы и границы

- **Лексический hash vs семантическая модель.** `local-hash-v1` бесплатный, детерминированный, работает без сети и ключей, одинаков на Windows/Linux; но не знает синонимов и перевода. Для S04/S05 на синтетическом корпусе этого достаточно, чтобы проверить весь конвейер; замена на провайдера — отдельный шов, а не переписывание схемы.
- **Точный cosine vs ANN.** Для сотен/тысяч чанков точный перебор в pgvector предсказуем и не требует обучения индекса. HNSW/IVFFlat добавляют recall/latency-настройки и появятся (если понадобятся) в S06; S04 сознательно не вводит ANN.
- **Транзакционные advisory locks vs session-level.** Реализация держит `pg_advisory_xact_lock` внутри одной транзакции на батч до commit кэша/refs — та же взаимоблокировка «один вычисляет, второй ждёт и перечитывает», но lock не утечёт при падении/возврате соединения в пул; цена — транзакция остаётся открытой на время локальной модели (она быстрая и детерминированная). Это записано в revision 5 note к плану и D-067.
- **Хранить чанки/векторы по конфигу vs переписывать на месте.** Старые поколения и версии не ломаются, возможен откат; цена — место и необходимость явной очистки/активации. Отсюда ограничения: `embedding_cache_refs`, каскадное удаление, `activation_revision`.
- **Явная активация нового поколения.** Переиндексация не переключает рабочую выдачу сама (кроме первого поколения новой версии и совпавшего `activate_on_ready` snapshot). Зато фоновый старый билд не перетирает ручной откат.
- **Нет авто-бэкфилла в миграции.** Старые версии и demo не индексируются автоматически: миграция обязана сохранить golden digest и не запускать тяжёлую работу в DDL. Демо индексируется явно CLI `python -m scout.reindex`.
- **Границы S04.** Нет ANN, поискового/RAG API и passages read API (S05/S06), извлечения требований/статистики (S07), оценки (S08), UI (S09), удаления workspace/бэкапов (S10); нет OCR; owner-изоляция — доверенная локальная MVP-модель.

## 9. Что проверено и что осталось

Проверено (evidence):

- `reviews/S04/evidence/pytest.txt` и `pytest.xml` — **264 теста**, 0 ошибок/пропусков;
- `reviews/S04/evidence/quality-gates.txt` — `ruff check .`, `ruff format --check .` (153 файла), `mypy` (37 файлов) exit 0;
- `reviews/S04/evidence/summary.json` и `s04-vectors.json` — **16/16** локальных проверок: RU/EN/duplicate uploads, offsets/чанки/384-dim векторы, duplicate модель 0 входов и cache hit, replay reindex без новых входов модели, dimension 16 → ready → activate → rollback, 3D SQL/Python cosine и zero, удаление чистит S04/кэш, логи без contents/filename;
- `reviews/S04/evidence/container-acceptance.json` — **10/10** проверок в изолированном проекте `scout_s04_acceptance_<suffix>` (API+worker+pgvector, порты 8098/55533, свои тома, `down -v` только своего проекта).

Не проверено в S04 (ожидаемо): ANN/recall/latency на больших корпусах, реальные провайдеры эмбеддингов и сетевые ошибки, межъязыковой семантический поиск, RAG-ответы и цитаты в UI. Плюс learning status остаётся `pending` до walkthrough и practice Егора.

## 10. С чего начать разбор с Codex

Открой `learning/S04/index.md` и попроси Codex провести walkthrough по цепочке:

> Прочитай `learning/S04/index.md`, `reviews/S04/plan.md` (rev 4 + implementation note 5), `docs/decisions.md` D-063…D-072 и `REVIEW.md`. Начни с воспроизводимого примера из §4: объясни каждый шаг `chunk_text` → `LocalHashEmbeddingModel.embed_one` → `cosine_similarity`, затем покажи по коду (`src/scout/chunking.py`, `embedding.py`, `vector.py`, `indexing.py`, `worker.py`), как тот же путь проходит через upload → job → cache → generation → active pointer и как устроены trigger-инварианты `0005`. Не подсказывай ответы к практике §5 и вопросу §7 заранее: сначала задай мне вопросы, выслушай ответ, потом разбери ошибки. В конце проверь мою самостоятельную реализацию `cosine` на трёх векторах и SQL-порядок/нулевой вектор.

## 11. Чек-лист Егора (статус learning)

| Шаг | Статус | Дата/комментарий |
|---|---|---|
| walkthrough с Codex | pending | — |
| practice (§5, своя `cosine` + SQL + объяснение) | pending | — |
| understood | pending | только после walkthrough и practice |

После walkthrough/practice обнови статус в `docs/progress.md` и `learning/S04/review.md` (дата, что разобрано, где ошибался). Только Egor выставляет `understood`.
