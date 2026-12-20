import argparse
import json
import sys
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _pick_note_source_id(base_url: str) -> str:
    with httpx.Client(base_url=base_url, timeout=5.0) as client:
        response = client.get("/api/v1/demo/corpus", params={"kind": "note", "limit": 100})
        response.raise_for_status()
        items = response.json()["items"]
    revision_two = [item for item in items if item["revision"] == 2]
    if not revision_two:
        raise SystemExit("No seeded note revision 2 found")
    return str(revision_two[0]["source_id"])


def main(argv: list[str] | None = None) -> int:
    from tests.support import measure_pull_responsiveness

    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8087")
    parser.add_argument("--source-id", default=None)
    parser.add_argument("--expected-delay-ms", type=int, default=2000)
    parser.add_argument("--compact", action="store_true")
    args = parser.parse_args(argv)

    source_id = args.source_id or _pick_note_source_id(args.base_url)
    measurement = measure_pull_responsiveness(
        args.base_url,
        source_id,
        expected_delay_ms=args.expected_delay_ms,
    )
    summary = measurement.summary()
    if args.compact:
        summary = {key: value for key, value in summary.items() if key != "samples"}
        summary["sample_count"] = len(measurement.samples)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2))
    return 0 if measurement.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
