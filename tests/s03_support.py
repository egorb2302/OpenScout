from pathlib import Path
from typing import Any

from fastapi import FastAPI

from scout.models import IngestionJob
from scout.storage import Storage
from scout.worker import process_next_job
from tests.support import make_settings


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf(pages: list[str]) -> bytes:
    objects: dict[int, bytes] = {}
    page_count = len(pages)
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(page_count))
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>".encode("ascii")
    objects[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    for index, text in enumerate(pages):
        page_id = 4 + 2 * index
        content_id = 5 + 2 * index
        lines = text.split("\n") if text else []
        if lines:
            parts = ["BT /F1 12 Tf 72 720 Td 12 TL"]
            for line_index, line in enumerate(lines):
                if line_index > 0:
                    parts.append("T*")
                parts.append(f"({_pdf_escape(line)}) Tj")
            parts.append("ET")
            stream = "\n".join(parts)
        else:
            stream = ""
        stream_bytes = stream.encode("latin-1")
        objects[content_id] = (
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream"
        )
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for object_id in sorted(objects):
        offsets[object_id] = len(output)
        output += f"{object_id} 0 obj\n".encode("ascii")
        output += objects[object_id]
        output += b"\nendobj\n"
    total = max(objects) + 1
    xref_position = len(output)
    output += f"xref\n0 {total}\n".encode("ascii")
    output += b"0000000000 65535 f \n"
    for object_id in range(1, total):
        output += f"{offsets[object_id]:010d} 00000 n \n".encode("ascii")
    output += (
        f"trailer\n<< /Size {total} /Root 1 0 R >>\nstartxref\n{xref_position}\n%%EOF\n"
    ).encode("ascii")
    return bytes(output)


def build_corrupt_xform_pdf() -> bytes:
    page_one_stream = b"BT /F1 12 Tf 72 720 Td (Page one safe text) Tj ET"
    page_two_stream = b"q /X1 Do Q"
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R 6 0 R] /Count 2 >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        4: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>"
        ),
        5: (
            f"<< /Length {len(page_one_stream)} >>\nstream\n".encode("ascii")
            + page_one_stream
            + b"\nendstream"
        ),
        6: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> /XObject << /X1 8 0 R >> >> "
            b"/Contents 7 0 R >>"
        ),
        7: (
            f"<< /Length {len(page_two_stream)} >>\nstream\n".encode("ascii")
            + page_two_stream
            + b"\nendstream"
        ),
        8: (
            b"<< /Type /XObject /Subtype /Form /BBox [0 0 100 100] "
            b"/Length 20 /Filter /FlateDecode >>\nstream\n"
            b"not-a-valid-zlib-stream\nendstream"
        ),
    }
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for object_id in sorted(objects):
        offsets[object_id] = len(output)
        output += f"{object_id} 0 obj\n".encode("ascii")
        output += objects[object_id]
        output += b"\nendobj\n"
    total = max(objects) + 1
    xref_position = len(output)
    output += f"xref\n0 {total}\n".encode("ascii")
    output += b"0000000000 65535 f \n"
    for object_id in range(1, total):
        output += f"{offsets[object_id]:010d} 00000 n \n".encode("ascii")
    output += (
        f"trailer\n<< /Size {total} /Root 1 0 R >>\nstartxref\n{xref_position}\n%%EOF\n"
    ).encode("ascii")
    return bytes(output)


async def upload_source_file(
    client: Any,
    space_id: str,
    *,
    filename: str,
    data: bytes,
    title: str = "Uploaded source",
    kind: str = "vacancy",
    idempotency_key: str = "upload-key-1",
    source_uri: str | None = None,
    metadata: str | None = None,
) -> Any:
    form: dict[str, str] = {"kind": kind, "title": title}
    if source_uri is not None:
        form["source_uri"] = source_uri
    if metadata is not None:
        form["metadata"] = metadata
    return await client.post(
        f"/api/v1/spaces/{space_id}/sources",
        data=form,
        files={"file": (filename, data, "application/octet-stream")},
        headers={"Idempotency-Key": idempotency_key},
    )


async def upload_version_file(
    client: Any,
    space_id: str,
    source_id: str,
    *,
    filename: str,
    data: bytes,
    idempotency_key: str = "version-key-1",
    title: str | None = None,
    metadata: str | None = None,
) -> Any:
    form: dict[str, str] = {}
    if title is not None:
        form["title"] = title
    if metadata is not None:
        form["metadata"] = metadata
    return await client.post(
        f"/api/v1/spaces/{space_id}/sources/{source_id}/versions",
        data=form,
        files={"file": (filename, data, "application/octet-stream")},
        headers={"Idempotency-Key": idempotency_key},
    )


async def run_worker_steps(
    app: FastAPI,
    *,
    steps: int = 10,
) -> list[str]:
    storage = Storage(app.state.settings.storage_dir)
    outcomes: list[str] = []
    for _ in range(steps):
        outcome = await process_next_job(
            app.state.sessionmaker,
            storage,
            app.state.settings,
        )
        if outcome is None:
            break
        outcomes.append(outcome)
    return outcomes


async def job_row(app: FastAPI, job_id: str) -> IngestionJob | None:
    async with app.state.sessionmaker() as session:
        return await session.get(IngestionJob, job_id)


def worker_settings(test_url: str, storage_dir: Path, **kwargs: Any) -> Any:
    return make_settings(test_url, storage_dir=storage_dir, **kwargs)
