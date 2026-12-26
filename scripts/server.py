#!/usr/bin/env python3
"""Antigravity MCP App server for the Chinese prompt-deck side pane & sidebar panel.

Design goals:
- Pure Python stdlib (zero external dependencies, instant startup).
- Only one model-visible tool (`open_prompt_deck`) to keep global context bloat near zero.
- App-only tools manage custom prompts, Engine A/B toggle settings, and contextual predictions.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
import engine  # noqa: E402

ROOT = SCRIPTS_DIR.parent
APP_URI = "ui://prompt-deck/panel.html"
MIME = "text/html;profile=mcp-app"
MAX_TEXT_LEN = 2000
MAX_SHORT_LEN = 80
MAX_CUSTOM_PROMPTS = 200

DATA_DIR = ROOT / "data"


def tool_def(
    name: str,
    description: str,
    props: dict[str, Any] | None = None,
    required: tuple[str, ...] = (),
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    schema = {
        "type": "object",
        "properties": props or {},
        "required": list(required),
        "additionalProperties": False,
    }
    entry: dict[str, Any] = {
        "name": name,
        "description": description,
        "inputSchema": schema,
    }
    if meta:
        entry["_meta"] = meta
    return entry


PANEL_META = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "快捷口令面板"},
            {"type": "global", "title": "快捷口令"},
        ]
    },
}
APP_ONLY = {"ui": {"visibility": ["app"]}}
STR = {"type": "string"}
BOOL = {"type": "boolean"}

TOOLS = [
    tool_def(
        "open_prompt_deck",
        "打开中文快捷口令与本地配方索引面板（支持情境自动预测下一句、一键发送/微调/复制常用口令、管理自定义口令、快捷打开本地索引文件）。",
        meta=PANEL_META,
    ),
    tool_def("get_deck", "读取内置与自定义口令、当前情境预测、开关设置以及本地索引", meta=APP_ONLY),
    tool_def(
        "save_prompt",
        "新增一条自定义中文快捷口令",
        props={"title": STR, "hint": STR, "category": STR, "text": STR},
        required=("title", "text"),
        meta=APP_ONLY,
    ),
    tool_def(
        "delete_prompt",
        "删除一条用户自定义口令",
        props={"id": STR},
        required=("id",),
        meta=APP_ONLY,
    ),
    tool_def(
        "update_settings",
        "更新情境预测与大白话自动升维开关",
        props={"predictEnabled": BOOL, "vibeEnhanceEnabled": BOOL},
        meta=APP_ONLY,
    ),
    tool_def(
        "dismiss_predictions",
        "暂时清空当前顶部情境预测条",
        meta=APP_ONLY,
    ),
]


def custom_file() -> Path:
    return DATA_DIR / "custom_prompts.json"


def custom_links_file() -> Path:
    return DATA_DIR / "custom_links.json"


def load_builtin() -> dict[str, Any]:
    path = ROOT / "data" / "builtin_prompts.json"
    return json.loads(path.read_text(encoding="utf-8"))


def load_custom() -> list[dict[str, Any]]:
    path = custom_file()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict)]
    except (OSError, json.JSONDecodeError):
        pass
    return []


def load_custom_links() -> list[dict[str, Any]]:
    """读取用户自配置的本地索引（支持 ~/ 与 $HOME 展开，缺省或畸形 JSON 安全降级为空）。"""
    path = custom_links_file()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        raw_path = str(item.get("path") or "").strip()
        if not title or not raw_path:
            continue
        resolved = os.path.expandvars(os.path.expanduser(raw_path))
        out.append({
            "group": str(item.get("group") or "我的索引").strip() or "我的索引",
            "title": title,
            "path": resolved,
            "desc": str(item.get("desc") or "").strip(),
        })
    return out


def merge_links(builtin_links: list[dict[str, Any]], custom_links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for item in builtin_links + custom_links:
        if not isinstance(item, dict):
            continue
        p = str(item.get("path") or "").strip()
        if not p or p in seen:
            continue
        seen.add(p)
        merged.append(item)
    return merged


def write_custom(items: list[dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = custom_file()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def invoke(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "open_prompt_deck":
        return {"message": "已打开快捷口令面板（顶部自动置顶情境预测，支持一键发送、微调填槽或复制中文口令）。"}

    if name == "get_deck":
        builtin = load_builtin()
        custom = load_custom()
        prompts = [
            {**p, "custom": False} for p in builtin.get("prompts", [])
        ] + [
            {**p, "custom": True} for p in custom
        ]
        return {
            "prompts": prompts,
            "links": merge_links(builtin.get("links", []), load_custom_links()),
            "customLinksPath": str(custom_links_file()),
            "predictions": engine.load_predictions(DATA_DIR),
            "settings": engine.load_settings(DATA_DIR),
        }

    if name == "save_prompt":
        title = str(args.get("title", "")).strip()
        text = str(args.get("text", "")).strip()
        hint = str(args.get("hint", "")).strip()
        category = str(args.get("category", "我的自定义")).strip() or "我的自定义"
        if not title or not text:
            raise ValueError("标题和口令内容不能为空")
        if len(title) > MAX_SHORT_LEN or len(hint) > MAX_SHORT_LEN or len(category) > 30:
            raise ValueError("标题/说明/分类过长")
        if len(text) > MAX_TEXT_LEN:
            raise ValueError(f"口令内容不能超过 {MAX_TEXT_LEN} 字")
        items = load_custom()
        if len(items) >= MAX_CUSTOM_PROMPTS:
            raise ValueError(f"自定义口令已达上限（{MAX_CUSTOM_PROMPTS} 条）")
        entry = {
            "id": f"custom-{uuid.uuid4().hex[:10]}",
            "category": category,
            "title": title,
            "hint": hint or "自定义口令",
            "text": text,
        }
        items.insert(0, entry)
        write_custom(items)
        return {"saved": True, "item": {**entry, "custom": True}}

    if name == "delete_prompt":
        target_id = str(args.get("id", "")).strip()
        if not target_id.startswith("custom-"):
            raise ValueError("只能删除自定义口令（内置口令受保护）")
        items = load_custom()
        remaining = [x for x in items if x.get("id") != target_id]
        if len(remaining) == len(items):
            raise ValueError("未找到该自定义口令")
        write_custom(remaining)
        return {"deleted": True, "id": target_id}

    if name == "update_settings":
        updated = engine.save_settings(DATA_DIR, args)
        if not updated["predictEnabled"]:
            engine.clear_predictions(DATA_DIR)
        return {"settings": updated, "predictions": engine.load_predictions(DATA_DIR)}

    if name == "dismiss_predictions":
        return {"predictions": engine.clear_predictions(DATA_DIR)}

    raise ValueError(f"未知工具：{name}")


def dispatch(req: dict[str, Any]) -> dict[str, Any]:
    method = req.get("method", "")
    params = req.get("params") or {}

    if method == "initialize":
        supported = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
        ver = params.get("protocolVersion")
        return {
            "protocolVersion": ver if ver in supported else supported[0],
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": "prompt-deck", "version": "1.2.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "resources/list":
        return {"resources": [{"uri": APP_URI, "name": "快捷口令面板", "mimeType": MIME}]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read" and params.get("uri") == APP_URI:
        html = (ROOT / "scripts" / "panel.html").read_text(encoding="utf-8")
        return {
            "contents": [
                {
                    "uri": APP_URI,
                    "mimeType": MIME,
                    "text": html,
                    "_meta": {"ui": {"prefersBorder": False}},
                }
            ]
        }
    if method == "tools/call":
        try:
            data = invoke(params.get("name", ""), params.get("arguments") or {})
            summary = data.get("message") or json.dumps(data, ensure_ascii=False)
            return {
                "content": [{"type": "text", "text": summary}],
                "structuredContent": data,
            }
        except Exception as exc:
            return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
    raise KeyError(method)


def main() -> int:
    global DATA_DIR
    parser = argparse.ArgumentParser(description="prompt-deck MCP App server")
    parser.add_argument("--data-dir", type=Path, default=None)
    args, _ = parser.parse_known_args()
    if args.data_dir:
        DATA_DIR = args.data_dir

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req: dict[str, Any] = {}
        try:
            req = json.loads(line)
            if "id" not in req:
                continue
            reply = {"result": dispatch(req)}
        except KeyError as exc:
            reply = {"error": {"code": -32601, "message": f"Method not found: {exc}"}}
        except Exception as exc:
            reply = {"error": {"code": -32603, "message": str(exc)}}
        sys.stdout.write(
            json.dumps({"jsonrpc": "2.0", "id": req.get("id"), **reply}, ensure_ascii=False)
            + "\n"
        )
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
