#!/usr/bin/env python3
"""Antigravity Stop Hook entrypoint for prompt-deck Engine A (zero-token context predictor).

Always returns {"decision": "stop"} so it never blocks or loops the agent.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine  # noqa: E402


def main() -> int:
    try:
        raw = sys.stdin.read().strip()
        payload = json.loads(raw) if raw else {}
        if isinstance(payload, dict):
            engine.run_stop_prediction(payload, data_dir=engine.resolve_data_dir())
    except Exception:
        # 严格 fail-open：绝不干扰宿主结束流程
        pass
    sys.stdout.write(json.dumps({"decision": "stop"}, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
