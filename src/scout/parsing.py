import hashlib
import json
import logging
import warnings
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from pypdf import Configuration, PdfReader, overwrite_configuration
from pypdf.errors import LimitReachedError, PdfReadError, PyPdfError

from scout.corpus.text import normalize_text
from scout.limits import (
    MAX_NORMALIZED_CONTENT_CHARS,
    MAX_PDF_DECODING_WORK_BYTES,
    MAX_PDF_DECOMPRESSED_BYTES,
    MAX_PDF_PAGES,
    MAX_PDF_STREAM_DECLARED_BYTES,
    MAX_UPLOAD_FILE_BYTES,
    has_forbidden_chars,
)

PARSER_REVS: dict[str, str] = {
    "txt": "txt-v1",
    "md": "md-v1",
    "pdf": "pdf-v1",
    "text": "plain-v1",
}

ERROR_REASONS: dict[str, str] = {
    "needs_ocr": "PDF has no extractable text; OCR is required",
    "invalid_pdf": "PDF could not be parsed reliably",
    "pdf_encrypted": "Encrypted PDF is not supported",
    "too_many_pages": "PDF exceeds the page limit",
    "content_too_long": "Content exceeds the text limit",
    "empty_content": "Content is empty",
    "invalid_text_encoding": "Text is not valid UTF-8",
    "invalid_text": "Text contains forbidden characters",
    "resource_limit": "Document exceeds parsing resource limits",
    "parse_timeout": "Document parsing timed out",
    "original_missing": "Original file is missing",
    "original_corrupt": "Original file failed integrity verification",
    "version_conflict": "Source changed while the import was processing",
    "source_archived": "Source is archived",
    "source_deleted": "Source has been deleted",
    "internal_error": "Internal processing error",
    "attempts_exhausted": "Processing attempts were exhausted",
    "file_too_large": "File exceeds the size limit",
    "index_limit_exceeded": "Index exceeds chunk or vector limits",
}

RETRYABLE_ERROR_CODES = frozenset({"source_archived", "internal_error"})


class ParsingError(Exception):
    def __init__(self, code: str, page_count: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.page_count = page_count


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    normalized_text: str
    content_hash: str
    page_map: dict[str, Any]
    page_count: int
    parser_rev: str


class _LogCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def parser_rev_for_format(file_format: str) -> str:
    try:
        return PARSER_REVS[file_format]
    except KeyError as exc:
        raise ParsingError("invalid_pdf") from exc


def default_page_map() -> dict[str, Any]:
    return {"schema": "scout-page-map-v1", "page_count": 0, "pages": []}


def _single_page_map(text: str) -> dict[str, Any]:
    return {
        "schema": "scout-page-map-v1",
        "page_count": 1,
        "pages": [{"page": 1, "char_start": 0, "char_end": len(text)}],
    }


def validate_page_map(page_map: Any, normalized_text: str) -> None:
    if not isinstance(page_map, dict):
        raise ValueError("Page map must be an object")
    if page_map.get("schema") != "scout-page-map-v1":
        raise ValueError("Unsupported page map schema")
    page_count = page_map.get("page_count")
    pages = page_map.get("pages")
    if not isinstance(page_count, int) or isinstance(page_count, bool) or page_count < 0:
        raise ValueError("Invalid page count")
    if not isinstance(pages, list) or len(pages) != page_count:
        raise ValueError("Page map entries do not match page count")
    if page_count == 0:
        if normalized_text:
            raise ValueError("Empty page map for non-empty text")
        return
    total = len(normalized_text)
    cursor = 0
    for index, entry in enumerate(pages, start=1):
        if not isinstance(entry, dict) or set(entry) != {"page", "char_start", "char_end"}:
            raise ValueError("Invalid page map entry")
        page_number = entry["page"]
        start = entry["char_start"]
        end = entry["char_end"]
        if type(page_number) is not int or page_number != index:
            raise ValueError("Page numbers must be sequential")
        if (
            not isinstance(start, int)
            or isinstance(start, bool)
            or not isinstance(end, int)
            or isinstance(end, bool)
        ):
            raise ValueError("Page offsets must be integers")
        if start != cursor or end < start or end > total:
            raise ValueError("Page ranges must be contiguous and bounded")
        cursor = end
    if cursor != total:
        raise ValueError("Page map does not cover normalized text")


def _parse_text_bytes(data: bytes, file_format: str) -> ParsedDocument:
    if len(data) > MAX_UPLOAD_FILE_BYTES:
        raise ParsingError("file_too_large")
    try:
        raw = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParsingError("invalid_text_encoding") from exc
    if has_forbidden_chars(raw):
        raise ParsingError("invalid_text")
    normalized = normalize_text(raw)
    if not normalized:
        raise ParsingError("empty_content")
    if len(normalized) > MAX_NORMALIZED_CONTENT_CHARS:
        raise ParsingError("content_too_long")
    if file_format == "text":
        normalized = normalize_text(raw)
    return ParsedDocument(
        normalized_text=normalized,
        content_hash=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        page_map=_single_page_map(normalized),
        page_count=1,
        parser_rev=parser_rev_for_format(file_format),
    )


def _configure_pypdf() -> Configuration:
    return overwrite_configuration(
        maximum_declared_stream_length=MAX_PDF_STREAM_DECLARED_BYTES,
        array_based_stream_maximum_output_length=MAX_PDF_DECOMPRESSED_BYTES,
        jbig2_maximum_output_length=MAX_PDF_DECOMPRESSED_BYTES,
        lzw_maximum_output_length=MAX_PDF_DECOMPRESSED_BYTES,
        run_length_maximum_output_length=MAX_PDF_DECOMPRESSED_BYTES,
        zlib_maximum_output_length=MAX_PDF_DECOMPRESSED_BYTES,
        zlib_maximum_recovery_input_length=1_000_000,
        brotli_maximum_output_length=MAX_PDF_DECOMPRESSED_BYTES,
        ascii85_maximum_output_length=MAX_PDF_DECOMPRESSED_BYTES,
        image_maximum_buffer_size=MAX_PDF_DECOMPRESSED_BYTES,
        stream_decoding_work_maximum_length=MAX_PDF_DECODING_WORK_BYTES,
        stream_parsing_work_maximum_count=100_000,
        xform_maximum_invocations_per_extraction=500,
        page_tree_maximum_entries=1000,
        page_tree_maximum_depth=20,
        page_tree_maximum_page_entries=1000,
        array_maximum_element_count=100_000,
        dictionary_maximum_element_count=100_000,
        embedded_files_maximum_count=10,
    )


def _parse_pdf_bytes(data: bytes) -> ParsedDocument:
    if len(data) > MAX_UPLOAD_FILE_BYTES:
        raise ParsingError("file_too_large")
    _configure_pypdf()
    logger = logging.getLogger("pypdf")
    capture = _LogCapture()
    old_handlers = list(logger.handlers)
    old_level = logger.level
    old_propagate = logger.propagate
    logger.handlers = [capture]
    logger.setLevel(logging.WARNING)
    logger.propagate = False
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            try:
                reader = PdfReader(BytesIO(data), strict=True)
                if reader.is_encrypted:
                    raise ParsingError("pdf_encrypted")
                page_count = int(reader.get_num_pages())
                if page_count > MAX_PDF_PAGES:
                    raise ParsingError("too_many_pages", page_count=page_count)
                if page_count < 1:
                    raise ParsingError("invalid_pdf", page_count=page_count)
                pages = reader.pages
                if len(pages) != page_count:
                    raise ParsingError("invalid_pdf", page_count=page_count)
                page_texts: list[str] = []
                total_chars = 0
                for page in pages:
                    extracted = page.extract_text()
                    if extracted is not None and not isinstance(extracted, str):
                        raise ParsingError("invalid_pdf", page_count=page_count)
                    if extracted and has_forbidden_chars(extracted):
                        raise ParsingError("invalid_pdf", page_count=page_count)
                    normalized = normalize_text(extracted or "")
                    total_chars += len(normalized)
                    if total_chars > MAX_NORMALIZED_CONTENT_CHARS:
                        raise ParsingError("content_too_long", page_count=page_count)
                    page_texts.append(normalized)
            except ParsingError:
                raise
            except LimitReachedError as exc:
                raise ParsingError("resource_limit") from exc
            except MemoryError as exc:
                raise ParsingError("resource_limit") from exc
            except (PdfReadError, PyPdfError, ValueError, KeyError, IndexError) as exc:
                raise ParsingError("invalid_pdf") from exc
            except Exception as exc:
                raise ParsingError("invalid_pdf") from exc
            if capture.records or caught:
                raise ParsingError("invalid_pdf", page_count=page_count)
    finally:
        logger.handlers = old_handlers
        logger.setLevel(old_level)
        logger.propagate = old_propagate

    nonempty_pages = [index for index, text in enumerate(page_texts) if text]
    if not nonempty_pages:
        raise ParsingError("needs_ocr", page_count=page_count)
    last_nonempty = nonempty_pages[-1]
    parts: list[str] = []
    page_entries: list[dict[str, int]] = []
    cursor = 0
    for page_index, text in enumerate(page_texts):
        page_number = page_index + 1
        if not text:
            page_entries.append({"page": page_number, "char_start": cursor, "char_end": cursor})
            continue
        start = cursor
        parts.append(text)
        cursor += len(text)
        if page_index < last_nonempty:
            parts.append("\n\n")
            cursor += 2
        page_entries.append({"page": page_number, "char_start": start, "char_end": cursor})
    normalized_pdf = "".join(parts)
    if len(normalized_pdf) > MAX_NORMALIZED_CONTENT_CHARS:
        raise ParsingError("content_too_long", page_count=page_count)
    page_map = {
        "schema": "scout-page-map-v1",
        "page_count": page_count,
        "pages": page_entries,
    }
    validate_page_map(page_map, normalized_pdf)
    return ParsedDocument(
        normalized_text=normalized_pdf,
        content_hash=hashlib.sha256(normalized_pdf.encode("utf-8")).hexdigest(),
        page_map=page_map,
        page_count=page_count,
        parser_rev=parser_rev_for_format("pdf"),
    )


def parse_input(file_format: str, data: bytes) -> ParsedDocument:
    if file_format in {"txt", "md", "text"}:
        return _parse_text_bytes(data, file_format)
    if file_format == "pdf":
        return _parse_pdf_bytes(data)
    raise ParsingError("invalid_pdf")


def parsed_to_checkpoint(parsed: ParsedDocument, original_sha256: str) -> dict[str, Any]:
    return {
        "schema": "scout-checkpoint-v1",
        "parsed": {
            "parser_rev": parsed.parser_rev,
            "original_sha256": original_sha256,
            "content_hash": parsed.content_hash,
            "normalized_text": parsed.normalized_text,
            "page_map": parsed.page_map,
            "page_count": parsed.page_count,
        },
    }


def parsed_from_checkpoint(
    checkpoint: Any,
    file_format: str,
    original_sha256: str,
) -> ParsedDocument | None:
    if not isinstance(checkpoint, dict) or checkpoint.get("schema") != "scout-checkpoint-v1":
        return None
    payload = checkpoint.get("parsed")
    if not isinstance(payload, dict):
        return None
    try:
        parser_rev = payload["parser_rev"]
        checkpoint_sha = payload["original_sha256"]
        content_hash = payload["content_hash"]
        normalized_text = payload["normalized_text"]
        page_map = payload["page_map"]
        page_count = payload["page_count"]
    except KeyError:
        return None
    if not all(
        isinstance(value, str)
        for value in (parser_rev, checkpoint_sha, content_hash, normalized_text)
    ):
        return None
    if parser_rev != parser_rev_for_format(file_format):
        return None
    if checkpoint_sha != original_sha256:
        return None
    if len(normalized_text) > MAX_NORMALIZED_CONTENT_CHARS or not normalized_text:
        return None
    if hashlib.sha256(normalized_text.encode("utf-8")).hexdigest() != content_hash:
        return None
    if not isinstance(page_count, int) or isinstance(page_count, bool):
        return None
    if file_format == "pdf":
        if page_count < 1 or page_count > MAX_PDF_PAGES:
            return None
    elif file_format in {"txt", "md", "text"}:
        if page_count != 1:
            return None
    else:
        return None
    try:
        validate_page_map(page_map, normalized_text)
    except ValueError:
        return None
    if page_map.get("page_count") != page_count:
        return None
    return ParsedDocument(
        normalized_text=normalized_text,
        content_hash=content_hash,
        page_map=page_map,
        page_count=page_count,
        parser_rev=parser_rev,
    )


def parse_worker_output(payload: Any) -> ParsedDocument:
    if not isinstance(payload, dict):
        raise ParsingError("invalid_pdf")
    if payload.get("ok") is True:
        try:
            doc = ParsedDocument(
                normalized_text=str(payload["normalized_text"]),
                content_hash=str(payload["content_hash"]),
                page_map=payload["page_map"],
                page_count=int(payload["page_count"]),
                parser_rev=str(payload["parser_rev"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ParsingError("invalid_pdf") from exc
        if hashlib.sha256(doc.normalized_text.encode("utf-8")).hexdigest() != doc.content_hash:
            raise ParsingError("invalid_pdf")
        try:
            validate_page_map(doc.page_map, doc.normalized_text)
        except ValueError as exc:
            raise ParsingError("invalid_pdf") from exc
        return doc
    code = payload.get("error_code")
    page_count = payload.get("page_count")
    if not isinstance(code, str) or code not in ERROR_REASONS:
        code = "invalid_pdf"
    if not isinstance(page_count, int) or isinstance(page_count, bool):
        page_count = None
    raise ParsingError(code, page_count=page_count)


def parsed_to_json(parsed: ParsedDocument) -> str:
    return json.dumps(
        {
            "ok": True,
            "normalized_text": parsed.normalized_text,
            "content_hash": parsed.content_hash,
            "page_map": parsed.page_map,
            "page_count": parsed.page_count,
            "parser_rev": parsed.parser_rev,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def error_to_json(code: str, page_count: int | None = None) -> str:
    return json.dumps(
        {"ok": False, "error_code": code, "page_count": page_count},
        ensure_ascii=False,
        separators=(",", ":"),
    )


__all__ = [
    "ERROR_REASONS",
    "PARSER_REVS",
    "RETRYABLE_ERROR_CODES",
    "ParsedDocument",
    "ParsingError",
    "default_page_map",
    "error_to_json",
    "parse_input",
    "parse_worker_output",
    "parsed_from_checkpoint",
    "parsed_to_checkpoint",
    "parsed_to_json",
    "parser_rev_for_format",
    "validate_page_map",
]
