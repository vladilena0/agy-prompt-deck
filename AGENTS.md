# Workspace Guardrails

- **提交前必过发布门禁**：运行 `python3 scripts/check_release_gate.py`（`.git/hooks/pre-commit` 已自动绑定），禁止使用 `--no-verify` 绕过。
- **Hook 与服务端零依赖低延迟红线**：`scripts/server.py`、`engine.py` 与 Hook 脚本必须保持纯 Python 3 标准库、单次执行 `< 50ms`、严格 fail-open；`Stop` 恒返 `{"decision": "stop"}`，`PreInvocation` 仅在 `invocationNum == 0` 触发。
- **隐私数据边界**：个人索引、私有路径与私有口令一律写入 `${PLUGIN_DATA}`（`custom_links.json` / `custom_prompts.json`），严禁写回 `data/builtin_prompts.json`。
