import json
from pathlib import Path

from scout.evaluation import cli
from scout.evaluation.ids import EVALUATION_WORKSPACE_ID
from tests.s08_support import make_eval_settings


def test_cli_validate_dataset_bundled_custom_and_invalid(tmp_path: Path, capsys) -> None:
    code = cli.main(["validate-dataset"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "completed"
    assert out["dataset"]["basename"] == "eval_dataset.v1.json"
    assert out["counts"]["questions_total"] == 40
    assert out["dataset"]["corpus_digest"].startswith("sha256:")
    assert str(tmp_path) not in json.dumps(out)

    custom = tmp_path / "custom-dataset.json"
    raw = Path("src/scout/evaluation/data/eval_dataset.v1.json").read_bytes()
    custom.write_bytes(raw)
    code = cli.main(["validate-dataset", "--dataset", str(custom)])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dataset"]["basename"] == "custom-dataset.json"
    assert out["dataset"]["sha256"] == (
        "a80fb8aec73e4c75f478304e784460cf00bb0cfe2c48f8135e0b878fa662ddf8"
    )
    assert str(tmp_path) not in json.dumps(out)

    parse_error_code = cli.main(["run", "--output-dir", "unused", "--limit", "PrivateQuestion"])
    assert parse_error_code == 2
    captured = capsys.readouterr()
    assert "PrivateQuestion" not in captured.out
    assert "PrivateQuestion" not in captured.err
    assert json.loads(captured.out) == {"status": "failed", "error_code": "validation_error"}

    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    code = cli.main(["validate-dataset", "--dataset", str(bad)])
    assert code == 2
    out = json.loads(capsys.readouterr().out)
    assert out == {"status": "failed", "error_code": "evaluation_dataset_invalid"}
    code = cli.main(["validate-dataset", "--dataset", str(tmp_path / "missing.json")])
    assert code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["error_code"] == "evaluation_dataset_invalid"
    nested = tmp_path / "nested.json"
    nested.write_bytes(b"[" * 50000 + b"]" * 50000)
    code = cli.main(["validate-dataset", "--dataset", str(nested)])
    assert code == 2
    out = json.loads(capsys.readouterr().out)
    assert out == {"status": "failed", "error_code": "evaluation_dataset_invalid"}


def test_cli_prepare_run_and_manual_review_roundtrip(
    test_url: str,
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    code = cli.main(["prepare"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "completed"
    assert out["action"] == "created"
    assert out["workspace_id"] == str(EVALUATION_WORKSPACE_ID)
    assert out["sources"] == 40
    assert "postgresql" not in json.dumps(out)
    assert "scout:scout" not in json.dumps(out)

    code = cli.main(["prepare"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "unchanged"

    artifact_dir = tmp_path / "cli-run"
    manual_path = tmp_path / "manual.jsonl"
    code = cli.main(
        [
            "run",
            "--output-dir",
            str(artifact_dir),
            "--run-id",
            "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
            "--answer-model",
            "demo",
            "--limit",
            "10",
            "--context-top-k",
            "5",
            "--manual-review-out",
            str(manual_path),
        ]
    )
    assert code == 0
    out_text = capsys.readouterr().out
    out = json.loads(out_text)
    assert out["status"] == "completed"
    assert out["run_status"] == "completed"
    assert out["run_id"] == "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    assert out["error_code"] is None
    assert "trace_events" in out
    assert str(tmp_path) not in out_text
    assert "scout:scout" not in out_text
    assert "live" not in out_text.lower()
    artifact = json.loads((artifact_dir / "evaluation-run.json").read_text(encoding="utf-8"))
    assert artifact["dataset"]["basename"] == "eval_dataset.v1.json"
    assert str(tmp_path) not in json.dumps(artifact)
    assert (artifact_dir / "evaluation-report.md").exists()
    assert (artifact_dir / "traces.jsonl").exists()
    assert manual_path.exists()

    lines = [
        json.loads(line)
        for line in manual_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    reviewed = [dict(lines[0])]
    reviewed[0]["verdict"] = "supported"
    review_path = tmp_path / "review.jsonl"
    review_path.write_text(json.dumps(reviewed[0]) + "\n", encoding="utf-8")
    reviewed_out = tmp_path / "reviewed-run.json"
    code = cli.main(
        [
            "apply-manual-review",
            "--run-file",
            str(artifact_dir / "evaluation-run.json"),
            "--review-file",
            str(review_path),
            "--output",
            str(reviewed_out),
        ]
    )
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "completed"
    assert out["manual_claim_support"]["reviewed_claims"] == 1
    assert out["manual_claim_support"]["support_rate"] == 1.0
    updated = json.loads(reviewed_out.read_text(encoding="utf-8"))
    assert updated["manual_claim_support"] == out["manual_claim_support"]
    assert "passed" not in updated


def test_cli_run_validation_limits_run_id_dataset_and_langfuse_config(
    test_url: str,
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    output = tmp_path / "invalid-run"
    for extra in (
        ["--limit", "4"],
        ["--limit", "11"],
        ["--context-top-k", "0"],
        ["--context-top-k", "6"],
        ["--answer-model", "bogus"],
        ["--answer-strategy", "bogus"],
        ["--reranker", "bogus"],
    ):
        code = cli.main(["run", "--output-dir", str(output), *extra])
        assert code == 2
        out = json.loads(capsys.readouterr().out)
        assert out["error_code"] == "validation_error"
        assert not output.exists()
    code = cli.main(
        [
            "run",
            "--output-dir",
            str(output),
            "--run-id",
            "not-a-uuid",
        ]
    )
    assert code == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "validation_error"
    code = cli.main(
        [
            "run",
            "--output-dir",
            str(output),
            "--run-id",
            "aaaaaaaa-bbbb-1ccc-8ddd-eeeeeeeeeeee",
        ]
    )
    assert code == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "validation_error"
    bad_dataset = tmp_path / "bad.json"
    bad_dataset.write_text("{}", encoding="utf-8")
    code = cli.main(
        [
            "run",
            "--output-dir",
            str(output),
            "--dataset",
            str(bad_dataset),
        ]
    )
    assert code == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "evaluation_dataset_invalid"

    for artifact_name in ("evaluation-run.json", "evaluation-report.md", "traces.jsonl"):
        conflict_output = tmp_path / f"conflict-{artifact_name}"
        for manual_path in (
            conflict_output / artifact_name,
            conflict_output / artifact_name / "nested-review.jsonl",
            conflict_output,
        ):
            code = cli.main(
                [
                    "run",
                    "--output-dir",
                    str(conflict_output),
                    "--manual-review-out",
                    str(manual_path),
                ]
            )
            assert code == 2
            assert json.loads(capsys.readouterr().out)["error_code"] == "validation_error"
            assert not conflict_output.exists()

    parent_conflict = tmp_path / "parent-conflict"
    code = cli.main(
        [
            "run",
            "--output-dir",
            str(parent_conflict / "run"),
            "--manual-review-out",
            str(parent_conflict),
        ]
    )
    assert code == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "validation_error"
    assert not parent_conflict.exists()

    dataset_raw = Path("src/scout/evaluation/data/eval_dataset.v1.json").read_bytes()
    dataset_conflict = tmp_path / "dataset-conflict.json"
    dataset_conflict.write_bytes(dataset_raw)
    dataset_output = tmp_path / "dataset-conflict-out"
    code = cli.main(
        [
            "run",
            "--output-dir",
            str(dataset_output),
            "--dataset",
            str(dataset_conflict),
            "--manual-review-out",
            str(dataset_conflict),
        ]
    )
    assert code == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "validation_error"
    assert dataset_conflict.read_bytes() == dataset_raw
    assert not dataset_output.exists()

    existing_output_file = tmp_path / "existing-output-file"
    existing_output_file.write_text("not a directory", encoding="utf-8")
    code = cli.main(["run", "--output-dir", str(existing_output_file)])
    assert code == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "validation_error"
    assert existing_output_file.read_text(encoding="utf-8") == "not a directory"
    file_parent = tmp_path / "file-parent"
    file_parent.write_text("not a directory", encoding="utf-8")
    code = cli.main(["run", "--output-dir", str(file_parent / "run")])
    assert code == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "validation_error"
    assert file_parent.read_text(encoding="utf-8") == "not a directory"
    artifact_dir_conflict = tmp_path / "artifact-dir-conflict"
    (artifact_dir_conflict / "evaluation-report.md").mkdir(parents=True)
    code = cli.main(["run", "--output-dir", str(artifact_dir_conflict)])
    assert code == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "validation_error"
    assert (artifact_dir_conflict / "evaluation-report.md").is_dir()

    for artifact_name in ("evaluation-run.json", "evaluation-report.md", "traces.jsonl"):
        artifact_dataset_dir = tmp_path / f"dataset-artifact-{artifact_name}"
        artifact_dataset_dir.mkdir()
        artifact_dataset = artifact_dataset_dir / artifact_name
        artifact_dataset.write_bytes(dataset_raw)
        code = cli.main(
            [
                "run",
                "--output-dir",
                str(artifact_dataset_dir),
                "--dataset",
                str(artifact_dataset),
            ]
        )
        assert code == 2
        assert json.loads(capsys.readouterr().out)["error_code"] == "validation_error"
        assert artifact_dataset.read_bytes() == dataset_raw

    langfuse_settings = make_eval_settings(
        test_url,
        tmp_path,
        langfuse_enabled=True,
    )
    monkeypatch.setattr(cli, "Settings", lambda: langfuse_settings)
    code = cli.main(["run", "--output-dir", str(output)])
    assert code == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "langfuse_config_invalid"
    assert not output.exists()

    code = cli.main(
        [
            "apply-manual-review",
            "--run-file",
            str(tmp_path / "missing-run.json"),
            "--review-file",
            str(tmp_path / "missing-review.jsonl"),
            "--output",
            str(tmp_path / "out.json"),
        ]
    )
    assert code == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "manual_review_invalid"


def test_cli_invalid_config_and_no_secret_output(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    sentinel = "secret-langfuse-value"
    monkeypatch.setenv("SCOUT_LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("SCOUT_LANGFUSE_PROJECT_ID", f"bad\n{sentinel}")
    code = cli.main(["run", "--output-dir", str(tmp_path / "out")])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "status": "failed",
        "error_code": "config_invalid",
    }
    assert sentinel not in captured.out
    assert sentinel not in captured.err
    assert not (tmp_path / "out").exists()


def test_cli_rejects_nonfinite_live_cost_settings(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    for env_name in (
        "SCOUT_LIVE_MODEL_MAX_COST_USD",
        "SCOUT_LIVE_MODEL_INPUT_COST_PER_MTOK",
        "SCOUT_LIVE_MODEL_OUTPUT_COST_PER_MTOK",
    ):
        for index, value in enumerate(("1e999", "nan", "-inf")):
            monkeypatch.setenv(env_name, value)
            output = tmp_path / f"nonfinite-{env_name}-{index}"
            code = cli.main(["run", "--output-dir", str(output)])
            captured = capsys.readouterr()
            assert code == 2
            assert captured.err == ""
            assert json.loads(captured.out) == {
                "status": "failed",
                "error_code": "config_invalid",
            }
            assert not output.exists()
        monkeypatch.delenv(env_name, raising=False)


def test_cli_unexpected_error_static_no_traceback(
    test_url: str,
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    monkeypatch.setattr(cli, "Settings", lambda: settings)

    async def boom(*args, **kwargs):
        raise RuntimeError("secret boom detail")

    monkeypatch.setattr(cli, "_prepare", boom)
    code = cli.main(["prepare"])
    captured = capsys.readouterr()
    assert code == 1
    assert json.loads(captured.out) == {
        "status": "failed",
        "error_code": "internal_error",
    }
    assert "secret boom detail" not in captured.out
    assert "Traceback" not in captured.out
    assert captured.err == ""
