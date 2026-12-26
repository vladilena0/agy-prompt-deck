# agy-prompt-deck

[English](#english) | [简体中文](#简体中文)

---

<a id="english"></a>

## English

A zero-bloat **Google Antigravity** plugin combining a side-pane **MCP App**, a **zero-token dual-engine hook system**, and an optional native **GTK4 + Libadwaita Wayland floating picker** — designed so you never have to memorize engineering prompt jargon or dig through long prompt lists.

### Highlights

- **Zero Context Bloat**: Exposes only **1** model-visible MCP tool (`open_prompt_deck`); all panel actions (`get_deck`, `save_prompt`, `delete_prompt`, `update_settings`, `dismiss_predictions`) are `app`-only.
- **Engine A — Zero-Token Contextual Next-Prompt Predictor (`Stop` Hook)**:
  - Parses only the tail of Antigravity's local `transcript.jsonl` (since the latest `CHECKPOINT`) in **< 25 ms** using pure Python stdlib — **0 extra LLM tokens, 0 hallucinated confirmations**.
  - Surfaces **0–2** high-signal next prompts from a curated closed catalog of **29** engineering prompts (e.g., *Shift Left* after a bug fix, *Attack the Premise* after 2 consecutive failures, *Prove It* when code changed with 0 verification runs, *Cold-Start Black-Box Test* after editing `SKILL.md`/`AGENTS.md`, *Focused `/compact`* when real `input_tokens + cache_read_tokens` crosses threshold) with per-conversation cooldowns and quiet-by-default behavior on ordinary Q&A.
- **Engine B — Plain-Language Vibe-to-Precision Alignment (`PreInvocation` Hook)**:
  - Runs strictly on `invocationNum == 0`, passes clear/ordinary chat through untouched, and silently attaches concise 1–2 line engineering constraints (plus a transparent 1-line inline user badge via `metadata.user_markdown`) when high-confidence Chinese natural-language engineering intent is detected.
  - Both engines have instant **on/off toggle pills** right inside the side pane.
- **In-Card Slot Filling & Tweaking**: Prompts containing `{{placeholders}}` automatically switch their primary button to **Fill & Send**, opening an inline editor with the placeholder highlighted so you never accidentally send raw templates.
- **User-Configurable Local Index (`custom_links.json`)**: Keeps personal paths completely outside the repo under `${PLUGIN_DATA}/custom_links.json` (supports `~/` and `$HOME` expansion) with one-click side-pane file opening.
- **Optional Native GTK4 Floating Picker (Linux Wayland / Niri)**: Press `Mod+/` to pop up a centered floating picker with pinned predictions, live preview, fuzzy search, `Ctrl+E` inline slot editing, and `Enter` to copy & return focus.

### Installation

```bash
git clone https://github.com/vladilena0/agy-prompt-deck.git
cd agy-prompt-deck
./scripts/install.sh
```

> Or copy the plugin directory directly to `~/.gemini/config/plugins/prompt-deck/`. Start a new Antigravity session (or reload plugins) and approve the plugin's two local Python hooks when prompted.

### Custom Local Links (`custom_links.json`)

Create `~/.gemini/antigravity/plugin_data/prompt-deck/custom_links.json` (and optionally `~/.gemini/antigravity-cli/plugin_data/prompt-deck/custom_links.json` for `agy` CLI) following [examples/custom_links.example.json](examples/custom_links.example.json):

```json
[
  {
    "group": "Notes",
    "title": "Engineering Cheatsheet",
    "path": "$HOME/Notes/engineering-cheatsheet.md",
    "desc": "Supports both $HOME and ~/ path expansion"
  }
]
```

### Optional: Niri Wayland Floating Picker (`Mod+/`)

Requires `python3`, PyGObject (`Gtk 4.0` + `Adw 1`), and `wl-copy` (`notify-send` optional):

- Keybinds: see [examples/niri-keybinds.example.kdl](examples/niri-keybinds.example.kdl) (`Mod+/` toggles the GTK4 picker; `Mod+Shift+/` copies Prediction #1 directly).
- Floating window rule: see [examples/niri-rules.example.kdl](examples/niri-rules.example.kdl).

### Verification

```bash
python3 scripts/check_release_gate.py
```

---

<a id="简体中文"></a>

## 简体中文

面向 **Google Antigravity** 的零膨胀中文快捷口令插件，集成了 **侧栏 MCP App**、**零 Token 双引擎 Hook 架构** 与可选的 **Linux Wayland 原生 GTK4 浮窗选择器**——让你不用死记专业提示词术语，也不用每次在长列表里翻找。

### 核心特性

- **零上下文膨胀**：仅向模型暴露 **1** 个工具（`open_prompt_deck`），其余面板读写与开关全部为 `app` 私有工具，不挤占系统工具上下文。
- **引擎 A · 事后情境预测（`Stop` Hook，0 Token）**：
  - 纯 Python 标准库 `< 25 ms` 读取本地 `transcript.jsonl` 尾部（仅最近一次 `CHECKPOINT` 之后），**不调用额外大模型、绝不烧额度、零幻觉**。
  - 仅在明确工程转折点从内置 **29** 条高信噪比口令中推荐 **0~2 条**（例如：纠错修复后推「把检查左移」、连败 2 轮推「反攻前提假设」、改代码未跑验证推「拿真实证据证明」、改完 `SKILL.md`/`AGENTS.md` 推「零上下文黑盒实测」、真实上下文用量过阈值推「聚焦 `/compact`」）；普通问答彻底静默，自带冷却去重。
- **引擎 B · 事前大白话自动升维（`PreInvocation` Hook）**：
  - 严格守门 `invocationNum == 0`，闲聊与清晰指令 0 干预直通；当用自然中文表达高置信工程意图时（如「修好加个检查拦住」「改了两次还是不行查查前提」「别光说改好了拿证据」），自动附着 1~2 句专业工程纪律，并在对话流通过 `metadata.user_markdown` 透明亮出 1 行灰字说明。
  - 侧栏顶部内置 **「情境预测 / 大白话升维」** 两颗胶囊开关，随时一键启停。
- **卡片内微调与占位符防误发**：含 `{{占位符}}` 的模板卡片主按钮自动切换为「填槽并发送」，先展开编辑框并高亮占位符，防止把未填模板误发进对话。
- **自配置本地索引（`custom_links.json`）**：所有私人笔记与资料路径严格隔离在 `${PLUGIN_DATA}/custom_links.json`（支持 `~/` 与 `$HOME` 展开），侧栏支持一键在辅助窗格打开文件。
- **可选 Niri Wayland 原生 GTK4 浮窗选择器（`Mod+/`）**：按 `Mod+/` 弹出居中浮窗查看置顶预测理由、实时预览正文、多词搜索、`Ctrl+E` 原地填槽，`Enter` 复制并立即关窗将焦点还给输入框（直接 `Ctrl+V` 粘贴）。

### 安装方式

```bash
git clone https://github.com/vladilena0/agy-prompt-deck.git
cd agy-prompt-deck
./scripts/install.sh
```

> 安装脚本会把插件文件同步至 `~/.gemini/config/plugins/prompt-deck/`，且**绝不覆盖**你在 `${PLUGIN_DATA}` 中保存的自定义口令、索引和设置。新开会话（或在插件页重新加载）并放行本地 Python Hook 即可自动生效。

### 自配置本地索引（`custom_links.json`）

在 `~/.gemini/antigravity/plugin_data/prompt-deck/custom_links.json`（如需在 `agy` CLI 共享，同步一份到 `~/.gemini/antigravity-cli/plugin_data/prompt-deck/custom_links.json`）中写入 JSON 数组，格式参考 [examples/custom_links.example.json](examples/custom_links.example.json)：

```json
[
  {
    "group": "个人笔记",
    "title": "工程速查手册",
    "path": "$HOME/Notes/engineering-cheatsheet.md",
    "desc": "支持 $HOME 与 ~/ 自动展开"
  }
]
```

### 可选：配置 Niri 浮窗快捷键（`Mod+/`）

需本机具备 `python3`、PyGObject（`Gtk 4.0` + `Adw 1`）与 `wl-copy`（`notify-send` 可选）：

- 键位示例：[examples/niri-keybinds.example.kdl](examples/niri-keybinds.example.kdl)（`Mod+/` 呼出/关闭浮窗选择器，`Mod+Shift+/` 极速直拷第 1 条预测）。
- 浮窗规则：[examples/niri-rules.example.kdl](examples/niri-rules.example.kdl)。

### 本地校验与门禁

```bash
python3 scripts/check_release_gate.py
```

## License

[MIT](LICENSE)
