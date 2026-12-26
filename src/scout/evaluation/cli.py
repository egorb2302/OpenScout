import argparse
import asyncio
import json
from pathlib import Path
from typing import Any, NoReturn
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from scout.config import Settings
from scout.db import build_engine

from .dataset import load_dataset
from .errors import EvaluationError
from .manual import apply_manual_review
from .runner import _dataset_block, run_evaluation
from .workspace import prepare_evaluation_workspace


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def _load_settings() -> Settings | None:
    try:
        return Settings()
    except ValidationError:
        return None


def _parse_run_id(value: str | None) -> UUID | None:
    if value is None:
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        raise EvaluationError("validation_error") from None
    if parsed.version != 4:
        raise EvaluationError("validation_error")
    return parsed


async def _prepare(settings: Settings) -> dict[str, Any]:
    engine = build_engine(settings.database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            return await prepare_evaluation_workspace(session, settings)
    finally:
        await engine.dispose()


def _command_prepare() -> int:
    settings = _load_settings()
    if settings is None:
        _print_json({"status": "failed", "error_code": "config_invalid"})
        return 2
    try:
        result = asyncio.run(_prepare(settings))
    except EvaluationError as exc:
        _print_json({"status": "failed", "error_code": exc.code})
        return 2
    except Exception:
        _print_json({"status": "failed", "error_code": "internal_error"})
        return 1
    _print_json({"status": "completed", **result})
    return 0


def _command_validate_dataset(dataset: Path | None) -> int:
    try:
        loaded = load_dataset(dataset)
    except EvaluationError as exc:
        _print_json({"status": "failed", "error_code": exc.code})
        return 2
    except Exception:
        _print_json({"status": "failed", "error_code": "internal_error"})
        return 1
    block = _dataset_block(loaded)
    _print_json(
        {
            "status": "completed",
            "dataset": block,
            "counts": loaded.counts,
            "split_counts": loaded.split_counts,
        }
    )
    return 0


def _command_run(args: argparse.Namespace) -> int:
    settings = _load_settings()
    if settings is None:
        _print_json({"status": "failed", "error_code": "config_invalid"})
        return 2
    try:
        run_id = _parse_run_id(args.run_id)
        result = asyncio.run(
            run_evaluation(
                settings,
                output_dir=Path(args.output_dir),
                dataset_path=Path(args.dataset) if args.dataset else None,
                run_id=run_id,
                answer_model=args.answer_model,
                answer_strategy=args.answer_strategy,
                reranker=args.reranker,
                limit=args.limit,
                context_top_k=args.context_top_k,
                export_langfuse=args.export_langfuse,
                manual_review_out=(
                    Path(args.manual_review_out) if args.manual_review_out else None
                ),
            )
        )
    except EvaluationError as exc:
        _print_json({"status": "failed", "error_code": exc.code})
        return 2
    except Exception:
        _print_json({"status": "failed", "error_code": "internal_error"})
        return 1
    _print_json(
        {
            "status": result["run_status"],
            "run_status": result["run_status"],
            "run_id": result["run_id"],
            "error_code": result["error_code"],
            "trace_events": result["trace_events"],
        }
    )
    return int(result["exit_code"])


def _command_apply_manual_review(args: argparse.Namespace) -> int:
    try:
        summary = apply_manual_review(
            Path(args.run_file),
            Path(args.review_file),
            Path(args.output),
        )
    except EvaluationError as exc:
        _print_json({"status": "failed", "error_code": exc.code})
        return 2
    except Exception:
        _print_json({"status": "failed", "error_code": "internal_error"})
        return 1
    _print_json({"status": "completed", "manual_claim_support": summary})
    return 0


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise EvaluationError("validation_error") from None


def _build_parser() -> argparse.ArgumentParser:
    parser = _JsonArgumentParser(prog="python -m scout.evaluation")
    subparsers = parser.add_subparsers(
        dest="command", required=True, parser_class=_JsonArgumentParser
    )
    subparsers.add_parser("prepare")
    validate_parser = subparsers.add_parser("validate-dataset")
    validate_parser.add_argument("--dataset", default=None)
    run_parser = subparsers.add_parser("run")
    run_parser.add_argument("--output-dir", required=True)
    run_parser.add_argument("--dataset", default=None)
    run_parser.add_argument("--run-id", default=None)
    run_parser.add_argument("--answer-model", default="demo")
    run_parser.add_argument("--answer-strategy", default="hybrid")
    run_parser.add_argument("--reranker", default="none")
    run_parser.add_argument("--limit", type=int, default=10)
    run_parser.add_argument("--context-top-k", type=int, default=5)
    run_parser.add_argument("--export-langfuse", action="store_true")
    run_parser.add_argument("--manual-review-out", default=None)
    apply_parser = subparsers.add_parser("apply-manual-review")
    apply_parser.add_argument("--run-file", required=True)
    apply_parser.add_argument("--review-file", required=True)
    apply_parser.add_argument("--output", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except EvaluationError as exc:
        _print_json({"status": "failed", "error_code": exc.code})
        return 2
    if args.command == "prepare":
        return _command_prepare()
    if args.command == "validate-dataset":
        return _command_validate_dataset(Path(args.dataset) if args.dataset is not None else None)
    if args.command == "run":
        return _command_run(args)
    if args.command == "apply-manual-review":
        return _command_apply_manual_review(args)
    _print_json({"status": "failed", "error_code": "validation_error"})
    return 2
