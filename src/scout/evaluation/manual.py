import hashlib
import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

from scout.limits import (
    MAX_ANSWER_CLAIMS,
    MAX_CLAIM_CHARS,
    MAX_CLAIM_CITATIONS,
    MAX_EVALUATION_QUESTIONS,
    MAX_QUOTE_CHARS,
)

from .dataset import DATASET_REVISION, SCHEMA_REVISION
from .errors import EvaluationError
from .traces import atomic_write_bytes

ARTIFACT_SCHEMA_REVISION = "s08-evaluation-v1"
HEX_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_REVIEW_ROWS = MAX_EVALUATION_QUESTIONS * MAX_ANSWER_CLAIMS
MAX_REVIEW_FILE_BYTES = (
    MAX_REVIEW_ROWS * (MAX_CLAIM_CHARS + MAX_CLAIM_CITATIONS * MAX_QUOTE_CHARS) * 6
    + MAX_REVIEW_ROWS * 4096
)
MAX_REVIEW_LINES = 2000


def _invalid() -> EvaluationError:
    return EvaluationError("manual_review_invalid")


def canonical_claim_sha256(
    question_id: str,
    claim_index: int,
    text: str,
    status: str,
    citations: list[dict[str, Any]],
) -> str:
    payload = {
        "question_id": question_id,
        "claim_index": claim_index,
        "text": text,
        "status": status,
        "citations": citations,
    }
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _invalid()
        result[key] = value
    return result


def _read_json_object(path: Path, *, max_bytes: int | None = None) -> dict[str, Any]:
    try:
        if max_bytes is not None and path.stat().st_size > max_bytes:
            raise _invalid()
        raw = path.read_bytes()
        if max_bytes is not None and len(raw) > max_bytes:
            raise _invalid()
        decoded = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except EvaluationError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise _invalid() from None
    if not isinstance(decoded, dict):
        raise _invalid()
    return decoded


def _load_run_claims(artifact: dict[str, Any]) -> tuple[str, str, dict[str, list[str]], int]:
    if artifact.get("schema_revision") != ARTIFACT_SCHEMA_REVISION:
        raise _invalid()
    run_id = artifact.get("run_id")
    if not isinstance(run_id, str):
        raise _invalid()
    try:
        UUID(run_id)
    except ValueError:
        raise _invalid() from None
    dataset = artifact.get("dataset")
    if not isinstance(dataset, dict):
        raise _invalid()
    if dataset.get("corpus_revision") != "s01-v1":
        raise _invalid()
    sha = dataset.get("sha256")
    if not isinstance(sha, str) or not HEX_RE.fullmatch(sha):
        raise _invalid()
    answers = artifact.get("answers")
    if not isinstance(answers, dict):
        raise _invalid()
    claims_by_question: dict[str, list[str]] = {}
    for split_payloads in answers.values():
        if not isinstance(split_payloads, dict):
            raise _invalid()
        full = split_payloads.get("full")
        if not isinstance(full, dict):
            raise _invalid()
        questions = full.get("questions")
        if not isinstance(questions, list):
            raise _invalid()
        for row in questions:
            if not isinstance(row, dict):
                raise _invalid()
            question_id = row.get("question_id")
            count = row.get("claims_count")
            hashes = row.get("claim_hashes")
            if not isinstance(question_id, str) or type(count) is not int or count < 0:
                raise _invalid()
            if not isinstance(hashes, list) or len(hashes) != count:
                raise _invalid()
            if any(not isinstance(item, str) or not HEX_RE.fullmatch(item) for item in hashes):
                raise _invalid()
            existing = claims_by_question.get(question_id)
            if existing is not None and existing != hashes:
                raise _invalid()
            claims_by_question[question_id] = hashes
    total_claims = sum(len(hashes) for hashes in claims_by_question.values())
    return run_id, sha, claims_by_question, total_claims


def _load_review_verdicts(
    review_file: Path,
    *,
    run_id: str,
    dataset_sha256: str,
    claim_hashes_by_question: dict[str, list[str]],
) -> dict[tuple[str, int], str]:
    try:
        if review_file.stat().st_size > MAX_REVIEW_FILE_BYTES:
            raise _invalid()
        raw = review_file.read_bytes()
        if len(raw) > MAX_REVIEW_FILE_BYTES:
            raise _invalid()
        lines = raw.decode("utf-8").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
    except EvaluationError:
        raise
    except (OSError, UnicodeDecodeError, ValueError):
        raise _invalid() from None
    if len(lines) > MAX_REVIEW_LINES:
        raise _invalid()
    verdicts: dict[tuple[str, int], str] = {}
    allowed_verdicts = {"supported", "unsupported", "unclear"}
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line, object_pairs_hook=_unique_fields)
        except (json.JSONDecodeError, ValueError, RecursionError):
            raise _invalid() from None
        if not isinstance(record, dict):
            raise _invalid()
        if record.get("run_id") != run_id or record.get("dataset_sha256") != dataset_sha256:
            raise _invalid()
        question_id = record.get("question_id")
        claim_index = record.get("claim_index")
        verdict = record.get("verdict")
        claim_sha256 = record.get("claim_sha256")
        if not isinstance(question_id, str) or question_id not in claim_hashes_by_question:
            raise _invalid()
        if type(claim_index) is not int:
            raise _invalid()
        hashes = claim_hashes_by_question[question_id]
        if not (0 <= claim_index < len(hashes)):
            raise _invalid()
        if not isinstance(claim_sha256, str) or claim_sha256 != hashes[claim_index]:
            raise _invalid()
        claim_text = record.get("claim_text")
        status = record.get("status")
        raw_citations = record.get("citations")
        if (
            not isinstance(claim_text, str)
            or not isinstance(status, str)
            or not isinstance(raw_citations, list)
        ):
            raise _invalid()
        canonical_citations: list[dict[str, Any]] = []
        for citation in raw_citations:
            if not isinstance(citation, dict):
                raise _invalid()
            chunk_id = citation.get("chunk_id")
            quote = citation.get("quote")
            char_start = citation.get("char_start")
            char_end = citation.get("char_end")
            if not isinstance(chunk_id, str) or not isinstance(quote, str):
                raise _invalid()
            try:
                canonical_chunk_id = str(UUID(chunk_id))
            except ValueError:
                raise _invalid() from None
            if (
                type(char_start) is not int
                or type(char_end) is not int
                or char_start < 0
                or char_end <= char_start
                or citation.get("exact_verified") is not True
            ):
                raise _invalid()
            canonical_citations.append(
                {
                    "chunk_id": canonical_chunk_id,
                    "quote": quote,
                    "char_start": char_start,
                    "char_end": char_end,
                }
            )
        recomputed = canonical_claim_sha256(
            question_id,
            claim_index,
            claim_text,
            status,
            canonical_citations,
        )
        if recomputed != hashes[claim_index]:
            raise _invalid()
        if not isinstance(verdict, str) or verdict not in allowed_verdicts:
            raise _invalid()
        key = (question_id, claim_index)
        if key in verdicts:
            raise _invalid()
        verdicts[key] = verdict
    return verdicts


def apply_manual_review(
    run_file: Path,
    review_file: Path,
    output: Path,
) -> dict[str, Any]:
    try:
        output_resolved = output.resolve()
        if output_resolved in {run_file.resolve(), review_file.resolve()}:
            raise _invalid()
    except OSError:
        raise _invalid() from None
    artifact = _read_json_object(run_file)
    run_id, dataset_sha256, claim_hashes_by_question, total_claims = _load_run_claims(artifact)
    verdicts = _load_review_verdicts(
        review_file,
        run_id=run_id,
        dataset_sha256=dataset_sha256,
        claim_hashes_by_question=claim_hashes_by_question,
    )
    reviewed_claims = len(verdicts)
    supported_claims = sum(1 for verdict in verdicts.values() if verdict == "supported")
    if reviewed_claims == 0:
        status = "not_reviewed"
    elif reviewed_claims == total_claims:
        status = "reviewed"
    else:
        status = "partial"
    support_rate = round(supported_claims / reviewed_claims, 6) if reviewed_claims else None
    manual_support = {
        "status": status,
        "reviewed_claims": reviewed_claims,
        "total_claims": total_claims,
        "support_rate": support_rate,
        "verdict_source": "manual_review_file",
    }
    updated = dict(artifact)
    updated["manual_claim_support"] = manual_support
    payload = (
        json.dumps(
            updated,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    atomic_write_bytes(output, payload)
    return manual_support


__all__ = [
    "ARTIFACT_SCHEMA_REVISION",
    "DATASET_REVISION",
    "SCHEMA_REVISION",
    "apply_manual_review",
]
