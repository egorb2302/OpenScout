import json
from typing import Any

MAX_REQUEST_BODY_BYTES = 2_000_000
MAX_UPLOAD_FILE_BYTES = 10 * 1024 * 1024
MAX_UPLOAD_REQUEST_BYTES = MAX_UPLOAD_FILE_BYTES + 131_072
MAX_RAW_CONTENT_CHARS = 600_000
MAX_NORMALIZED_CONTENT_CHARS = 300_000
MAX_TITLE_CHARS = 500
MAX_WORKSPACE_TITLE_CHARS = 200
MAX_SOURCE_URI_CHARS = 2048
MAX_METADATA_BYTES = 16_384
MAX_METADATA_DEPTH = 5
MAX_PDF_PAGES = 100
MAX_VALIDATION_DETAILS = 20
MAX_IDEMPOTENCY_KEY_CHARS = 128
MAX_PDF_DECOMPRESSED_BYTES = 5_000_000
MAX_PDF_DECODING_WORK_BYTES = 10_000_000
MAX_PDF_STREAM_DECLARED_BYTES = 10_000_000
MAX_PARSE_OUTPUT_BYTES = 2_000_000
DEDUP_PREVIEW_LIMIT = 50
DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 100
MAX_QUERY_OFFSET = 2_147_483_647
DEFAULT_EMBEDDING_MODEL = "local-hash-v1"
DEFAULT_EMBEDDING_DIMENSION = 384
MIN_EMBEDDING_DIMENSION = 8
MAX_EMBEDDING_DIMENSION = 2048
DEFAULT_CHUNK_MAX_TOKENS = 450
MIN_CHUNK_MAX_TOKENS = 250
MAX_CHUNK_MAX_TOKENS = 800
DEFAULT_CHUNK_OVERLAP_TOKENS = 60
MAX_CHUNK_OVERLAP_TOKENS = 60
MAX_CHUNKS_PER_GENERATION = 2000
MAX_EMBEDDING_VALUES_PER_GENERATION = 2_000_000
MAX_CHUNK_HEADING_TOTAL_CHARS = 300_000
EMBEDDING_CACHE_BATCH_SIZE = 64
MAX_QUESTION_CHARS = 2000
MAX_QUESTION_SOURCE_IDS = 50
MAX_SEARCH_LIMIT = 20
DEFAULT_SEARCH_LIMIT = 10
DEFAULT_QUESTION_TOP_K = 5
MAX_QUESTION_TOP_K = 5
MAX_ANSWER_PASSAGES = 5
MAX_RETRIEVAL_CANDIDATES = 20
MAX_ANSWER_CLAIMS = 10
MAX_CLAIM_CHARS = 1000
MAX_CLAIM_CITATIONS = 5
MAX_QUOTE_CHARS = 1000
MAX_MISSING_EVIDENCE = 10
MAX_MISSING_ITEM_CHARS = 500
MAX_MODEL_CALLS_PER_RUN = 2
MAX_MODEL_RESPONSE_BYTES = 131_072
MAX_PROVIDER_REQUEST_BYTES = 65_536
RAG_CONTEXT_MAX_CHARS = 12_000
MAX_PASSAGE_CHARS = 4_000
MAX_DISPLAY_HEADING_CHARS = 500
MAX_DISPLAY_QUOTE_CHARS = 8000
MAX_TOKEN_COUNTER_VALUE = 2_147_483_647
MAX_CAREER_SCAN_VERSIONS = 2000
MAX_CAREER_SCAN_CHARS = 5_000_000
MAX_CAREER_REPORT_MATCHED_VERSIONS = 500
MAX_CAREER_REPORT_UNIQUE_DOCUMENTS = 300
MAX_CAREER_REPORT_CHARS = 2_000_000
MAX_CAREER_REQUIREMENT_MENTIONS = 10_000
PROFILE_EVIDENCE_QUOTA = 5
PROFILE_CANDIDATE_POOL = 20
MAX_EVALUATION_QUESTIONS = 100
MAX_EVALUATION_REFERENCE_SPANS = 10
MAX_EVALUATION_DATASET_BYTES = 524_288
MAX_EVALUATION_TRACE_EVENTS = 20_000
MAX_EVALUATION_TOP_K = 5
MAX_EVALUATION_LIMIT = 10
MIN_EVALUATION_LIMIT = 5
MAX_EVALUATION_LIVE_CALLS = 200
MAX_EVALUATION_LIVE_DURATION_SECONDS = 300
MAX_EVALUATION_TRACE_EXPORT_BYTES = 262_144
MAX_LANGFUSE_RESPONSE_BYTES = 65_536


def has_forbidden_chars(value: str) -> bool:
    return "\x00" in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value)


def ensure_text_clean(value: str) -> None:
    if has_forbidden_chars(value):
        raise ValueError("Text contains forbidden characters")


def _check_metadata_value(value: Any, depth: int) -> None:
    if depth > MAX_METADATA_DEPTH:
        raise ValueError("Metadata is nested too deeply")
    if isinstance(value, str):
        ensure_text_clean(value)
        return
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("Metadata keys must be strings")
            ensure_text_clean(key)
            _check_metadata_value(item, depth + 1)
        return
    if isinstance(value, list):
        for item in value:
            _check_metadata_value(item, depth + 1)
        return
    raise ValueError("Unsupported metadata value")


def validate_metadata_value(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("Metadata must be a JSON object")
    _check_metadata_value(value, 1)
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(
        "utf-8"
    )
    if len(encoded) > MAX_METADATA_BYTES:
        raise ValueError("Metadata is too large")
    return value
