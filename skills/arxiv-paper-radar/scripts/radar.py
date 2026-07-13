#!/usr/bin/env python3
from __future__ import annotations

import os
from pathlib import Path
import sys


def main() -> None:
    plugin_root = Path(__file__).resolve().parents[3]
    entrypoint = plugin_root / "arxiv_watcher.py"
    if not entrypoint.exists():
        raise SystemExit(f"arXiv Watcher entrypoint not found: {entrypoint}")
    os.execv(sys.executable, [sys.executable, str(entrypoint), *sys.argv[1:]])


if __name__ == "__main__":
    main()
