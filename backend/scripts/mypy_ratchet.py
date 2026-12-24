"""Fail when mypy finds more errors in a file than mypy-baseline.json allows (HLX-057).

The baseline holds the number of errors each file had when it was written. A change may
leave a file's count as it is or lower it; it may not raise it, and a file that is not in
the baseline must have none. When counts go down, rerun with --update so the lower
numbers become the new limit.

    python scripts/mypy_ratchet.py            # check (CI runs this)
    python scripts/mypy_ratchet.py --update   # write the current counts as the baseline

Run it from backend/. It uses the mypy settings in pyproject.toml and the mypy version
pinned in requirements.txt, so the counts match CI.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
BASELINE = BACKEND / "mypy-baseline.json"
ERROR_LINE = re.compile(r"^(?P<path>[^:\s]+\.py):\d+: error: ")
SUMMARY = re.compile(r"^Found (?P<total>\d+) errors? in ")


def count_errors(output: str) -> Counter[str]:
    """Errors per file in mypy's output; notes and the summary line are not errors."""
    counts: Counter[str] = Counter()
    for line in output.splitlines():
        match = ERROR_LINE.match(line)
        if match:
            counts[match.group("path")] += 1
    return counts


def run_mypy() -> tuple[Counter[str], str]:
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "app"], cwd=BACKEND, capture_output=True, text=True, check=False
    )
    # 0 = no errors, 1 = errors found; anything else means mypy itself failed
    if result.returncode not in (0, 1):
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(f"mypy did not run (exit {result.returncode})")
    counts = count_errors(result.stdout)
    # mypy's own total must match what was counted, or some errors had no file and line
    summary = next((m for m in map(SUMMARY.match, result.stdout.splitlines()) if m), None)
    expected = int(summary.group("total")) if summary else -1
    if result.returncode == 1 and expected != sum(counts.values()):
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(f"mypy reported {expected} errors but {sum(counts.values())} could be matched to a file")
    return counts, result.stdout


def compare(current: Counter[str], baseline: dict[str, int]) -> tuple[list[str], list[str]]:
    """(files over their limit, files now under it)."""
    worse = [
        f"{path}: {count} errors, limit {baseline.get(path, 0)}"
        for path, count in sorted(current.items())
        if count > baseline.get(path, 0)
    ]
    better = [
        f"{path}: {current.get(path, 0)} errors, limit {limit}"
        for path, limit in sorted(baseline.items())
        if current.get(path, 0) < limit
    ]
    return worse, better


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--update", action="store_true", help="write the current counts as the baseline")
    args = parser.parse_args()

    current, output = run_mypy()
    if args.update:
        BASELINE.write_text(json.dumps(dict(sorted(current.items())), indent=2) + "\n")
        print(f"Baseline written: {sum(current.values())} errors in {len(current)} files")
        return 0

    baseline: dict[str, int] = json.loads(BASELINE.read_text())
    worse, better = compare(current, baseline)
    print(f"mypy: {sum(current.values())} errors (baseline {sum(baseline.values())})")
    if worse:
        print(output)
        print("These files have more mypy errors than the baseline allows:")
        print("\n".join(f"  {line}" for line in worse))
        print("Fix the new errors; the full mypy output is above.")
        return 1
    if better:
        print("Fewer errors than the baseline in:")
        print("\n".join(f"  {line}" for line in better))
        print("Run `python scripts/mypy_ratchet.py --update` and commit mypy-baseline.json to lock that in.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
