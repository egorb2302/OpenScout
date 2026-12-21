import importlib
import sys
from pathlib import Path
from typing import Any

from scout.limits import MAX_UPLOAD_FILE_BYTES
from scout.parsing import ParsingError, error_to_json, parse_input, parsed_to_json

CHILD_MEMORY_LIMIT_BYTES = 512 * 1024 * 1024


def _apply_memory_limit() -> None:
    try:
        resource_module: Any = importlib.import_module("resource")
    except ImportError:
        return
    limit_name = getattr(resource_module, "RLIMIT_AS", None)
    setrlimit = getattr(resource_module, "setrlimit", None)
    if limit_name is None or setrlimit is None:
        return
    try:
        setrlimit(limit_name, (CHILD_MEMORY_LIMIT_BYTES, CHILD_MEMORY_LIMIT_BYTES))
    except (ValueError, OSError):
        return


def main(argv: list[str] | None = None) -> int:
    _apply_memory_limit()
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        sys.stdout.write(error_to_json("invalid_pdf") + "\n")
        return 0
    path = Path(args[0])
    file_format = args[1]
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        sys.stdout.write(error_to_json("original_missing") + "\n")
        return 0
    except OSError:
        sys.stdout.write(error_to_json("original_missing") + "\n")
        return 0
    try:
        if len(data) > MAX_UPLOAD_FILE_BYTES:
            raise ParsingError("file_too_large")
        parsed = parse_input(file_format, data)
        sys.stdout.write(parsed_to_json(parsed) + "\n")
    except ParsingError as exc:
        sys.stdout.write(error_to_json(exc.code, exc.page_count) + "\n")
    except MemoryError:
        sys.stdout.write(error_to_json("resource_limit") + "\n")
    except Exception:
        sys.stdout.write(error_to_json("invalid_pdf") + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
