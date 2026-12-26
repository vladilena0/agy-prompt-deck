#!/usr/bin/env python3
"""agy-prompt-deck 发布与提交前机械门禁（Shift-Left Release Gate）。

校验项：
1. 隐私与路径泄露扫描（拦截 /home/<user>、/Users/<user>、C:\\Users\\、邮箱、常见密钥前缀、缓存文件）；
2. 核心 JSON 配置合法性与口令 ID 唯一性校验；
3. 全量单元测试（tests/test_engine.py）；
4. 面板内嵌 JS 语法检查（node --check，可用时）与 GTK4 CSS 检查（gi 可用时）；
5. server.py MCP stdio JSON-RPC 冒烟检查。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 仅检查文本源文件，跳过 .git 目录
SKIP_DIRS = {".git", "__pycache__", ".venv"}
TEXT_EXTS = {
    ".py", ".json", ".md", ".html", ".css", ".js", ".kdl", ".sh", ".svg", ".txt", ".yml", ".yaml",
}

FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Linux 私有家目录路径", re.compile(r"/home/[A-Za-z0-9._-]+")),
    ("macOS 私有家目录路径", re.compile(r"/Users/[A-Za-z0-9._-]+")),
    ("Windows 私有家目录路径", re.compile(r"C:\\\\Users\\\\[A-Za-z0-9._-]+|C:\\Users\\[A-Za-z0-9._-]+")),
    ("疑似 API Key / Token", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9]{20,})\b")),
    ("疑似邮箱地址", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
)


def iter_repo_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for p in root.rglob("*"):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.is_file():
            files.append(p)
    return sorted(files)


def check_privacy_and_artifacts(root: Path) -> list[str]:
    errs: list[str] = []
    for p in root.rglob("*"):
        if ".git" in p.parts:
            continue
        if p.name == "__pycache__" or p.suffix == ".pyc":
            errs.append(f"禁止提交 Python 缓存文件：{p.relative_to(root)}（请删除并确保 .gitignore 忽略）")
            continue
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        # 放行门禁脚本自身中的正则定义行与 LICENSE/示例中的占位注释
        if rel == "scripts/check_release_gate.py":
            continue
        if p.suffix.lower() not in TEXT_EXTS and p.name not in ("LICENSE", ".gitignore"):
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pat in FORBIDDEN_PATTERNS:
                m = pat.search(line)
                if m:
                    errs.append(
                        f"{rel}:{lineno} 命中「{label}」({m.group(0)}) —— "
                        "请改用 $HOME / ~/ / ${PLUGIN_DATA} 或迁入本机 custom_links.json"
                    )
    return errs


def check_json_and_schemas(root: Path) -> list[str]:
    errs: list[str] = []
    json_files = (
        "plugin.json",
        "mcp_config.json",
        "hooks.json",
        "data/builtin_prompts.json",
        "examples/custom_links.example.json",
    )
    loaded: dict[str, object] = {}
    for rel in json_files:
        p = root / rel
        if not p.exists():
            errs.append(f"缺少必备文件：{rel}")
            continue
        try:
            loaded[rel] = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errs.append(f"{rel} JSON 语法错误：{exc}")

    bp = loaded.get("data/builtin_prompts.json")
    if isinstance(bp, dict):
        prompts = bp.get("prompts")
        if not isinstance(prompts, list) or not prompts:
            errs.append("data/builtin_prompts.json 缺少非空 prompts 数组")
        else:
            seen: set[str] = set()
            for item in prompts:
                pid = item.get("id") if isinstance(item, dict) else None
                if not isinstance(pid, str) or not pid.strip():
                    errs.append("builtin_prompts.json 存在缺少 id 的条目")
                elif pid in seen:
                    errs.append(f"builtin_prompts.json 存在重复口令 id：{pid}")
                else:
                    seen.add(pid)
                text = item.get("text", "") if isinstance(item, dict) else ""
                if len(text) > 2000:
                    errs.append(f"口令 {pid} 长度超过 2000 字符上限")
        if bp.get("links"):
            errs.append("开源版 data/builtin_prompts.json 的 links 应为空数组 []（个人索引放 ${PLUGIN_DATA}/custom_links.json）")

    hk = loaded.get("hooks.json")
    if isinstance(hk, dict):
        if not hk:
            errs.append("hooks.json 不能为空对象")
        for hname, cfg in hk.items():
            if not isinstance(cfg, dict) or ("Stop" not in cfg and "PreInvocation" not in cfg):
                errs.append(f"hooks.json 条目 {hname} 缺少 Stop / PreInvocation 配置")

    return errs


def check_runtime_and_tests(root: Path) -> list[str]:
    errs: list[str] = []

    # 1. 全量单元测试
    t_res = subprocess.run(
        [sys.executable, "-B", str(root / "tests" / "test_engine.py")],
        cwd=str(root),
        text=True,
        capture_output=True,
    )
    if t_res.returncode != 0:
        errs.append(f"tests/test_engine.py 失败：\n{t_res.stdout}\n{t_res.stderr}")

    # 2. panel.html 内嵌 JS 检查
    if shutil.which("node"):
        html_p = root / "scripts" / "panel.html"
        m = re.search(r"<script>\n(.*?)\n</script>", html_p.read_text(encoding="utf-8"), re.S)
        if not m:
            errs.append("scripts/panel.html 缺少 <script> 块")
        else:
            n_res = subprocess.run(["node", "--check"], input=m.group(1), text=True, capture_output=True)
            if n_res.returncode != 0:
                errs.append(f"scripts/panel.html JS 语法错误：{n_res.stderr}")

    # 3. GTK4 CSS 检查（仅当宿主机安装 PyGObject 时校验）
    gi_probe = subprocess.run(
        [sys.executable, "-c", "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')"],
        capture_output=True,
    )
    if gi_probe.returncode == 0:
        c_res = subprocess.run(
            [sys.executable, "-B", str(root / "scripts" / "picker_gui.py"), "--check-css"],
            cwd=str(root),
            text=True,
            capture_output=True,
        )
        if c_res.returncode != 0:
            errs.append(f"scripts/picker_gui.py CSS 检查失败：{c_res.stderr}")

    # 4. server.py MCP stdio 冒烟检查
    with tempfile.TemporaryDirectory() as td:
        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_deck", "arguments": {}}}),
        ]) + "\n"
        s_res = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(root / "scripts" / "server.py"), "--data-dir", td],
            input=reqs,
            text=True,
            capture_output=True,
        )
        if s_res.returncode != 0:
            errs.append(f"scripts/server.py 冒烟失败：{s_res.stderr}")
        else:
            lines = [json.loads(l) for l in s_res.stdout.strip().splitlines() if l.strip()]
            if len(lines) != 3:
                errs.append(f"scripts/server.py 响应条数异常：{len(lines)}")
            else:
                tools = lines[1]["result"]["tools"]
                model_vis = [t["name"] for t in tools if (t.get("_meta") or {}).get("ui", {}).get("visibility") != ["app"]]
                if model_vis != ["open_prompt_deck"]:
                    errs.append(f"server.py 暴露给模型的工具超出单工具预算：{model_vis}")

    return errs


def main() -> int:
    root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT
    errors: list[str] = []
    errors.extend(check_privacy_and_artifacts(root))
    errors.extend(check_json_and_schemas(root))
    errors.extend(check_runtime_and_tests(root))

    if errors:
        print("RELEASE GATE FAILED:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    print(f"RELEASE GATE PASS: {root.name} (privacy=0 leaks, schemas=OK, tests=OK, mcp=OK)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
