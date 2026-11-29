#!/usr/bin/env python3
"""Render every ```mermaid block in every Markdown file once; exit 1 if any fails."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BLOCK = re.compile(r"^```mermaid\n(.*?)^```", re.S | re.M)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mmdc", default="mmdc")
    ap.add_argument("--puppeteer", default=None)
    args = ap.parse_args()
    failures = total = 0
    with tempfile.TemporaryDirectory() as tmp:
        for md in sorted(ROOT.rglob("*.md")):
            if "node_modules" in md.parts:
                continue
            for i, block in enumerate(BLOCK.findall(md.read_text(encoding="utf-8"))):
                total += 1
                src = Path(tmp) / f"{md.stem}_{i}.mmd"
                src.write_text(block, encoding="utf-8")
                cmd = [args.mmdc, "-q", "-i", str(src), "-o", str(src.with_suffix(".svg"))]
                if args.puppeteer:
                    cmd += ["-p", args.puppeteer]
                result = subprocess.run(cmd, capture_output=True, text=True)
                status = "OK  " if result.returncode == 0 else "FAIL"
                failures += result.returncode != 0
                print(f"{status} {md.relative_to(ROOT)} block {i}")
                if result.returncode:
                    print(result.stderr[-800:])
    print(f"{total} diagrams, {failures} failed")
    return 1 if failures or total == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
