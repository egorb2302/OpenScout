import hashlib
import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfWriter

from scout.parsing import (
    ParsingError,
    parse_input,
    parsed_from_checkpoint,
    parsed_to_checkpoint,
    validate_page_map,
)
from scout.storage import OriginalNotFound, Storage, StorageError
from tests.s03_support import build_corrupt_xform_pdf, build_pdf


def test_parse_text_normalizes_and_maps_offsets() -> None:
    raw = "  Cafe\u0301  \r\n\r\nSecond line   \r\n\r\n\U0001f680  "
    parsed = parse_input("txt", raw.encode("utf-8"))
    assert parsed.normalized_text == "Caf\u00e9\n\nSecond line\n\n\U0001f680"
    assert parsed.parser_rev == "txt-v1"
    assert parsed.page_count == 1
    assert parsed.page_map == {
        "schema": "scout-page-map-v1",
        "page_count": 1,
        "pages": [{"page": 1, "char_start": 0, "char_end": len(parsed.normalized_text)}],
    }
    quote = "Second line\n\n\U0001f680"
    start = parsed.normalized_text.index(quote)
    assert parsed.normalized_text[start : start + len(quote)] == quote
    assert parsed.content_hash == hashlib.sha256(parsed.normalized_text.encode()).hexdigest()


def test_parse_pdf_extracts_pages_and_empty_page_ranges() -> None:
    data = build_pdf(["First page text", "", "Third page line"])
    parsed = parse_input("pdf", data)
    assert parsed.parser_rev == "pdf-v1"
    assert parsed.page_count == 3
    assert parsed.page_map["page_count"] == 3
    pages = parsed.page_map["pages"]
    assert [entry["page"] for entry in pages] == [1, 2, 3]
    assert pages[0]["char_start"] == 0
    assert pages[1]["char_start"] == pages[1]["char_end"] == pages[0]["char_end"]
    assert pages[2]["char_start"] == pages[1]["char_end"]
    assert pages[-1]["char_end"] == len(parsed.normalized_text)
    validate_page_map(parsed.page_map, parsed.normalized_text)


def test_parse_pdf_scan_marked_needs_ocr() -> None:
    data = build_pdf(["", ""])
    with pytest.raises(ParsingError) as exc:
        parse_input("pdf", data)
    assert exc.value.code == "needs_ocr"
    assert exc.value.page_count == 2


def test_parse_corrupt_xform_rejected() -> None:
    data = build_corrupt_xform_pdf()
    with pytest.raises(ParsingError) as exc:
        parse_input("pdf", data)
    assert exc.value.code == "invalid_pdf"


def test_parse_text_errors_and_markdown() -> None:
    with pytest.raises(ParsingError) as invalid_encoding:
        parse_input("txt", b"\xff\xfe")
    assert invalid_encoding.value.code == "invalid_text_encoding"
    with pytest.raises(ParsingError) as nul_text:
        parse_input("txt", b"hello\x00world")
    assert nul_text.value.code == "invalid_text"
    with pytest.raises(ParsingError) as empty:
        parse_input("txt", b"   \r\n\t")
    assert empty.value.code == "empty_content"
    with pytest.raises(ParsingError) as too_long:
        parse_input("txt", ("a" * 300_001).encode())
    assert too_long.value.code == "content_too_long"
    md = parse_input("md", "\ufeff# Heading\r\n\r\nLine  ".encode("utf-8"))
    assert md.normalized_text == "# Heading\n\nLine"
    assert md.parser_rev == "md-v1"


def test_parse_pdf_limits_and_encrypted() -> None:
    with pytest.raises(ParsingError) as too_many:
        parse_input("pdf", build_pdf([""] * 101))
    assert too_many.value.code == "too_many_pages"
    assert too_many.value.page_count == 101
    with pytest.raises(ParsingError) as too_long:
        parse_input("pdf", build_pdf(["a" * 150_001, "b" * 150_001]))
    assert too_long.value.code == "content_too_long"
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.encrypt("secret")
    buffer = BytesIO()
    writer.write(buffer)
    with pytest.raises(ParsingError) as encrypted:
        parse_input("pdf", buffer.getvalue())
    assert encrypted.value.code == "pdf_encrypted"
    with pytest.raises(ParsingError) as tiny_invalid:
        parse_input("pdf", b"not-a-pdf")
    assert tiny_invalid.value.code == "invalid_pdf"
    with pytest.raises(ParsingError) as empty_file:
        parse_input("txt", b"")
    assert empty_file.value.code == "empty_content"
    with pytest.raises(ParsingError) as oversized:
        parse_input("txt", b"a" * (10 * 1024 * 1024 + 1))
    assert oversized.value.code == "file_too_large"


def test_parse_pdf_total_length_includes_page_separators() -> None:
    data = build_pdf(["a" * 150_000, "b" * 150_000])
    with pytest.raises(ParsingError) as too_long:
        parse_input("pdf", data)
    assert too_long.value.code == "content_too_long"


def test_storage_scan_isolates_permission_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = Storage(tmp_path / "root")
    kept_key, _, _ = storage.write_original(b"kept file")
    denied_key, _, _ = storage.write_original(b"denied file")
    storage.ensure_dirs()
    kept_temp_key = "originals/" + ("1" * 32)
    denied_temp_key = "originals/" + ("2" * 32)
    kept_temp = storage.temp_path_for(kept_temp_key)
    kept_temp.write_bytes(b"temp kept")
    denied_temp = storage.temp_path_for(denied_temp_key)
    denied_temp.write_bytes(b"temp denied")
    denied_names = {denied_key.split("/", 1)[1], denied_temp.name}
    original_is_file = Path.is_file

    def denied_is_file(self: Path) -> bool:
        if self.name in denied_names:
            raise PermissionError(str(self))
        return original_is_file(self)

    monkeypatch.setattr(Path, "is_file", denied_is_file)
    originals = dict(storage.scan_original_keys())
    temps = dict(storage.scan_temp_files())
    assert kept_key in originals
    assert denied_key not in originals
    assert kept_temp_key in temps
    assert denied_temp_key not in temps
    original_iterdir = Path.iterdir

    def denied_iterdir(self: Path) -> object:
        if self == tmp_path / "root" / "tmp":
            raise PermissionError(str(self))
        return original_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", denied_iterdir)
    assert storage.scan_temp_files() == []


def test_parse_child_unreadable_original_is_internal_error(tmp_path: Path) -> None:
    directory = tmp_path / "not-a-file"
    directory.mkdir()
    unreadable = subprocess.run(
        [sys.executable, "-m", "scout.parse_child", str(directory), "txt"],
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert unreadable.returncode == 0
    assert unreadable.stderr == b""
    unreadable_payload = json.loads(unreadable.stdout.decode("utf-8"))
    assert unreadable_payload["ok"] is False
    assert unreadable_payload["error_code"] == "internal_error"
    missing = subprocess.run(
        [sys.executable, "-m", "scout.parse_child", str(tmp_path / "missing.txt"), "txt"],
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert missing.returncode == 0
    missing_payload = json.loads(missing.stdout.decode("utf-8"))
    assert missing_payload["ok"] is False
    assert missing_payload["error_code"] == "original_missing"


def test_storage_scan_skips_files_vanishing_during_stat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = Storage(tmp_path / "root")
    kept_key, _, _ = storage.write_original(b"kept file")
    vanished_key, _, _ = storage.write_original(b"vanished file")
    storage.ensure_dirs()
    kept_temp_key = "originals/" + ("b" * 32)
    vanished_temp_key = "originals/" + ("c" * 32)
    kept_temp = storage.temp_path_for(kept_temp_key)
    kept_temp.write_bytes(b"temp kept")
    vanished_temp = storage.temp_path_for(vanished_temp_key)
    vanished_temp.write_bytes(b"temp vanished")
    vanishing_names = {vanished_key.split("/", 1)[1], vanished_temp.name}
    original_is_file = Path.is_file
    original_stat = Path.stat

    def fake_is_file(self: Path) -> bool:
        if self.name in vanishing_names:
            return True
        return original_is_file(self)

    def fake_stat(self: Path, *args: object, **kwargs: object) -> object:
        if self.name in vanishing_names:
            raise FileNotFoundError(str(self))
        return original_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", fake_is_file)
    monkeypatch.setattr(Path, "stat", fake_stat)
    originals = dict(storage.scan_original_keys())
    temps = dict(storage.scan_temp_files())
    assert kept_key in originals
    assert vanished_key not in originals
    assert kept_temp_key in temps
    assert vanished_temp_key not in temps


def test_page_map_validator_rejects_bad_maps() -> None:
    text = "abcdef"
    good = {
        "schema": "scout-page-map-v1",
        "page_count": 2,
        "pages": [
            {"page": 1, "char_start": 0, "char_end": 3},
            {"page": 2, "char_start": 3, "char_end": 6},
        ],
    }
    validate_page_map(good, text)
    bad_maps = [
        {**good, "schema": "wrong"},
        {**good, "page_count": 3},
        {
            "schema": "scout-page-map-v1",
            "page_count": 2,
            "pages": [
                {"page": 1, "char_start": 0, "char_end": 2},
                {"page": 2, "char_start": 3, "char_end": 6},
            ],
        },
        {
            "schema": "scout-page-map-v1",
            "page_count": 1,
            "pages": [{"page": 2, "char_start": 0, "char_end": 6}],
        },
        {
            "schema": "scout-page-map-v1",
            "page_count": 1,
            "pages": [{"page": 1, "char_start": 0, "char_end": 7}],
        },
        {
            "schema": "scout-page-map-v1",
            "page_count": 1,
            "pages": [{"page": True, "char_start": 0, "char_end": 6}],
        },
        {
            "schema": "scout-page-map-v1",
            "page_count": 1,
            "pages": [{"page": 1.0, "char_start": 0, "char_end": 6}],
        },
        {"schema": "scout-page-map-v1", "page_count": 0, "pages": []},
    ]
    for bad in bad_maps:
        with pytest.raises(ValueError):
            validate_page_map(bad, text)


def test_checkpoint_roundtrip_and_invalid_rejection() -> None:
    data = build_pdf(["Checkpoint page"])
    parsed = parse_input("pdf", data)
    sha = hashlib.sha256(data).hexdigest()
    checkpoint = parsed_to_checkpoint(parsed, sha)
    restored = parsed_from_checkpoint(checkpoint, "pdf", sha)
    assert restored == parsed
    assert parsed_from_checkpoint(checkpoint, "txt", sha) is None
    assert parsed_from_checkpoint(checkpoint, "pdf", "0" * 64) is None
    broken = json.loads(json.dumps(checkpoint))
    broken["parsed"]["content_hash"] = "0" * 64
    assert parsed_from_checkpoint(broken, "pdf", sha) is None


def test_checkpoint_rejects_format_page_limit_violations() -> None:
    text = "abcdef"
    content_hash = hashlib.sha256(text.encode()).hexdigest()
    original_sha = "a" * 64
    pdf_pages = [{"page": page, "char_start": 0, "char_end": 0} for page in range(1, 101)] + [
        {"page": 101, "char_start": 0, "char_end": len(text)}
    ]
    pdf_checkpoint = {
        "schema": "scout-checkpoint-v1",
        "parsed": {
            "parser_rev": "pdf-v1",
            "original_sha256": original_sha,
            "content_hash": content_hash,
            "normalized_text": text,
            "page_map": {
                "schema": "scout-page-map-v1",
                "page_count": 101,
                "pages": pdf_pages,
            },
            "page_count": 101,
        },
    }
    assert parsed_from_checkpoint(pdf_checkpoint, "pdf", original_sha) is None
    valid_pdf_pages = [{"page": page, "char_start": 0, "char_end": 0} for page in range(1, 100)] + [
        {"page": 100, "char_start": 0, "char_end": len(text)}
    ]
    valid_pdf_checkpoint = {
        "schema": "scout-checkpoint-v1",
        "parsed": {
            "parser_rev": "pdf-v1",
            "original_sha256": original_sha,
            "content_hash": content_hash,
            "normalized_text": text,
            "page_map": {
                "schema": "scout-page-map-v1",
                "page_count": 100,
                "pages": valid_pdf_pages,
            },
            "page_count": 100,
        },
    }
    assert parsed_from_checkpoint(valid_pdf_checkpoint, "pdf", original_sha) is not None
    txt_checkpoint = {
        "schema": "scout-checkpoint-v1",
        "parsed": {
            "parser_rev": "txt-v1",
            "original_sha256": original_sha,
            "content_hash": content_hash,
            "normalized_text": text,
            "page_map": {
                "schema": "scout-page-map-v1",
                "page_count": 2,
                "pages": [
                    {"page": 1, "char_start": 0, "char_end": 3},
                    {"page": 2, "char_start": 3, "char_end": 6},
                ],
            },
            "page_count": 2,
        },
    }
    assert parsed_from_checkpoint(txt_checkpoint, "txt", original_sha) is None
    valid_txt_checkpoint = {
        "schema": "scout-checkpoint-v1",
        "parsed": {
            "parser_rev": "txt-v1",
            "original_sha256": original_sha,
            "content_hash": content_hash,
            "normalized_text": text,
            "page_map": {
                "schema": "scout-page-map-v1",
                "page_count": 1,
                "pages": [{"page": 1, "char_start": 0, "char_end": 6}],
            },
            "page_count": 1,
        },
    }
    assert parsed_from_checkpoint(valid_txt_checkpoint, "txt", original_sha) is not None


def test_storage_opaque_keys_paths_and_roundtrip(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "root")
    key, sha, size = storage.write_original(b"hello storage")
    assert key.startswith("originals/")
    assert len(key) == 42
    assert sha == hashlib.sha256(b"hello storage").hexdigest()
    assert size == 13
    assert storage.read_original(key) == b"hello storage"
    assert storage.original_matches(key, sha, size) == "ok"
    assert storage.original_matches(key, "0" * 64, size) == "corrupt"
    assert storage.original_matches("originals/" + "f" * 32, sha, size) == "missing"
    assert not list((tmp_path / "root" / "tmp").glob("*.part"))
    assert storage.delete_object(key) is True
    assert storage.delete_object(key) is False
    with pytest.raises(OriginalNotFound):
        storage.read_original(key)
    for bad in (
        "/etc/passwd",
        "../secret",
        "originals/../../secret",
        "originals/short",
        "originals/" + "A" * 32,
        "tmp/" + "a" * 32,
    ):
        with pytest.raises(StorageError):
            storage.validate_key(bad)
    with pytest.raises(StorageError):
        storage.path_for("../x")
    with pytest.raises(StorageError):
        storage.key_for_object_id("../x")
    assert isinstance(storage.new_object_id(), str)
    assert len(list(storage.scan_original_keys())) == 0


def test_parse_child_subprocess_output_and_stderr_privacy(tmp_path: Path) -> None:
    corrupt_path = tmp_path / "corrupt.pdf"
    corrupt_data = build_corrupt_xform_pdf()
    corrupt_path.write_bytes(corrupt_data)
    result = subprocess.run(
        [sys.executable, "-m", "scout.parse_child", str(corrupt_path), "pdf"],
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0
    assert result.stderr == b""
    payload = json.loads(result.stdout.decode("utf-8"))
    assert payload["ok"] is False
    assert payload["error_code"] == "invalid_pdf"
    assert b"Page one safe text" not in result.stdout
    assert b"Page one safe text" not in result.stderr

    good_path = tmp_path / "good.txt"
    good_path.write_bytes(b"Line one\r\nLine two")
    ok = subprocess.run(
        [sys.executable, "-m", "scout.parse_child", str(good_path), "txt"],
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert ok.returncode == 0
    assert ok.stderr == b""
    body = json.loads(ok.stdout.decode("utf-8"))
    assert body["ok"] is True
    assert body["normalized_text"] == "Line one\nLine two"
    assert body["parser_rev"] == "txt-v1"
