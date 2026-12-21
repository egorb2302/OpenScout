import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"
QUESTION_EN = "Where do they require experience evaluating RAG and what in my work confirms it?"
OWNER_ID = "b3f0a1c2-4d5e-4f60-8a7b-9c0d1e2f3a4b"
COMPOSE_FILES = ["-f", "compose.yaml", "-f", "compose.dev.yaml"]


def _pick_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])


def _run(
    command: list[str],
    env: dict[str, str],
    timeout: float = 300.0,
) -> dict[str, Any]:
    started = time.perf_counter()
    completed = subprocess.run(
        command,
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    return {
        "command": command,
        "returncode": completed.returncode,
        "stdout": completed.stdout.strip(),
        "stderr": completed.stderr.strip(),
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def _http(
    base_url: str,
    method: str,
    path: str,
    payload: Any = None,
) -> dict[str, Any]:
    data = None
    headers: dict[str, str] = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base_url + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read().decode("utf-8")
            return {
                "status": response.status,
                "body": json.loads(raw) if raw else None,
                "request_id": response.headers.get("X-Request-ID"),
            }
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        return {
            "status": exc.code,
            "body": json.loads(raw) if raw else None,
            "request_id": exc.headers.get("X-Request-ID"),
        }


def _parse_seed_json(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{"):
            return json.loads(stripped)
    raise ValueError("Seed JSON output not found")


def _compose(
    project: str,
    env: dict[str, str],
    *args: str,
    timeout: float = 300.0,
) -> dict[str, Any]:
    return _run(
        ["docker", "compose", "-p", project, *COMPOSE_FILES, *args],
        env=env,
        timeout=timeout,
    )


def _container_id(project: str, service: str, env: dict[str, str]) -> str:
    result = _compose(project, env, "ps", "-a", "-q", service, timeout=30)
    ids = [line.strip() for line in result["stdout"].splitlines() if line.strip()]
    return ids[0] if ids else ""


def _container_health(project: str, service: str, env: dict[str, str]) -> str:
    container_id = _container_id(project, service, env)
    if not container_id:
        return "missing"
    result = _run(
        ["docker", "inspect", "--format", "{{.State.Health.Status}}", container_id],
        env,
        timeout=30,
    )
    return result["stdout"].strip() if result["returncode"] == 0 else "missing"


def _container_exit_code(project: str, service: str, env: dict[str, str]) -> int | None:
    container_id = _container_id(project, service, env)
    if not container_id:
        return None
    result = _run(
        ["docker", "inspect", "--format", "{{.State.ExitCode}}", container_id],
        env,
        timeout=30,
    )
    if result["returncode"] != 0:
        return None
    try:
        return int(result["stdout"].strip())
    except ValueError:
        return None


def _wait_api(
    project: str,
    env: dict[str, str],
    base_url: str,
    timeout: float = 120.0,
) -> dict[str, Any]:
    deadline = time.time() + timeout
    last: dict[str, Any] = {}
    while time.time() < deadline:
        api_health = _container_health(project, "api", env)
        db_health = _container_health(project, "db", env)
        last = {"api": api_health, "db": db_health}
        if api_health == "healthy" and db_health == "healthy":
            ready = _http(base_url, "GET", "/api/v1/health/ready")
            if ready["status"] == 200:
                return {"api_health": api_health, "db_health": db_health, "ready": ready}
        time.sleep(1.0)
    raise RuntimeError(f"Containers did not become healthy: {last}")


def _redact_secret(value: Any, secret: str) -> tuple[Any, bool]:
    if isinstance(value, dict):
        found = False
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            cleaned, item_found = _redact_secret(item, secret)
            redacted[key] = cleaned
            found = found or item_found
        return redacted, found
    if isinstance(value, list):
        found = False
        items: list[Any] = []
        for item in value:
            cleaned, item_found = _redact_secret(item, secret)
            items.append(cleaned)
            found = found or item_found
        return items, found
    if isinstance(value, str) and secret in value:
        return value.replace(secret, "***"), True
    return value, False


def _write_evidence(evidence_dir: Path, payload: dict[str, Any]) -> None:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "container-acceptance.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    from tests.support import measure_pull_responsiveness

    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-dir", default="reviews/S02/evidence")
    parser.add_argument("--api-port", type=int, default=8097)
    parser.add_argument("--db-port", type=int, default=55532)
    args = parser.parse_args(argv)
    evidence_dir = (PROJECT_ROOT / args.evidence_dir).resolve()
    api_port = _pick_port(args.api_port)
    db_port = _pick_port(args.db_port)
    project = f"scout_s03_acceptance_{secrets.token_hex(3)}"
    password = secrets.token_urlsafe(24)
    env = os.environ.copy()
    env.update(
        {
            "SCOUT_API_PORT": str(api_port),
            "SCOUT_DB_PORT": str(db_port),
            "SCOUT_MODE": "demo",
            "SCOUT_OWNER_ID": OWNER_ID,
            "SCOUT_DEMO_SOURCE_DELAY_MS": "0",
            "SCOUT_LOG_LEVEL": "INFO",
            "POSTGRES_USER": "scout",
            "POSTGRES_PASSWORD": password,
            "POSTGRES_DB": "scout",
        }
    )
    base_url = f"http://127.0.0.1:{api_port}"
    results: dict[str, Any] = {
        "scope": "isolated Compose project; default project untouched",
        "project": project,
        "ports": {"api": api_port, "db": db_port},
        "docker": {
            "version": _run(["docker", "--version"], env, timeout=30)["stdout"],
            "compose": _run(["docker", "compose", "version"], env, timeout=30)["stdout"],
            "server": _run(
                ["docker", "info", "--format", "{{.ServerVersion}} OS={{.OSType}}"],
                env,
                timeout=30,
            )["stdout"],
        },
        "checks": {},
        "steps": {},
        "started_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    errors: list[str] = []

    def check(name: str, condition: bool, detail: Any = None) -> None:
        results["checks"][name] = {"passed": bool(condition), "detail": detail}
        if not condition:
            errors.append(name)

    try:
        up = _compose(project, env, "up", "-d", "--build", timeout=900)
        results["steps"]["up_build"] = {
            "returncode": up["returncode"],
            "elapsed_ms": up["elapsed_ms"],
        }
        if up["returncode"] != 0:
            raise RuntimeError(up["stderr"][-1000:] or "compose up failed")
        startup = _wait_api(project, env, base_url)
        migrate_exit = _container_exit_code(project, "migrate", env)
        results["steps"]["startup"] = startup
        results["steps"]["migrate_exit_code"] = migrate_exit
        check(
            "containers_healthy_and_migration_completed",
            startup["db_health"] == "healthy"
            and startup["api_health"] == "healthy"
            and migrate_exit == 0,
            {"startup": startup, "migrate_exit_code": migrate_exit},
        )

        live = _http(base_url, "GET", "/api/v1/health/live")
        meta_before = _http(base_url, "GET", "/api/v1/meta")
        ask_before = _http(base_url, "POST", "/api/v1/ask", {"question": QUESTION_EN})
        results["steps"]["clean_start"] = {
            "live": live,
            "meta": meta_before,
            "ask": ask_before,
        }
        check(
            "clean_start_empty_corpus",
            live["status"] == 200
            and meta_before["status"] == 200
            and meta_before["body"]["corpus"]["seeded"] is False
            and meta_before["body"]["corpus"]["integrity"] == "empty"
            and ask_before["status"] == 409
            and ask_before["body"]["code"] == "demo_corpus_unavailable"
            and "answer" not in ask_before["body"],
        )

        seed1 = _compose(project, env, "run", "--rm", "api", "python", "-m", "scout.seed")
        seed2 = _compose(project, env, "run", "--rm", "api", "python", "-m", "scout.seed")
        seed_check = _compose(
            project,
            env,
            "run",
            "--rm",
            "api",
            "python",
            "-m",
            "scout.seed",
            "--check",
        )
        s1 = _parse_seed_json(seed1["stdout"])
        s2 = _parse_seed_json(seed2["stdout"])
        sc = _parse_seed_json(seed_check["stdout"])
        results["steps"]["seeds"] = {
            "run_1": {"exit": seed1["returncode"], "result": s1},
            "run_2": {"exit": seed2["returncode"], "result": s2},
            "check": {"exit": seed_check["returncode"], "result": sc},
        }
        check(
            "container_seed_twice_same_corpus",
            seed1["returncode"] == 0
            and seed2["returncode"] == 0
            and seed_check["returncode"] == 0
            and s1["ok"] is True
            and s2["ok"] is True
            and sc["ok"] is True
            and s1["inserted"] == 45
            and s2["inserted"] == 0
            and s2["updated"] == 0
            and s2["unchanged"] == 45
            and s1["corpus_digest"] == s2["corpus_digest"] == GOLDEN_DIGEST
            and sc["actual_digest"] == GOLDEN_DIGEST
            and s2["counts"]["total"] == 45
            and s2["counts"]["sources"] == 40,
            {"digest": s2["corpus_digest"], "counts": s2["counts"]},
        )

        meta_after = _http(base_url, "GET", "/api/v1/meta")
        listing = _http(base_url, "GET", "/api/v1/demo/corpus?limit=100")
        ask_ok = _http(base_url, "POST", "/api/v1/ask", {"question": QUESTION_EN})
        ask_unknown = _http(base_url, "POST", "/api/v1/ask", {"question": "Unknown question"})
        results["steps"]["demo"] = {
            "meta": meta_after,
            "listing_count": len(listing["body"]["items"]),
            "ask": ask_ok,
            "ask_unknown": ask_unknown,
        }
        items = listing["body"]["items"]
        note_rev2 = next(item for item in items if item["kind"] == "note" and item["revision"] == 2)
        course = next(item for item in items if item["kind"] == "course")
        check(
            "container_demo_fixture_and_corpus",
            meta_after["status"] == 200
            and meta_after["body"]["mode"] == "demo"
            and meta_after["body"]["demo_available"] is True
            and meta_after["body"]["live_available"] is False
            and meta_after["body"]["model_available"] is False
            and meta_after["body"]["corpus"]["seeded"] is True
            and meta_after["body"]["corpus"]["integrity"] == "ok"
            and meta_after["body"]["corpus"]["actual_digest"] == GOLDEN_DIGEST
            and len(items) == 45
            and ask_ok["status"] == 200
            and ask_ok["body"]["simulated"] is True
            and ask_ok["body"]["origin"] == "prerecorded"
            and ask_ok["body"]["model_usage"] is None
            and ask_ok["body"]["outcome"] == "insufficient_evidence"
            and len(ask_ok["body"]["citations"]) == 2
            and ask_unknown["status"] == 404
            and ask_unknown["body"]["code"] == "demo_fixture_not_found",
        )

        def storage_file_count() -> int:
            result = _compose(
                project,
                env,
                "exec",
                "-T",
                "api",
                "python",
                "-c",
                "from scout.config import Settings; from scout.storage import Storage; "
                "print(len(list(Storage(Settings().storage_dir).scan_original_keys())))",
                timeout=60,
            )
            lines = [
                line.strip()
                for line in (result["stdout"] or "").splitlines()
                if line.strip().isdigit()
            ]
            return int(lines[-1]) if lines else -1

        def wait_job(client: httpx.Client, job_id: str, expected: str) -> dict[str, Any]:
            deadline = time.time() + 30
            last: dict[str, Any] = {}
            while time.time() < deadline:
                response = client.get(f"/api/v1/jobs/{job_id}")
                if response.status_code == 200:
                    last = response.json()
                    if last["stage"] == expected:
                        return last
                time.sleep(0.2)
            return last

        def wait_file_count(expected: int) -> int:
            deadline = time.time() + 20
            last = storage_file_count()
            while time.time() < deadline and last != expected:
                time.sleep(0.2)
                last = storage_file_count()
            return last

        from tests.s03_support import build_corrupt_xform_pdf, build_pdf

        container_sentinel = "SENTINEL_S03_CONTAINER_PRIVATE"
        container_filename = "Ivan_Petrov_SENTINEL_CV.pdf"
        s03_details: dict[str, Any] = {}
        with httpx.Client(base_url=base_url, timeout=20.0) as client:
            space_response = client.post(
                "/api/v1/spaces",
                json={"title": "S03 container space", "template": "career_intelligence"},
            )
            space_id = space_response.json()["id"]
            paste = client.post(
                f"/api/v1/spaces/{space_id}/sources",
                json={
                    "kind": "vacancy",
                    "title": "S03 container paste",
                    "content": f"{container_sentinel}\r\n\r\nSecond line",
                },
                headers={"Idempotency-Key": "container-s03-paste"},
            )
            assert paste.status_code == 202, paste.text
            paste_job_id = paste.json()["job_id"]
            paste_source_id = paste.json()["source_id"]
            paste_done = wait_job(client, paste_job_id, "ready")
            paste_detail = client.get(f"/api/v1/spaces/{space_id}/sources/{paste_source_id}").json()
            ready_file_count = wait_file_count(1)

            scan = client.post(
                f"/api/v1/spaces/{space_id}/sources",
                data={"kind": "vacancy", "title": "S03 container scan"},
                files={"file": (container_filename, build_pdf(["", ""]), "application/pdf")},
                headers={"Idempotency-Key": "container-s03-scan"},
            )
            assert scan.status_code == 202, scan.text
            scan_done = wait_job(client, scan.json()["job_id"], "failed")
            scan_source = client.get(
                f"/api/v1/spaces/{space_id}/sources/{scan.json()['source_id']}"
            ).json()
            after_scan_files = wait_file_count(1)

            pdf_upload = client.post(
                f"/api/v1/spaces/{space_id}/sources",
                data={"kind": "vacancy", "title": "S03 container pdf"},
                files={
                    "file": (
                        container_filename,
                        build_pdf(["First page ready", "Second page ready"]),
                        "application/pdf",
                    )
                },
                headers={"Idempotency-Key": "container-s03-pdf"},
            )
            assert pdf_upload.status_code == 202, pdf_upload.text
            pdf_source_id = pdf_upload.json()["source_id"]
            pdf_done = wait_job(client, pdf_upload.json()["job_id"], "ready")
            pdf_before = client.get(f"/api/v1/spaces/{space_id}/sources/{pdf_source_id}").json()
            corrupt = client.post(
                f"/api/v1/spaces/{space_id}/sources/{pdf_source_id}/versions",
                files={
                    "file": (
                        container_filename,
                        build_corrupt_xform_pdf(),
                        "application/pdf",
                    )
                },
                headers={"Idempotency-Key": "container-s03-corrupt"},
            )
            assert corrupt.status_code == 202, corrupt.text
            corrupt_done = wait_job(client, corrupt.json()["job_id"], "failed")
            pdf_after = client.get(f"/api/v1/spaces/{space_id}/sources/{pdf_source_id}").json()
            deleted = client.delete(f"/api/v1/sources/{paste_source_id}")
            assert deleted.status_code == 200, deleted.text
            after_delete_files = wait_file_count(1)
            history = client.get(
                f"/api/v1/spaces/{space_id}/sources",
                params={"include_deleted": "true"},
            ).json()
            tombstone = next(item for item in history["items"] if item["id"] == paste_source_id)
        s03_details = {
            "paste_job": paste_done,
            "paste_content": paste_detail.get("current_content"),
            "paste_page_map": paste_detail.get("current_version", {}).get("page_map"),
            "ready_file_count": ready_file_count,
            "scan_job": scan_done,
            "scan_current_version": scan_source.get("current_version_id"),
            "after_scan_file_count": after_scan_files,
            "pdf_job": pdf_done,
            "pdf_page_count": pdf_before.get("current_version", {}).get("page_count"),
            "corrupt_job": corrupt_done,
            "pdf_current_before": pdf_before.get("current_version_id"),
            "pdf_current_after": pdf_after.get("current_version_id"),
            "pdf_after_content": pdf_after.get("current_content"),
            "after_delete_file_count": after_delete_files,
            "tombstone_latest_job": tombstone.get("latest_job"),
        }
        results["steps"]["s03_jobs"] = s03_details
        check(
            "container_s03_worker_publish_scan_corrupt",
            paste_done.get("stage") == "ready"
            and paste_detail.get("current_content") == f"{container_sentinel}\n\nSecond line"
            and s03_details["paste_page_map"]["pages"][0]["char_end"]
            == len(paste_detail.get("current_content", ""))
            and ready_file_count == 1
            and scan_done.get("error_code") == "needs_ocr"
            and scan_done.get("page_count") == 2
            and scan_source.get("current_version_id") is None
            and after_scan_files == 1
            and pdf_done.get("stage") == "ready"
            and pdf_before.get("current_version", {}).get("page_count") == 2
            and corrupt_done.get("error_code") == "invalid_pdf"
            and pdf_after.get("current_version_id") == pdf_before.get("current_version_id")
            and pdf_after.get("current_content") == pdf_before.get("current_content")
            and after_delete_files == 1
            and tombstone.get("latest_job") is None,
            {
                "paste_stage": paste_done.get("stage"),
                "scan_error": scan_done.get("error_code"),
                "corrupt_error": corrupt_done.get("error_code"),
                "files": [ready_file_count, after_scan_files, after_delete_files],
            },
        )

        delay_env = dict(env)
        delay_env["SCOUT_DEMO_SOURCE_DELAY_MS"] = "2000"
        delay_env["SCOUT_MODE"] = "demo"
        _compose(project, delay_env, "up", "-d", "--no-build", "api")
        _wait_api(project, delay_env, base_url)
        measurement = measure_pull_responsiveness(
            base_url,
            note_rev2["source_id"],
            expected_delay_ms=2000,
        )
        results["steps"]["delayed_source"] = measurement.summary()
        check(
            "container_delayed_source_responsive",
            measurement.passed is True
            and measurement.pull["status"] == 200
            and measurement.pull["elapsed_ms"] >= 2000
            and measurement.pull["body"]["delay_ms"] == 2000
            and measurement.pull["body"]["revision"] == 2,
            measurement.summary()["timeline"],
        )

        restore_env = dict(env)
        restore_env["SCOUT_DEMO_SOURCE_DELAY_MS"] = "0"
        restore_env["SCOUT_MODE"] = "demo"
        _compose(project, restore_env, "up", "-d", "--no-build", "api")
        _wait_api(project, restore_env, base_url)
        sentinel_response = _http(
            base_url,
            "GET",
            "/api/v1/demo/corpus?kind=SENTINEL_CONTAINER_LOG",
        )
        logs = _compose(project, restore_env, "logs", "--no-color", "api")
        log_text = (logs["stdout"] or "") + "\n" + (logs["stderr"] or "")
        worker_logs = _compose(project, restore_env, "logs", "--no-color", "worker")
        worker_log_text = (worker_logs["stdout"] or "") + "\n" + (worker_logs["stderr"] or "")
        results["steps"]["log_privacy"] = {
            "sentinel_status": sentinel_response["status"],
            "has_structured_request_log": "http_request" in log_text,
            "has_access_log": "HTTP/1.1" in log_text,
            "has_document_content": "Northwind Analytics" in log_text,
            "has_sentinel": "SENTINEL_CONTAINER_LOG" in log_text,
            "log_bytes": len(log_text.encode("utf-8")),
            "worker_has_job_events": "worker_job" in worker_log_text,
            "worker_has_s03_content": container_sentinel in worker_log_text,
            "worker_has_s03_filename": container_filename in worker_log_text,
        }
        check(
            "container_logs_content_free",
            sentinel_response["status"] == 422
            and "http_request" in log_text
            and "HTTP/1.1" not in log_text
            and "Northwind Analytics" not in log_text
            and "SENTINEL_CONTAINER_LOG" not in log_text
            and container_sentinel not in log_text
            and "worker_job" in worker_log_text
            and container_sentinel not in worker_log_text
            and container_filename not in worker_log_text,
            results["steps"]["log_privacy"],
        )

        down_keep = _compose(project, restore_env, "down")
        up_persist = _compose(project, restore_env, "up", "-d", "--no-build")
        wait_persist = _wait_api(project, restore_env, base_url)
        meta_persist = _http(base_url, "GET", "/api/v1/meta")
        listing_persist = _http(base_url, "GET", "/api/v1/demo/corpus?limit=100")
        ask_persist = _http(base_url, "POST", "/api/v1/ask", {"question": QUESTION_EN})
        results["steps"]["persisted_volume"] = {
            "down_keep_exit": down_keep["returncode"],
            "up_exit": up_persist["returncode"],
            "startup": wait_persist,
            "meta": meta_persist,
            "listing_count": len(listing_persist["body"]["items"]),
            "ask_status": ask_persist["status"],
        }
        check(
            "persisted_volume_restart_keeps_corpus",
            down_keep["returncode"] == 0
            and up_persist["returncode"] == 0
            and meta_persist["status"] == 200
            and meta_persist["body"]["corpus"]["seeded"] is True
            and meta_persist["body"]["corpus"]["integrity"] == "ok"
            and meta_persist["body"]["corpus"]["actual_digest"] == GOLDEN_DIGEST
            and len(listing_persist["body"]["items"]) == 45
            and ask_persist["status"] == 200,
        )

        live_env = dict(env)
        live_env["SCOUT_MODE"] = "live"
        live_env["SCOUT_DEMO_SOURCE_DELAY_MS"] = "0"
        live_up = _compose(project, live_env, "up", "-d", "--no-build", "api")
        _wait_api(project, live_env, base_url)
        live_health = {
            "live": _http(base_url, "GET", "/api/v1/health/live"),
            "ready": _http(base_url, "GET", "/api/v1/health/ready"),
        }
        live_meta = _http(base_url, "GET", "/api/v1/meta")
        live_ask = _http(base_url, "POST", "/api/v1/ask", {"question": QUESTION_EN})
        live_ask_unknown = _http(base_url, "POST", "/api/v1/ask", {"question": "Unknown live"})
        live_corpus = _http(base_url, "GET", "/api/v1/demo/corpus")
        live_detail = _http(base_url, "GET", f"/api/v1/demo/corpus/{course['id']}")
        live_pull = _http(base_url, "POST", f"/api/v1/demo/sources/{note_rev2['source_id']}/pull")
        results["steps"]["live_mode"] = {
            "up_exit": live_up["returncode"],
            "health": live_health,
            "meta": live_meta,
            "ask": live_ask,
            "ask_unknown": live_ask_unknown,
            "corpus": live_corpus,
            "detail": live_detail,
            "pull": live_pull,
        }
        check(
            "container_live_mode_explicitly_unavailable",
            live_health["live"]["status"] == 200
            and live_health["ready"]["status"] == 200
            and live_meta["status"] == 200
            and live_meta["body"]["mode"] == "live"
            and live_meta["body"]["demo_available"] is False
            and live_meta["body"]["live_available"] is False
            and live_meta["body"]["model_available"] is False
            and live_ask["status"] == 503
            and live_ask["body"]["code"] == "live_unavailable"
            and live_ask_unknown["status"] == 503
            and live_ask_unknown["body"]["code"] == "live_unavailable"
            and "answer" not in live_ask["body"]
            and live_corpus["status"] == 409
            and live_corpus["body"]["code"] == "demo_mode_required"
            and live_detail["status"] == 409
            and live_pull["status"] == 409,
        )
    except Exception as exc:
        results["error"] = {"type": type(exc).__name__, "message": str(exc)[:1000]}
        errors.append(f"exception:{type(exc).__name__}")
    finally:
        cleanup = _compose(project, env, "down", "-v", "--remove-orphans", timeout=120)
        results["cleanup"] = {
            "project": project,
            "returncode": cleanup["returncode"],
            "command": cleanup["command"],
        }
        results["finished_at"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        results["failed_checks"] = errors
        results["all_passed"] = not errors
        redacted_results, secret_found = _redact_secret(results, password)
        results = redacted_results
        results["secret_leak_check"] = {
            "checked_generated_password": True,
            "passed": not secret_found,
        }
        results["all_passed"] = results["all_passed"] and results["secret_leak_check"]["passed"]
        if secret_found:
            results["failed_checks"].append("secret_leak_detected")
        _write_evidence(evidence_dir, results)
        print(
            json.dumps(
                {
                    "passed": results["all_passed"],
                    "checks": sorted(results["checks"]),
                    "failed": results["failed_checks"],
                },
                indent=2,
            )
        )
    return 0 if results["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
