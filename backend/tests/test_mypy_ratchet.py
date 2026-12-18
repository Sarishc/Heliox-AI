"""The mypy ratchet counts errors per file and fails only when a file goes over its limit (HLX-057)."""

import importlib.util
import json
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("mypy_ratchet", BACKEND / "scripts" / "mypy_ratchet.py")
ratchet = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ratchet)

MYPY_OUTPUT = """\
app/a.py:3: error: Incompatible types in assignment  [assignment]
app/a.py:9: error: Missing return statement  [return]
app/a.py:9: note: See https://mypy.readthedocs.io
app/b.py:1: error: Name "x" is not defined  [name-defined]
Found 3 errors in 2 files (checked 2 source files)
"""


def test_counts_errors_per_file_and_skips_notes_and_summary():
    assert ratchet.count_errors(MYPY_OUTPUT) == Counter({"app/a.py": 2, "app/b.py": 1})


def test_a_file_at_its_limit_passes():
    worse, better = ratchet.compare(Counter({"app/a.py": 2}), {"app/a.py": 2})
    assert worse == [] and better == []


def test_a_file_over_its_limit_fails():
    worse, _ = ratchet.compare(Counter({"app/a.py": 3}), {"app/a.py": 2})
    assert worse == ["app/a.py: 3 errors, limit 2"]


def test_a_file_missing_from_the_baseline_may_have_no_errors():
    worse, _ = ratchet.compare(Counter({"app/new.py": 1}), {})
    assert worse == ["app/new.py: 1 errors, limit 0"]


def test_fewer_errors_are_reported_so_the_baseline_can_go_down():
    worse, better = ratchet.compare(Counter({"app/a.py": 1}), {"app/a.py": 2, "app/gone.py": 4})
    assert worse == []
    assert better == ["app/a.py: 1 errors, limit 2", "app/gone.py: 0 errors, limit 4"]


def test_the_committed_baseline_is_a_map_of_files_to_counts():
    baseline = json.loads((BACKEND / "mypy-baseline.json").read_text())
    assert baseline and all(path.startswith("app/") and isinstance(n, int) and n > 0 for path, n in baseline.items())
