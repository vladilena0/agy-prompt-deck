#!/usr/bin/env python3
"""Antigravity PreInvocation Hook entrypoint for prompt-deck Engine B (vibe -> precision router).

Runs only on invocationNum == 0; fails open to {} on any error.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine  # noqa: E402


def main() -> int:
    out: dict = {}
    try:
        raw = sys.stdin.read().strip()
        payload = json.loads(raw) if raw else {}
        if isinstance(payload, dict):
            out = engine.run_pre_invocation_nudge(payload, data_dir=engine.resolve_data_dir())
    except Exception:
        out = {}
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
