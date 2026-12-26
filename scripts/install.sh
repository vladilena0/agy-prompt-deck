#!/usr/bin/env bash
set -euo pipefail

# 将 agy-prompt-deck 安装/更新到 Antigravity 全局插件目录，绝不覆盖用户 ${PLUGIN_DATA} 中的自定义数据
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET_DIR="${AGY_PLUGIN_DIR:-$HOME/.gemini/config/plugins/prompt-deck}"

mkdir -p "$TARGET_DIR"/{assets,data,scripts,tests}
cp "$REPO_DIR/plugin.json" "$REPO_DIR/mcp_config.json" "$REPO_DIR/hooks.json" "$TARGET_DIR/"
cp "$REPO_DIR/assets/logo.svg" "$TARGET_DIR/assets/"
cp "$REPO_DIR/data/builtin_prompts.json" "$TARGET_DIR/data/"
cp "$REPO_DIR/scripts/"{engine,hook_stop,hook_pre_invocation,copy_prediction,picker_gui,server}.py "$TARGET_DIR/scripts/"
cp "$REPO_DIR/scripts/panel.html" "$TARGET_DIR/scripts/"
cp "$REPO_DIR/tests/test_engine.py" "$TARGET_DIR/tests/"
chmod +x "$TARGET_DIR/scripts/"*.py

echo "Installed agy-prompt-deck -> $TARGET_DIR"
echo "User data preserved under ~/.gemini/antigravity/plugin_data/prompt-deck/"
