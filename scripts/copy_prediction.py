#!/usr/bin/env python3
"""Niri 3a 零依赖快捷键脚本：将最新的情境预测口令复制到 Wayland 剪贴板并弹桌面通知。

同时扫描 Antigravity App 与 CLI 两个 plugin_data 目录，自动选用最近更新的 predictions.json。
默认复制第 1 条（--index 1），支持 --index 2 复制备选（若仅有 1 条则自动回退第 1 条）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_CANDIDATE_DIRS = (
    Path.home() / ".gemini/antigravity/plugin_data/prompt-deck",
    Path.home() / ".gemini/antigravity-cli/plugin_data/prompt-deck",
)


def find_latest_predictions(dirs: tuple[Path, ...]) -> dict[str, Any]:
    candidates: list[tuple[float, dict[str, Any]]] = []
    for d in dirs:
        p = d / "predictions.json"
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                candidates.append((p.stat().st_mtime, data))
        except (OSError, json.JSONDecodeError):
            continue
    if not candidates:
        return {"items": []}
    # 优先选最近更新且有推荐条目的文件；若全部为空则返回最新文件
    non_empty = [c for c in candidates if c[1].get("items")]
    chosen = max(non_empty or candidates, key=lambda x: x[0])
    return chosen[1]


def notify(title: str, body: str) -> None:
    if not shutil.which("notify-send"):
        return
    subprocess.run(
        ["notify-send", "-t", "2600", "-a", "快捷口令面板", title, body],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def copy_wayland(text: str) -> bool:
    if not shutil.which("wl-copy"):
        return False
    # wl-copy 需在后台持有所复制内容，不阻塞脚本退出；直接写 stdin 即可返回
    proc = subprocess.run(["wl-copy"], input=text.encode("utf-8"), check=False)
    return proc.returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Copy latest Antigravity predicted prompt via wl-copy")
    parser.add_argument("--index", type=int, default=1, help="1-based prediction index (default: 1)")
    parser.add_argument("--data-dir", type=Path, default=None, help="Explicit plugin_data dir (for testing)")
    parser.add_argument("--dry-run", action="store_true", help="Print chosen JSON without touching clipboard")
    args = parser.parse_args()

    dirs = (args.data_dir,) if args.data_dir else DEFAULT_CANDIDATE_DIRS
    preds = find_latest_predictions(dirs)
    items = preds.get("items") or []

    if not items:
        if args.dry_run:
            print(json.dumps({"copied": False, "reason": "empty"}, ensure_ascii=False))
        else:
            notify("暂无情境预测", "当前对话未命中需介入的工程信号，可直接打字或打开侧栏面板。")
        return 0

    idx = max(0, min(args.index - 1, len(items) - 1))
    item = items[idx]
    text = str(item.get("text", "")).strip()
    title = str(item.get("title", "预测口令"))
    reason = str(item.get("reason", ""))

    if args.dry_run:
        print(json.dumps({"copied": True, "index": idx + 1, "id": item.get("id"), "title": title, "text": text}, ensure_ascii=False))
        return 0

    if copy_wayland(text):
        slot_tip = "（含占位符，粘贴后请替换）" if item.get("hasSlot") else "（直接 Ctrl+V 粘贴）"
        notify(f"🎯 已复制：{title}", f"{reason}\n{slot_tip}")
        return 0

    notify("复制失败", "未检测到 wl-copy，请在侧栏面板直接点击复制。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
