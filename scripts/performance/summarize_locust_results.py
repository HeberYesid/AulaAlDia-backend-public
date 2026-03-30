"""Summarize Locust stats CSV files with error-rate and latency indicators."""

from __future__ import annotations

import argparse
import csv
import glob
from pathlib import Path


def to_float(value: str) -> float:
    if value in (None, ""):
        return 0.0
    return float(value)


def summarize_file(path: Path) -> str:
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    aggregated = next((row for row in rows if row.get("Name") == "Aggregated"), None)
    if aggregated is None:
        return f"{path.name}: no aggregated row found"

    total_requests = to_float(aggregated.get("Request Count", "0"))
    total_failures = to_float(aggregated.get("Failure Count", "0"))
    error_rate = (total_failures / total_requests * 100) if total_requests else 0.0

    lines = [
        path.name,
        (
            "  AGG "
            f"req={int(total_requests)} "
            f"fail={int(total_failures)} "
            f"err={error_rate:.2f}% "
            f"rps={to_float(aggregated.get('Requests/s', '0')):.2f} "
            f"avg={to_float(aggregated.get('Average Response Time', '0')):.2f} "
            f"p95={aggregated.get('95%', 'n/a')} "
            f"p99={aggregated.get('99%', 'n/a')}"
        ),
    ]

    for row in rows:
        name = row.get("Name")
        if not name or name == "Aggregated":
            continue

        request_count = to_float(row.get("Request Count", "0"))
        failure_count = to_float(row.get("Failure Count", "0"))
        endpoint_error_rate = (
            (failure_count / request_count * 100) if request_count else 0.0
        )

        lines.append(
            (
                f"  - {name}: "
                f"req={int(request_count)} "
                f"err={endpoint_error_rate:.2f}% "
                f"avg={to_float(row.get('Average Response Time', '0')):.2f} "
                f"p95={row.get('95%', 'n/a')} "
                f"p99={row.get('99%', 'n/a')}"
            )
        )

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--glob",
        dest="glob_pattern",
        default="backend/performance/results/baseline_*_stats.csv",
        help="Glob pattern to match Locust stats CSV files.",
    )
    args = parser.parse_args()

    matched = sorted(Path(p) for p in glob.glob(args.glob_pattern))
    if not matched:
        print(f"No files matched: {args.glob_pattern}")
        return

    for path in matched:
        print(summarize_file(path))
        print()


if __name__ == "__main__":
    main()
