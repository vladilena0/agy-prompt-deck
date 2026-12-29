#!/usr/bin/env python3
"""prompt-deck 双引擎核心模块（纯标准库，零外部依赖，零 LLM Token 消耗）。

- 引擎 A（Stop Hook）：读取 transcript.jsonl 尾部（仅最近 CHECKPOINT 之后），按 3 级优先级
  从封闭的内置专业口令库中预测 0~2 条最契合当前转折点的下一句，附带触发理由与冷却去重。
- 引擎 B（PreInvocation Hook，仅 invocationNum==0）：本地中文大白话意图匹配，清晰请求或闲聊
  零干预放行，高置信命中时自动向模型附着 1~2 句专业工程约束并向用户展示 1 行透明提示。
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BUILTIN_PATH = ROOT / "data" / "builtin_prompts.json"

TAIL_READ_BYTES = 512 * 1024  # 仅读取尾部 512 KB，保证大日志下仍 < 15ms
COMPACT_TOKEN_THRESHOLD = 140_000
COMPACT_TURN_THRESHOLD = 18
COMPACT_COOLDOWN_TURNS = 8
DEFAULT_COOLDOWN_TURNS = 3
VIBE_COOLDOWN_TURNS = 2
MAX_TRACKED_CONVERSATIONS = 50

CODE_EXTS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".rs", ".go", ".java", ".kt", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".sh", ".bash", ".zsh", ".fish", ".html", ".css", ".scss",
    ".vue", ".svelte", ".json", ".toml", ".yaml", ".yml", ".sql", ".kdl",
}

DEFAULT_SETTINGS = {
    "predictEnabled": True,
    "vibeEnhanceEnabled": True,
}

SLOT_RE = re.compile(r"\{\{[^}]+\}\}|<这里[^>]+>")
USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
BLOCKQUOTE_LINE_RE = re.compile(r"(?m)^\s*>.*$")
QUOTE_TAG_RE = re.compile(r"@\[[^\]]+\]")
URL_RE = re.compile(r"https?://\S+")
VIBE_SELF_ECHO_CUES = ("已自动对齐", "[prompt-deck")

# 纠错/不满/未生效信号（避免与普通概念问答混淆）
CORRECTION_CUES = (
    "不对", "还是抖", "还是不行", "还是没", "没生效", "没变化", "没有变化",
    "报错", "失败", "闪退", "崩溃", "越改越", "问题出在", "为啥没", "为什么还是",
    "怎么又", "依然", "still fail", "still broken", "not working", "regression",
)
STILL_BROKEN_CUES = (
    "还是不行", "还是没", "还是抖", "还是报错", "又报错", "又失败",
    "依然不行", "依然报错", "没生效", "越改越", "still fail", "still broken",
)
NEW_TASK_ACTION_CUES = (
    "重构", "实现", "开发", "做一个", "设计一个", "架构", "新增功能",
    "改造", "迁移", "重写", "搭建", "写一个", "帮我做",
)
DESIGN_CUES = (
    "界面", "页面", "主题", "样式", "排版", "配色", "风格", "原型",
    "设计", "ui", "ux", "layout", "theme", "design", "壁纸", "前端",
)

# 口令去重特征：如果用户本轮刚显式提过某条口令的核心意图，不再重复推荐同一条
PROMPT_DEDUP_CUES: dict[str, tuple[str, ...]] = {
    "shift-left": ("左移", "shift left", "pre-commit"),
    "learn-shift-left": ("/learn", "左移瘦身"),
    "attack-premise": ("反攻前提", "溯因", "前提假设"),
    "repro-first": ("先复现", "workaround"),
    "prove-it": ("真实产物", "拿出证据", "证明它能用"),
    "blackbox-test": ("黑盒", "零上下文", "空白子会话", "invoke_subagent"),
    "blast-radius": ("爆炸半径", "波及范围"),
    "compact-focus": ("/compact", "压缩上下文"),
    "no-prose-audit": ("/no-prose", "去散文", "瘦身审计"),
    "restate": ("复述", "最小改动集合"),
    "data-shape-first": ("数据结构与状态", "命名数据结构"),
    "interrogate": ("严格评审", "实测过的问题"),
    "reverse-design": ("design.md", "反推"),
}

# 引擎 B：中文大白话 -> 专业工程约束（高置信度规则表，按优先级顺序命中首条）
VIBE_RULES: tuple[dict[str, Any], ...] = (
    {
        "id": "shift-left",
        "title": "把检查左移",
        "any_groups": [
            ("以后别再", "防止再犯", "防复发", "别让我人工查", "加个检查拦住",
             "加个自动检查", "下次提前拦", "以后自动查", "别再犯同样"),
        ],
        "skip_if": ("shift left", "左移", "pre-commit", "/prompt-and-rules"),
        "system": (
            "[prompt-deck 意图对齐·左移] 优先将本次检查写成最小可运行的测试/校验脚本/钩子，"
            "并用真实反例测 FAIL、正例测 PASS；能机械拦住的不要只留重复 Markdown 散文。"
        ),
        "badge": "> ⚡ 已自动对齐「**把检查左移**」纪律（优先落最小自动检查 + 反例 FAIL / 正例 PASS，可在快捷口令面板关闭）",
    },
    {
        "id": "attack-premise",
        "title": "反攻前提假设",
        "all_groups": [
            ("还是不行", "还是没", "改了几次", "两次都没", "改了两次", "修两次",
             "越改越", "一直没好", "还是抖", "又失败", "连修"),
            ("查", "假设", "前提", "原因", "是不是", "怎么", "为什么", "停一下"),
        ],
        "skip_if": ("反攻前提", "溯因"),
        "system": (
            "[prompt-deck 意图对齐·反攻前提] 暂停继续打补丁：先列出至今共同默认的所有前提假设，"
            "逐条用实测证据核查哪条前提本身不成立，再决定最小修法。"
        ),
        "badge": "> ⚡ 已自动对齐「**反攻前提假设**」纪律（暂停打补丁，先列出并实测验证默认前提，可在快捷口令面板关闭）",
    },
    {
        "id": "prove-it",
        "title": "实证验收",
        "any_groups": [
            ("别光说", "别口头", "真的能用吗", "跑给我看", "拿出证据",
             "证明一下", "确认真好了", "别只说改好了", "拿证据"),
        ],
        "skip_if": ("真实产物", "证明它真的能用"),
        "system": (
            "[prompt-deck 意图对齐·实证验收] 禁止以「改好了/编译过了」代理交差；"
            "必须运行真实命令或核查真实产物并贴出可验证的运行证据。"
        ),
        "badge": "> ⚡ 已自动对齐「**实证验收**」纪律（须附真实产物/运行证据，拒收口头结论，可在快捷口令面板关闭）",
    },
    {
        "id": "repro-first",
        "title": "先复现再修根因",
        "all_groups": [
            ("修一下", "修这个", "帮我修", "报错", "闪退", "崩溃", "bug", "故障"),
            ("别乱改", "别猜", "找根因", "先看原因", "不要敷衍", "别打补丁", "治本"),
        ],
        "skip_if": ("先复现", "workaround"),
        "system": (
            "[prompt-deck 意图对齐·先复现再修] 必须先稳定复现问题再定位根因做最小改动，"
            "禁止用 workaround 注释掩盖；收尾给出修复前 FAIL 与修复后 PASS 的真实输出。"
        ),
        "badge": "> ⚡ 已自动对齐「**先复现再修根因**」纪律（禁猜改与 workaround，须附前后实测，可在快捷口令面板关闭）",
    },
    {
        "id": "data-shape-first",
        "title": "先对齐范围与数据形状",
        "all_groups": [
            ("先别写代码", "先别动手", "先聊聊", "先设计", "先理清", "先对齐"),
            ("结构", "方案", "怎么改", "数据", "状态", "范围", "思路"),
        ],
        "skip_if": ("最小改动集合", "数据结构与状态"),
        "system": (
            "[prompt-deck 意图对齐·先对齐范围与数据形状] 动手前先用几行复述目标、最小改动文件集合，"
            "以及核心数据结构与状态流转，待用户确认后再写实现。"
        ),
        "badge": "> ⚡ 已自动对齐「**先复述范围与数据形状**」纪律（确认后再写代码，可在快捷口令面板关闭）",
    },
    {
        "id": "no-prose-audit",
        "title": "No-Prose 规则瘦身",
        "all_groups": [
            ("agents.md", "skill.md", "规则", "提示词", "skill"),
            ("瘦身", "太长", "精简", "去水", "审计", "清理冗余"),
        ],
        "skip_if": ("/no-prose", "/prompt-and-rules", "去散文审计"),
        "system": (
            "[prompt-deck 意图对齐·No-Prose 瘦身] 遵循 /prompt-and-rules：能机械检查的优先转代码并删旧散文，"
            "删除复述代码/常识的废话，保证 SKILL.md 正文 < 24 KB（大内容拆 references/）。"
        ),
        "badge": "> ⚡ 已自动对齐「**No-Prose 瘦身**」纪律（优先左移转代码、控 24 KB 上限，可在快捷口令面板关闭）",
    },
    {
        "id": "blackbox-test",
        "title": "零上下文黑盒实测",
        "any_groups": [
            ("带着答案", "对话污染", "上下文污染", "黑盒测", "空白会话测", "零上下文测"),
        ],
        "skip_if": ("invoke_subagent", "零上下文黑盒实测"),
        "exclude_if": ("什么意思", "是什么", "怎么触发", "插件里"),
        "system": (
            "[prompt-deck 意图对齐·零上下文黑盒实测] 禁止在已被历史讨论污染的当前会话自测；"
            "请使用 invoke_subagent(TypeName=\"self\") 拉起空白子会话，仅传入原始输入做冷启动实测并原样返回结果。"
        ),
        "badge": "> ⚡ 已自动对齐「**零上下文黑盒实测**」纪律（拉空白子会话防带着答案答题，可在快捷口令面板关闭）",
    },
    {
        "id": "arena",
        "title": "多方案竞技择优",
        "all_groups": [
            ("两三个方案", "几个方案", "多种方案", "多套方案", "不同方案", "不同思路", "别的思路", "其他方案", "多出几版"),
            ("对比", "比一下", "比一比", "评分", "挑", "选", "择优", "优缺点", "权衡"),
        ],
        "skip_if": ("多方案竞技", "截然不同的方案"),
        "system": (
            "[prompt-deck 意图对齐·多方案竞技择优] 先独立提出 2~3 种结构差异明显的方案，"
            "按简单度、稳定性与改动成本逐项对比评分，选出最优底座并只嫁接落选方案的 1~2 处亮点。"
        ),
        "badge": "> ⚡ 已自动对齐「**多方案竞技择优**」纪律（先出 2~3 套差异方案评分择优，可在快捷口令面板关闭）",
    },
    {
        "id": "how-why",
        "title": "先查现状与历史",
        "all_groups": [
            ("先别改", "先摸底", "先搞清楚", "先弄明白", "改之前", "动之前", "先查清楚", "先查一下"),
            ("怎么跑", "怎么工作", "怎么流转", "为啥这样写", "为什么这样写", "当初为啥", "当初为什么", "git 历史", "git历史", "原来怎么"),
        ],
        "skip_if": ("先查怎么跑", "翻 git 历史"),
        "system": (
            "[prompt-deck 意图对齐·先查现状与历史] 保持只读，先厘清现有调用链与运行机制，"
            "必要时翻查 git 历史确认原有防坑意图，完全弄清前不要修改代码。"
        ),
        "badge": "> ⚡ 已自动对齐「**先查现状与历史**」纪律（先只读摸清运行机制与历史意图再动代码，可在快捷口令面板关闭）",
    },
    {
        "id": "blast-radius",
        "title": "波及范围核查",
        "all_groups": [
            ("会影响", "波及", "影响哪些", "影响多少", "动这个会", "改这个会", "连带影响", "会不会弄坏", "会不会影响"),
            ("代码", "文件", "调用", "别的地方", "其他模块", "接口", "组件", "测试", "查一下", "看看"),
        ],
        "skip_if": ("爆炸半径", "波及范围"),
        "system": (
            "[prompt-deck 意图对齐·波及范围核查] 不要只靠关键字猜调用方；"
            "列出直接与间接依赖面，挑出最高风险路径并运行真实测试证明未被破坏。"
        ),
        "badge": "> ⚡ 已自动对齐「**波及范围核查**」纪律（核查真实调用方并用运行结果证明未破坏，可在快捷口令面板关闭）",
    },
    {
        "id": "laziness",
        "title": "极简改动",
        "any_groups": [
            ("别过度设计", "不要过度设计", "能删别加", "别加新文件", "别加抽象层"),
        ],
        "all_groups": [
            ("别搞太复杂", "不要太复杂", "尽量少改", "能删就删", "越简单越好"),
            ("代码", "重构", "实现", "逻辑", "架构", "函数", "模块"),
        ],
        "skip_if": ("极简改动", "偏向极简删除"),
        "system": (
            "[prompt-deck 意图对齐·极简改动] 偏向删除与最小必要改动："
            "能删代码解决的不要加新文件，能少一层抽象就不要过度设计，避免顺手重构无关代码。"
        ),
        "badge": "> ⚡ 已自动对齐「**极简改动**」纪律（能删别加、拒过度设计、最小必要修改，可在快捷口令面板关闭）",
    },
    {
        "id": "sharpen-reframe",
        "title": "术语重述与拔高",
        "all_groups": [
            ("说不太清", "有点模糊", "表述不清", "不够专业", "帮我理顺", "帮我拔高", "重新定义", "换专业的话"),
            ("专业", "术语", "需求", "问题", "思路", "第一性原理", "精确", "界定"),
        ],
        "skip_if": ("专家术语重述", "第一性原理与专业术语"),
        "system": (
            "[prompt-deck 意图对齐·术语重述与拔高] 先不急着写代码："
            "用该领域精确的第一性原理与工程术语重新界定需求，指出模糊描述掩盖的关键维度或更优解法。"
        ),
        "badge": "> ⚡ 已自动对齐「**专家术语重述**」纪律（先用专业术语与第一性原理界定需求，可在快捷口令面板关闭）",
    },
    {
        "id": "unslop-ui",
        "title": "UI 去 AI 味",
        "all_groups": [
            ("去ai味", "去 ai 味", "去模板", "太ai了", "像ai做的", "ai味太重", "别像ai", "去塑料感", "塑料感"),
            ("页面", "界面", "前端", "ui", "看板", "后台", "dashboard", "卡片", "排版", "样式", "配色", "视觉", "设计"),
        ],
        "skip_if": ("60/30/10", "蓝紫赛博渐变", "去 ai 味设计约束"),
        "exclude_if": ("怎么触发", "这是啥", "什么意思", "插件", "笔记", "手册", "文章", "推文", "视频", "重合"),
        "system": (
            "[prompt-deck 意图对齐·UI 去 AI 味] 严禁蓝紫霓虹渐变、无意义发光/重投影与裸露数据库原始 ID；"
            "遵循 60/30/10 配色、充足留白与 8px 网格，标题克制，次级指标优先用轻量微可视化或状态胶囊。"
        ),
        "badge": "> ⚡ 已自动对齐「**UI 去 AI 味**」纪律（60/30/10 配色、禁赛博渐变与裸露原始 ID，可在快捷口令面板关闭）",
    },
    {
        "id": "unslop",
        "title": "文案去 AI 味",
        "any_groups": [
            ("别写废话", "说人话", "别吹", "别套话", "别客套"),
        ],
        "all_groups": [
            ("去ai味", "去 ai 味", "太ai了", "像机器写的", "洗稿"),
            ("这段", "改写", "润色", "重写", "精简", "文案", "总结", "回复", "报告", "pr", "readme", "文档", "说明", "帮我改", "洗一下"),
        ],
        "skip_if": ("去 AI 味：", "去ai味：", "夸张形容词", "只保留具体机制"),
        "exclude_if": ("怎么触发", "这是啥", "什么意思", "插件", "笔记", "手册", "文章", "重合"),
        "system": (
            "[prompt-deck 意图对齐·文案去 AI 味] 删掉夸张形容词、客套话与「显著/大幅」等模糊词，"
            "只保留具体机制、实测数据、步骤与关键结论。"
        ),
        "badge": "> ⚡ 已自动对齐「**文案去 AI 味**」纪律（只留机制、实测数据与结论，可在快捷口令面板关闭）",
    },
)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_data_dir(explicit: Path | None = None) -> Path:
    if explicit:
        return explicit
    env = os.environ.get("PLUGIN_DATA", "").strip()
    if env:
        return Path(env)
    return ROOT / "data"


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def load_catalog(path: Path = BUILTIN_PATH) -> dict[str, dict[str, Any]]:
    raw = _read_json(path, {})
    return {
        p["id"]: p
        for p in raw.get("prompts", [])
        if isinstance(p, dict) and isinstance(p.get("id"), str)
    }


def load_settings(data_dir: Path) -> dict[str, bool]:
    raw = _read_json(data_dir / "settings.json", {})
    if not isinstance(raw, dict):
        raw = {}
    return {
        "predictEnabled": bool(raw.get("predictEnabled", DEFAULT_SETTINGS["predictEnabled"])),
        "vibeEnhanceEnabled": bool(raw.get("vibeEnhanceEnabled", DEFAULT_SETTINGS["vibeEnhanceEnabled"])),
    }


def save_settings(data_dir: Path, patch: dict[str, Any]) -> dict[str, bool]:
    cur = load_settings(data_dir)
    for k in DEFAULT_SETTINGS:
        if k in patch:
            cur[k] = bool(patch[k])
    _atomic_write_json(data_dir / "settings.json", cur)
    return cur


def load_predictions(data_dir: Path) -> dict[str, Any]:
    raw = _read_json(data_dir / "predictions.json", {})
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        return {"updatedAt": "", "conversationId": "", "items": []}
    return raw


def clear_predictions(data_dir: Path, conversation_id: str = "") -> dict[str, Any]:
    cur = load_predictions(data_dir)
    if conversation_id or cur.get("conversationId"):
        cid = conversation_id or str(cur.get("conversationId", ""))
        turn_idx = int(cur.get("turnIndex", -1) or -1)
        state = _load_state(data_dir)
        cstate = state["conversations"].setdefault(cid, {})
        cstate["dismissedAtTurn"] = turn_idx
        _save_state(data_dir, state)
    empty = {
        "updatedAt": now_iso(),
        "conversationId": cur.get("conversationId", ""),
        "cwd": cur.get("cwd", ""),
        "turnIndex": cur.get("turnIndex", 0),
        "contextTokens": cur.get("contextTokens", 0),
        "items": [],
    }
    _atomic_write_json(data_dir / "predictions.json", empty)
    return empty


def _load_state(data_dir: Path) -> dict[str, Any]:
    raw = _read_json(data_dir / "hook_state.json", {})
    if not isinstance(raw, dict) or not isinstance(raw.get("conversations"), dict):
        return {"conversations": {}}
    return raw


def _save_state(data_dir: Path, state: dict[str, Any]) -> None:
    convs = state.get("conversations", {})
    if len(convs) > MAX_TRACKED_CONVERSATIONS:
        keys = list(convs.keys())[-MAX_TRACKED_CONVERSATIONS:]
        state["conversations"] = {k: convs[k] for k in keys}
    _atomic_write_json(data_dir / "hook_state.json", state)


def _strip_user_request(raw: str) -> str:
    m = USER_REQ_RE.search(raw or "")
    return (m.group(1) if m else (raw or "")).strip()


def _unquote_arg(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    s = val.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded
        except json.JSONDecodeError:
            pass
    return s


def _read_tail_records(transcript_path: Path) -> list[dict[str, Any]]:
    if not transcript_path.exists():
        return []
    try:
        size = transcript_path.stat().st_size
        with transcript_path.open("rb") as fh:
            if size > TAIL_READ_BYTES:
                fh.seek(size - TAIL_READ_BYTES)
                chunk = fh.read()
                nl = chunk.find(b"\n")
                if nl != -1:
                    chunk = chunk[nl + 1 :]
            else:
                chunk = fh.read()
    except OSError:
        return []

    records: list[dict[str, Any]] = []
    for line in chunk.decode("utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                records.append(obj)
        except json.JSONDecodeError:
            continue
    return records


def _is_code_file(path_str: str) -> bool:
    p = Path(path_str)
    return p.suffix.lower() in CODE_EXTS


def _is_rules_or_skill_file(path_str: str) -> bool:
    norm = path_str.replace("\\", "/")
    name = Path(norm).name
    return name in ("AGENTS.md", "GEMINI.md", "SKILL.md") or "/rules/" in norm


def _is_prompt_artifact_file(path_str: str) -> bool:
    norm = path_str.replace("\\", "/")
    name = Path(norm).name
    return (
        _is_rules_or_skill_file(norm)
        or name in ("builtin_prompts.json", "hooks.json", "templates.md")
    )


def _has_any(text_lower: str, cues: tuple[str, ...]) -> bool:
    return any(c in text_lower for c in cues)


def extract_turn_signals(transcript_path: Path, fallback_last_user: str = "") -> dict[str, Any]:
    """解析 transcript.jsonl 最近一个 CHECKPOINT 之后的结构化信号。"""
    records = _read_tail_records(transcript_path)
    if not records:
        return {"turns": [], "turnsSinceCheckpoint": 0, "contextTokens": 0}

    # 从最近一次 CHECKPOINT 之后截取，防止已压缩的旧会话触发误报
    cp_idx = -1
    for i, rec in enumerate(records):
        if rec.get("type") == "CHECKPOINT":
            cp_idx = i
    if cp_idx >= 0:
        records = records[cp_idx + 1 :]

    turns: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    latest_ctx_tokens = 0

    for rec in records:
        rtype = rec.get("type")
        source = rec.get("source")
        if rtype == "USER_INPUT" and source == "USER_EXPLICIT":
            text = _strip_user_request(str(rec.get("content", "")))
            current = {
                "userText": text,
                "hasMedia": bool(rec.get("media")),
                "editedFiles": [],
                "codeFiles": [],
                "rulesFiles": [],
                "promptArtifactFiles": [],
                "commandsRun": 0,
                "cmdFailed": 0,
                "cmdPassed": 0,
                "lastCmdExitCode": None,
                "endedWithFailure": False,
                "gitCommitOrPush": False,
            }
            turns.append(current)
            continue

        if current is None:
            continue

        if rtype == "PLANNER_RESPONSE":
            in_tok = int(rec.get("input_tokens") or 0)
            cache_tok = int(rec.get("cache_read_tokens") or 0)
            if in_tok + cache_tok > 0:
                latest_ctx_tokens = in_tok + cache_tok
            for tc in rec.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                tname = str(tc.get("name") or "")
                args = tc.get("args") or {}
                if tname in ("edit_file", "write_file"):
                    fpath = _unquote_arg(args.get("Path"))
                    if fpath:
                        current["editedFiles"].append(fpath)
                        if _is_code_file(fpath):
                            current["codeFiles"].append(fpath)
                        if _is_rules_or_skill_file(fpath):
                            current["rulesFiles"].append(fpath)
                        if _is_prompt_artifact_file(fpath):
                            current["promptArtifactFiles"].append(fpath)
                elif tname == "run_command":
                    current["commandsRun"] += 1
                    cmdline = _unquote_arg(args.get("CommandLine")).lower()
                    if "git commit" in cmdline or "git push" in cmdline:
                        current["gitCommitOrPush"] = True
        elif rtype == "GENERIC" and "exit_code" in rec:
            try:
                code = int(rec["exit_code"])
                current["lastCmdExitCode"] = code
                current["endedWithFailure"] = (code != 0)
                if code == 0:
                    current["cmdPassed"] += 1
                else:
                    current["cmdFailed"] += 1
            except (TypeError, ValueError):
                pass

    if not turns and fallback_last_user:
        turns.append({
            "userText": fallback_last_user.strip(),
            "hasMedia": False,
            "editedFiles": [],
            "codeFiles": [],
            "rulesFiles": [],
            "promptArtifactFiles": [],
            "commandsRun": 0,
            "cmdFailed": 0,
            "cmdPassed": 0,
            "lastCmdExitCode": None,
            "endedWithFailure": False,
            "gitCommitOrPush": False,
        })

    return {
        "turns": turns,
        "turnsSinceCheckpoint": len(turns),
        "contextTokens": latest_ctx_tokens,
    }


def _make_item(catalog: dict[str, dict[str, Any]], pid: str, tier: int, reason: str) -> dict[str, Any] | None:
    entry = catalog.get(pid)
    if not entry:
        return None
    text = str(entry.get("text", ""))
    return {
        "id": pid,
        "tier": tier,
        "title": str(entry.get("title", pid)),
        "reason": reason,
        "text": text,
        "hasSlot": bool(SLOT_RE.search(text)),
    }


def _user_already_invoked(pid: str, user_text_lower: str) -> bool:
    cues = PROMPT_DEDUP_CUES.get(pid, ())
    return any(c in user_text_lower for c in cues)


def run_stop_prediction(
    payload: dict[str, Any],
    *,
    data_dir: Path,
    catalog: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """引擎 A：根据刚结束的对话上下文生成 0~2 条情境预测，并原子落盘。"""
    settings = load_settings(data_dir)
    cid = str(payload.get("conversationId") or "")
    cwd = str(payload.get("cwd") or "")
    tpath_str = str(payload.get("transcriptPath") or "")
    last_user = str(payload.get("lastUserInput") or "")

    if not settings["predictEnabled"]:
        res = {
            "updatedAt": now_iso(),
            "conversationId": cid,
            "cwd": cwd,
            "turnIndex": 0,
            "contextTokens": 0,
            "items": [],
        }
        _atomic_write_json(data_dir / "predictions.json", res)
        return res

    cat = catalog if catalog is not None else load_catalog()
    signals = extract_turn_signals(Path(tpath_str), fallback_last_user=last_user) if tpath_str else {
        "turns": [],
        "turnsSinceCheckpoint": 0,
        "contextTokens": 0,
    }
    turns = signals["turns"]
    turn_idx = signals["turnsSinceCheckpoint"]
    ctx_tokens = signals["contextTokens"]

    state = _load_state(data_dir)
    cstate = state["conversations"].setdefault(cid or "_default", {})
    cooldowns: dict[str, int] = cstate.setdefault("predictedCooldown", {})

    candidates: list[tuple[int, str, str]] = []  # (tier, prompt_id, reason)

    if turns:
        last = turns[-1]
        prev = turns[-2] if len(turns) >= 2 else None
        last_lower = last["userText"].lower()
        prev_lower = prev["userText"].lower() if prev else ""

        last_corr = _has_any(last_lower, CORRECTION_CUES)
        last_still_broken = _has_any(last_lower, STILL_BROKEN_CUES)
        prev_still_broken = _has_any(prev_lower, STILL_BROKEN_CUES) if prev else False

        # --- Tier 0：高置信度工程转折点 ---
        # A1：连续两轮以失败收尾 / 仍未消除报错 -> 反攻前提假设（TDD 先红后绿不误报）
        two_fail_streak = (
            (last["endedWithFailure"] and prev is not None and (prev["endedWithFailure"] or prev_still_broken))
            or (last_still_broken and prev_still_broken)
            or (last["endedWithFailure"] and last["cmdFailed"] >= 2 and bool(last["codeFiles"]))
        )
        if two_fail_streak:
            candidates.append((0, "attack-premise", "检测到连续受挫或命令仍失败，建议停下打补丁先核查默认前提"))
            candidates.append((0, "repro-first", "先锁死最小复现路径再定位根因"))

        # A2：用户纠错后完成修改且以成功收尾 -> 左移 + /learn
        elif last_corr and last["editedFiles"] and not last["endedWithFailure"]:
            candidates.append((0, "shift-left", "刚修完一次纠错，趁上下文最热把检查左移成脚本或测试防复发"))
            candidates.append((0, "learn-shift-left", "顺手用 /learn 复盘归层，避免下次再踩同一坑"))

        # A3：修改了业务/脚本代码但本轮零验证命令 -> 实证验收
        if last["codeFiles"] and last["commandsRun"] == 0:
            candidates.append((0, "prove-it", f"本轮修改了 {len(set(last['codeFiles']))} 个代码文件但未跑验证命令，建议先拿实证"))
            if len(set(last["codeFiles"])) >= 2:
                candidates.append((1, "blast-radius", "改动涉及多个代码文件，建议实测波及范围"))

        # A5：刚修改了 AGENTS.md / SKILL.md / rules/ / 提示词产物 -> 冷启动黑盒实测 + 去散文审计
        if last["rulesFiles"]:
            candidates.append((0, "blackbox-test", "刚修改了规则或技能文件，建议拉零上下文空白子会话做黑盒实测防污染"))
            candidates.append((0, "no-prose-audit", "顺手做一次 No-Prose 瘦身与 24 KB 预算核对"))
        elif last["promptArtifactFiles"]:
            candidates.append((0, "blackbox-test", "刚更新了提示词模板或 Hook 产物，建议用零上下文黑盒实测验证冷启动效果"))

        # A4：上下文真实 Token 或轮次越过退化阈值 -> 聚焦压缩
        if ctx_tokens >= COMPACT_TOKEN_THRESHOLD or turn_idx >= COMPACT_TURN_THRESHOLD:
            tok_k = f"{ctx_tokens // 1000}k tokens" if ctx_tokens else f"{turn_idx} 轮"
            candidates.append((0, "compact-focus", f"当前上下文已达 {tok_k}，压缩中间试错日志可防长对话性能下滑"))

        # --- Tier 1：克制的场景辅助（仅当 Tier 0 不足 2 条时补充）---
        if not last["editedFiles"] and turn_idx <= 2 and len(last["userText"]) >= 45 and _has_any(last_lower, NEW_TASK_ACTION_CUES):
            candidates.append((1, "restate", "复杂需求开局尚未写代码，先对齐最小改动集合可少返工"))
            candidates.append((1, "data-shape-first", "先命名核心数据结构与状态流转再写分支"))

        if last["hasMedia"] and _has_any(last_lower, DESIGN_CUES) and not last["codeFiles"]:
            candidates.append((1, "reverse-design", "已附设计参考图，先反推 DESIGN.md 比直接写页面更稳"))
            candidates.append((1, "html-compare", "先出 2~3 版风格差异原型并排挑选"))

        if len(set(last["codeFiles"])) >= 3 and last["cmdPassed"] > 0 and not last["endedWithFailure"]:
            candidates.append((1, "interrogate", f"本轮改动 {len(set(last['codeFiles']))} 个代码文件且校验通过，适合提交前严格实测评审"))

    # 去重、过滤冷却期与用户本轮已显式使用的口令，最多保留 2 条
    selected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    last_user_lower = (turns[-1]["userText"] if turns else last_user).lower()

    for tier, pid, reason in sorted(candidates, key=lambda x: x[0]):
        if pid in seen_ids:
            continue
        if _user_already_invoked(pid, last_user_lower):
            continue
        prev_turn = cooldowns.get(pid)
        cd = COMPACT_COOLDOWN_TURNS if pid == "compact-focus" else DEFAULT_COOLDOWN_TURNS
        # attack-premise 连续报错时允许即时提醒，否则遵守冷却期
        if prev_turn is not None and pid != "attack-premise" and (turn_idx - prev_turn) < cd:
            continue
        item = _make_item(cat, pid, tier, reason)
        if item:
            selected.append(item)
            seen_ids.add(pid)
        if len(selected) >= 2:
            break

    # 仅在确实产出推荐且处于新轮次时更新冷却计数
    for item in selected:
        cooldowns[item["id"]] = turn_idx
    cstate["lastPredictedTurn"] = turn_idx
    _save_state(data_dir, state)

    result = {
        "updatedAt": now_iso(),
        "conversationId": cid,
        "cwd": cwd,
        "turnIndex": turn_idx,
        "contextTokens": ctx_tokens,
        "items": selected,
    }
    _atomic_write_json(data_dir / "predictions.json", result)
    return result


def _sanitize_vibe_text(user_text: str) -> str:
    """剥离代码块、行内代码、引用块、@[Quote] 标记与 URL，避免粘贴内容误触发意图对齐。"""
    s = FENCED_CODE_RE.sub(" ", user_text or "")
    s = BLOCKQUOTE_LINE_RE.sub(" ", s)
    s = INLINE_CODE_RE.sub(" ", s)
    s = QUOTE_TAG_RE.sub(" ", s)
    s = URL_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def match_vibe_rule(user_text: str) -> dict[str, Any] | None:
    """引擎 B 核心词法路由器：去噪后高精度匹配，零误伤引用、代码块与日常闲聊。"""
    raw = (user_text or "").strip()
    if not raw or raw.startswith("/") or raw.startswith("!"):
        return None
    raw_low = raw.lower()
    if any(cue in raw_low for cue in VIBE_SELF_ECHO_CUES):
        return None

    clean = _sanitize_vibe_text(raw)
    if len(clean) < 8:
        return None
    clean_low = clean.lower()

    for rule in VIBE_RULES:
        if any(s.lower() in raw_low for s in rule.get("skip_if", ())):
            continue
        if any(e.lower() in clean_low for e in rule.get("exclude_if", ())):
            continue
        any_groups = rule.get("any_groups")
        all_groups = rule.get("all_groups")
        matched_any = bool(any_groups) and any(any(tok in clean_low for tok in grp) for grp in any_groups)
        matched_all = bool(all_groups) and all(any(tok in clean_low for tok in grp) for grp in all_groups)
        if matched_any or matched_all:
            return rule
    return None


def run_pre_invocation_nudge(payload: dict[str, Any], *, data_dir: Path) -> dict[str, Any]:
    """引擎 B：仅在 invocationNum == 0 时将中文大白话静默对齐到专业工程纪律（带同规则冷却）。"""
    try:
        inv_num = int(payload.get("invocationNum", 0))
    except (TypeError, ValueError):
        inv_num = 0
    if inv_num != 0:
        return {}

    settings = load_settings(data_dir)
    if not settings["vibeEnhanceEnabled"]:
        return {}

    user_text = str(payload.get("lastUserInput") or "").strip()
    rule = match_vibe_rule(user_text)

    cid = str(payload.get("conversationId") or "").strip()
    if cid:
        state = _load_state(data_dir)
        convs = state.get("conversations", {})
        existing = convs.get(cid)
        has_cooldown = isinstance(existing, dict) and bool(existing.get("vibeCooldown"))
        # 无历史冷却且本轮未命中时不落盘，避免普通闲聊产生磁盘写入
        if rule is None and not has_cooldown:
            return {}
        cstate = convs.setdefault(cid, {})
        vibe_turn = int(cstate.get("vibeTurn", 0) or 0) + 1
        cstate["vibeTurn"] = vibe_turn
        vibe_cd: dict[str, int] = cstate.setdefault("vibeCooldown", {})
        if rule is None:
            _save_state(data_dir, state)
            return {}
        rid = str(rule["id"])
        prev_turn = vibe_cd.get(rid)
        if prev_turn is not None and (vibe_turn - prev_turn) < VIBE_COOLDOWN_TURNS:
            _save_state(data_dir, state)
            return {}
        vibe_cd[rid] = vibe_turn
        _save_state(data_dir, state)
    elif not rule:
        return {}

    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": rule["system"],
                    "metadata": {
                        "user_markdown": rule["badge"],
                    },
                }
            }
        ],
        "terminationBehavior": "",
    }
