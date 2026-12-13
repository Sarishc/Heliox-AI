#!/usr/bin/env python3
"""Run docs/QUICKSTART.md's own commands against a live API and check their expected output (HLX-101).

Every ```bash block runs, in order, in one bash session (variables carry over), with
`set -euo pipefail`. A ```text block after "Expected output:" must appear, line by line, in the
output of the bash block before it. Markers on the line just before a block:

  <!-- doc-test: skip (reason) -->   not run (starting services; CI starts the same API)
  <!-- doc-test: run for 40s -->     run for that long, then stopped (long-running commands)

The only change made to the commands is the API address: http://localhost:8000 becomes --base-url.
Commands run in a scratch directory (with agent/ linked in), so their files stay out of the checkout.

    python3 scripts/doc_test_quickstart.py --base-url http://127.0.0.1:8000
    python3 scripts/doc_test_quickstart.py --start-api   # starts uvicorn from backend/ first

Exits non-zero, naming the failing block, if a command fails or an expected line is missing.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

REPO = Path(__file__).resolve().parent.parent
DOC_ADDRESS = "http://localhost:8000"
MARKER = "@@HELIOX-DOC-TEST-BLOCK {}@@"
MARKER_RE = re.compile(r"@@HELIOX-DOC-TEST-BLOCK (\w+)@@")


@dataclass
class Block:
    number: int
    line: int
    code: str
    heading: str
    skip: Optional[str] = None
    run_for: Optional[int] = None
    expected: List[str] = field(default_factory=list)


def _says_expected(lines: List[str], fence_line: int) -> bool:
    for back in range(fence_line - 1, max(fence_line - 4, -1), -1):
        if lines[back].strip():
            return lines[back].strip().lower().startswith("expected output")
    return False


def parse(markdown: str) -> List[Block]:
    lines = markdown.splitlines()
    blocks: List[Block] = []
    heading, pending_marker, i = "", None, 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        marker = re.fullmatch(r"<!--\s*doc-test:\s*(.*?)\s*-->", stripped)
        fence = re.match(r"^```(\w*)\s*$", line)
        if line.startswith("#"):
            heading = line.lstrip("# ").strip()
            pending_marker = None
        elif marker:
            pending_marker = marker.group(1)
        elif fence:
            lang, start = fence.group(1), i
            body: List[str] = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                body.append(lines[i])
                i += 1
            if lang == "bash":
                block = Block(
                    number=len(blocks) + 1,
                    line=start + 1,
                    code="\n".join(body),
                    heading=heading,
                )
                if pending_marker:
                    skip = re.fullmatch(r"skip\s*\((.*)\)", pending_marker)
                    run_for = re.fullmatch(r"run for (\d+)s", pending_marker)
                    if skip:
                        block.skip = skip.group(1)
                    elif run_for:
                        block.run_for = int(run_for.group(1))
                    else:
                        raise SystemExit(
                            f"Unknown doc-test marker before line {start + 1}: {pending_marker!r}"
                        )
                blocks.append(block)
            elif lang in ("sh", "shell", "console", "zsh"):
                raise SystemExit(
                    f"Line {start + 1}: use ```bash for commands (```{lang} blocks would not be tested)"
                )
            elif lang == "text" and blocks and _says_expected(lines, start):
                if blocks[-1].skip:
                    raise SystemExit(
                        f"Line {start + 1}: expected output after a skipped block can never be checked"
                    )
                blocks[-1].expected.extend(x.strip() for x in body if x.strip())
            pending_marker = None
        elif stripped:
            pending_marker = None  # a marker applies only to the block right after it
        i += 1
    return blocks


def build_script(
    blocks: List[Block], base_url: str, timeout_cmd: str = "timeout"
) -> str:
    out = [
        "set -euo pipefail",
        "set -a  # export every variable, so timed blocks' sub-shells see them",
    ]
    for b in blocks:
        # A newline first: curl output often lacks one, and the marker must start its own line
        out.append(f"printf '\\n%s\\n' '{MARKER.format(b.number)}'")
        if b.skip:
            continue
        code = b.code.replace(DOC_ADDRESS, base_url)
        if b.run_for:
            quoted = code.replace("'", "'\"'\"'")
            out.append(
                f"{timeout_cmd} {b.run_for} bash -c 'set -euo pipefail\n{quoted}' || [ $? -eq 124 ]"
            )
        else:
            out.append(code)
    out.append(f"printf '\\n%s\\n' '{MARKER.format('end')}'")
    return "\n".join(out) + "\n"


def wait_for(url: str, seconds: int = 60) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(1)
    raise SystemExit(f"API did not become healthy at {url}")


def split_outputs(stdout: str) -> dict:
    outputs: dict = {}
    current = None
    for line in stdout.splitlines():
        m = MARKER_RE.fullmatch(line)
        if m:
            current = m.group(1)
            outputs[current] = []
        elif current is not None:
            outputs[current].append(line)
    return outputs


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--doc", default=str(REPO / "docs" / "QUICKSTART.md"))
    parser.add_argument("--base-url", default=DOC_ADDRESS)
    parser.add_argument(
        "--start-api",
        action="store_true",
        help="start uvicorn from backend/ on --base-url's port",
    )
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")

    blocks = parse(Path(args.doc).read_text())
    if not blocks:
        raise SystemExit("No bash blocks found")
    timeout_cmd = shutil.which("timeout") or shutil.which("gtimeout")
    if any(b.run_for for b in blocks) and not timeout_cmd:
        raise SystemExit(
            "Needs GNU 'timeout' (on macOS: brew install coreutils, which provides gtimeout)"
        )

    api = None
    if args.start_api:
        port = base_url.rsplit(":", 1)[-1]
        log = open(Path(tempfile.gettempdir()) / "heliox-doc-test-api.log", "w")
        api = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", port],
            cwd=REPO / "backend",
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    workdir = Path(tempfile.mkdtemp(prefix="heliox-doc-test-"))
    try:
        wait_for(base_url + "/health")
        os.symlink(REPO / "agent", workdir / "agent")
        # The doc writes backend/.env: give it a scratch copy, never the developer's own file
        (workdir / "backend").mkdir()
        shutil.copy(
            REPO / "backend" / ".env.example", workdir / "backend" / ".env.example"
        )
        result = subprocess.run(
            ["bash", "-c", build_script(blocks, base_url, timeout_cmd)],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=900,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        if api is not None:
            api.terminate()
            api.wait(timeout=10)

    outputs = split_outputs(result.stdout)
    failures = []
    if result.returncode != 0:
        started = [k for k in outputs if k != "end"]
        last = started[-1] if started else "?"
        block = next((b for b in blocks if str(b.number) == last), None)
        where = (
            f"block {last} (line {block.line}, '{block.heading}')"
            if block
            else f"block {last}"
        )
        failures.append(
            f"A command failed (exit {result.returncode}) in {where}.\n"
            f"stdout:\n{chr(10).join(outputs.get(last, []))[-1500:]}\nstderr:\n{result.stderr[-1500:]}"
        )
    for b in blocks:
        ran = str(b.number) in outputs and not b.skip
        status = f"skipped ({b.skip})" if b.skip else ("ran" if ran else "did not run")
        print(f"[{b.number}] line {b.line} '{b.heading}': {status}")
        if not ran:
            if not b.skip and result.returncode == 0:
                failures.append(
                    f"Block {b.number} (line {b.line}, '{b.heading}') never ran"
                )
            continue
        text = "\n".join(outputs[str(b.number)])
        for want in b.expected:
            if want not in text:
                failures.append(
                    f"Block {b.number} (line {b.line}, '{b.heading}') output lacks {want!r}. Got:\n{text[-1500:]}"
                )
    if failures:
        print("\nFAILED\n\n" + "\n\n".join(failures))
        return 1
    ran = sum(1 for b in blocks if not b.skip)
    print(
        f"\nOK: {ran} blocks ran, {sum(len(b.expected) for b in blocks if not b.skip)} expected outputs matched"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
