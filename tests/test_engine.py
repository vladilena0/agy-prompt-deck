#!/usr/bin/env python3
"""Unit tests for prompt-deck dual engine (Engine A Stop predictor + Engine B PreInvocation vibe router)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import engine  # noqa: E402
import picker_gui  # noqa: E402
import server  # noqa: E402


def _write_jsonl(path: Path, records: list[dict]) -> Path:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    return path


def _user(idx: int, text: str, media: list | None = None) -> dict:
    rec = {
        "step_index": idx,
        "source": "USER_EXPLICIT",
        "type": "USER_INPUT",
        "status": "DONE",
        "content": f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nnow\n</ADDITIONAL_METADATA>",
    }
    if media:
        rec["media"] = media
    return rec


def _planner(
    idx: int,
    tools: list[dict] | None = None,
    in_tok: int = 2000,
    cache_tok: int = 10000,
) -> dict:
    return {
        "step_index": idx,
        "source": "MODEL",
        "type": "PLANNER_RESPONSE",
        "status": "DONE",
        "input_tokens": in_tok,
        "cache_read_tokens": cache_tok,
        "output_tokens": 400,
        "tool_calls": tools or [],
    }


def _cmd_result(idx: int, exit_code: int = 0) -> dict:
    return {
        "step_index": idx,
        "source": "MODEL",
        "type": "GENERIC",
        "status": "DONE",
        "exit_code": exit_code,
        "content": f"Command exited with code {exit_code}.",
    }


class TestEngineAStopPredictor(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "plugin_data"
        self.data_dir.mkdir()
        self.catalog = engine.load_catalog(ROOT / "data" / "builtin_prompts.json")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ordinary_qa_stays_silent(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "t.jsonl",
            [
                _user(0, "什么是 TCP 三次握手？"),
                _planner(1),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-qa", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertEqual(res["items"], [])

    def test_correction_then_verified_fix_triggers_shift_left(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "t.jsonl",
            [
                _user(0, "帮我生成动态壁纸"),
                _planner(1, [{"name": "write_file", "args": {"Path": '"/tmp/build.py"'}}]),
                _user(2, "新制作出来的视频还是有抖动，查一下什么情况，问题出在你这边"),
                _planner(3, [{"name": "edit_file", "args": {"Path": '"/tmp/build.py"'}}]),
                _planner(4, [{"name": "run_command", "args": {"CommandLine": '"pytest"'}}]),
                _cmd_result(5, exit_code=0),
                _planner(6),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-fix", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        ids = [x["id"] for x in res["items"]]
        self.assertIn("shift-left", ids)
        self.assertLessEqual(len(ids), 2)
        self.assertTrue(all(x["reason"] for x in res["items"]))

    def test_two_consecutive_failures_triggers_attack_premise(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "t.jsonl",
            [
                _user(0, "修复这个构建失败"),
                _planner(1, [{"name": "edit_file", "args": {"Path": '"/tmp/app.py"'}}]),
                _planner(2, [{"name": "run_command", "args": {"CommandLine": '"pytest"'}}]),
                _cmd_result(3, exit_code=1),
                _user(4, "还是报错没生效，再看看"),
                _planner(5, [{"name": "edit_file", "args": {"Path": '"/tmp/app.py"'}}]),
                _planner(6, [{"name": "run_command", "args": {"CommandLine": '"pytest"'}}]),
                _cmd_result(7, exit_code=1),
                _planner(8),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-fail2", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertEqual(res["items"][0]["id"], "attack-premise")

    def test_code_edit_without_verification_triggers_prove_it(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "t.jsonl",
            [
                _user(0, "把登录接口加上超时参数"),
                _planner(1, [{"name": "edit_file", "args": {"Path": '"/tmp/auth.py"'}}]),
                _planner(2),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-noverify", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        ids = [x["id"] for x in res["items"]]
        self.assertIn("prove-it", ids)

    def test_markdown_only_edit_does_not_false_trigger_prove_it(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "t.jsonl",
            [
                _user(0, "把今天的笔记整理一下"),
                _planner(1, [{"name": "write_file", "args": {"Path": '"/tmp/notes/today.md"'}}]),
                _planner(2),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-md", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        ids = [x["id"] for x in res["items"]]
        self.assertNotIn("prove-it", ids)

    def test_rules_file_edit_triggers_no_prose_audit(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "t.jsonl",
            [
                _user(0, "把这两条约定加进项目规则"),
                _planner(1, [{"name": "edit_file", "args": {"Path": '"/tmp/repo/AGENTS.md"'}}]),
                _planner(2),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-rules", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        ids = [x["id"] for x in res["items"]]
        self.assertIn("blackbox-test", ids)
        self.assertIn("no-prose-audit", ids)

    def test_prompt_artifact_edit_triggers_blackbox_test(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "t_prompt.jsonl",
            [
                _user(0, "更新一下内置口令"),
                _planner(1, [{"name": "edit_file", "args": {"Path": '"/tmp/data/builtin_prompts.json"'}}]),
                _planner(2, [{"name": "run_command", "args": {"CommandLine": '"pytest"'}}]),
                _cmd_result(3, exit_code=0),
                _planner(4),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-pa", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertIn("blackbox-test", [x["id"] for x in res["items"]])

    def test_high_context_tokens_triggers_compact_and_checkpoint_resets(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "t.jsonl",
            [
                _user(0, "继续分析"),
                _planner(1, in_tok=5000, cache_tok=155000),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-tok", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertEqual(res["contextTokens"], 160000)
        self.assertIn("compact-focus", [x["id"] for x in res["items"]])

        # After a CHECKPOINT with fresh low token count, compact should NOT trigger
        tf2 = _write_jsonl(
            Path(self.tmp.name) / "t2.jsonl",
            [
                _user(0, "很旧的消息"),
                _planner(1, in_tok=5000, cache_tok=250000),
                {"step_index": 2, "source": "SYSTEM", "type": "CHECKPOINT", "status": "DONE", "content": "compacted"},
                _user(3, "继续"),
                _planner(4, in_tok=4000, cache_tok=20000),
            ],
        )
        res2 = engine.run_stop_prediction(
            {"conversationId": "c-tok2", "transcriptPath": str(tf2), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertNotIn("compact-focus", [x["id"] for x in res2["items"]])

    def test_dedup_suppresses_already_used_prompt_and_cooldown(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "t.jsonl",
            [
                _user(0, "修好抖动并把检查左移（shift left）"),
                _planner(1, [{"name": "edit_file", "args": {"Path": '"/tmp/a.py"'}}]),
                _planner(2, [{"name": "run_command", "args": {"CommandLine": '"pytest"'}}]),
                _cmd_result(3, exit_code=0),
                _planner(4),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-dedup", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertNotIn("shift-left", [x["id"] for x in res["items"]])

    def test_image_design_turn_triggers_reverse_design(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "t.jsonl",
            [
                _user(0, "用这张图帮我重新设计首页界面风格", media=[{"mime_type": "image/png", "uri": "/tmp/a.png"}]),
                _planner(1),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-ui", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        ids = [x["id"] for x in res["items"]]
        self.assertIn("reverse-design", ids)

    def test_disabled_setting_clears_predictions(self) -> None:
        engine.save_settings(self.data_dir, {"predictEnabled": False, "vibeEnhanceEnabled": True})
        tf = _write_jsonl(
            Path(self.tmp.name) / "t.jsonl",
            [
                _user(0, "改下这个文件"),
                _planner(1, [{"name": "edit_file", "args": {"Path": '"/tmp/a.py"'}}]),
                _planner(2),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-off", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertEqual(res["items"], [])

    def test_malformed_transcript_fails_open(self) -> None:
        bad = Path(self.tmp.name) / "bad.jsonl"
        bad.write_text("{not valid json\n", encoding="utf-8")
        res = engine.run_stop_prediction(
            {"conversationId": "c-bad", "transcriptPath": str(bad), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertEqual(res["items"], [])

    def test_multi_turn_cooldown_prevents_nagging(self) -> None:
        records = [
            _user(0, "改一下 auth.py"),
            _planner(1, [{"name": "edit_file", "args": {"Path": '"/tmp/auth.py"'}}]),
        ]
        tf = _write_jsonl(Path(self.tmp.name) / "cool.jsonl", records)
        r1 = engine.run_stop_prediction(
            {"conversationId": "c-cool", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertIn("prove-it", [x["id"] for x in r1["items"]])

        # Next turn (turn 2, within 3-turn cooldown): prove-it should be suppressed
        records.extend([
            _user(2, "再改一下 auth.py"),
            _planner(3, [{"name": "edit_file", "args": {"Path": '"/tmp/auth.py"'}}]),
        ])
        _write_jsonl(tf, records)
        r2 = engine.run_stop_prediction(
            {"conversationId": "c-cool", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertNotIn("prove-it", [x["id"] for x in r2["items"]])

        # After 3 more turns (turn 4): cooldown expires and prove-it may trigger again
        records.extend([
            _user(4, "聊聊架构"), _planner(5),
            _user(6, "继续改 auth.py"),
            _planner(7, [{"name": "edit_file", "args": {"Path": '"/tmp/auth.py"'}}]),
        ])
        _write_jsonl(tf, records)
        r4 = engine.run_stop_prediction(
            {"conversationId": "c-cool", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertIn("prove-it", [x["id"] for x in r4["items"]])


    def test_tdd_red_then_green_does_not_false_trigger_attack_premise(self) -> None:
        tf = _write_jsonl(
            Path(self.tmp.name) / "tdd.jsonl",
            [
                _user(0, "看看脚本报错"),
                _planner(1, [{"name": "run_command", "args": {"CommandLine": '"python3 -c bad"'}}]),
                _cmd_result(2, exit_code=1),
                _user(3, "按 TDD 实现这个模块"),
                _planner(4, [{"name": "write_file", "args": {"Path": '"/tmp/test_m.py"'}}]),
                _planner(5, [{"name": "run_command", "args": {"CommandLine": '"pytest"'}}]),
                _cmd_result(6, exit_code=1),  # 正常 TDD 红灯
                _planner(7, [{"name": "write_file", "args": {"Path": '"/tmp/m.py"'}}]),
                _planner(8, [{"name": "run_command", "args": {"CommandLine": '"pytest"'}}]),
                _cmd_result(9, exit_code=0),  # 正常 TDD 绿灯收尾
                _planner(10),
            ],
        )
        res = engine.run_stop_prediction(
            {"conversationId": "c-tdd", "transcriptPath": str(tf), "cwd": "/tmp"},
            data_dir=self.data_dir,
            catalog=self.catalog,
        )
        self.assertNotIn("attack-premise", [x["id"] for x in res["items"]])


class TestEngineBPreInvocationVibeRouter(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "plugin_data"
        self.data_dir.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_skips_when_invocation_num_nonzero(self) -> None:
        out = engine.run_pre_invocation_nudge(
            {
                "conversationId": "c1",
                "invocationNum": 1,
                "lastUserInput": "修完加个检查拦住，以后别让我人工查了",
            },
            data_dir=self.data_dir,
        )
        self.assertEqual(out, {})

    def test_skips_short_or_slash_or_ordinary_chat(self) -> None:
        for text in ("AB3a", "可以", "/compact 保留结论", "帮我解释一下 Python GIL 是什么", "查看一下社区有无相关的项目"):
            out = engine.run_pre_invocation_nudge(
                {"conversationId": f"c-{hash(text)}", "invocationNum": 0, "lastUserInput": text},
                data_dir=self.data_dir,
            )
            self.assertEqual(out, {}, f"Should not trigger for: {text}")

    def test_matches_shift_left_vibe(self) -> None:
        out = engine.run_pre_invocation_nudge(
            {
                "conversationId": "c-vibe-sl",
                "invocationNum": 0,
                "lastUserInput": "这个问题修好以后加个自动检查拦住，以后别让我人工查了",
            },
            data_dir=self.data_dir,
        )
        self.assertIn("injectSteps", out)
        sm = out["injectSteps"][0]["systemMessage"]
        self.assertIn("左移", sm["systemMessage"])
        self.assertIn("user_markdown", sm["metadata"])
        self.assertEqual(out.get("terminationBehavior"), "")

    def test_matches_attack_premise_vibe(self) -> None:
        out = engine.run_pre_invocation_nudge(
            {
                "conversationId": "c-vibe-ap",
                "invocationNum": 0,
                "lastUserInput": "改了两次还是不行，先停一下查查是不是前面假设就错了",
            },
            data_dir=self.data_dir,
        )
        self.assertIn("injectSteps", out)
        self.assertIn("反攻前提", out["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_matches_prove_it_vibe(self) -> None:
        out = engine.run_pre_invocation_nudge(
            {
                "conversationId": "c-vibe-pi",
                "invocationNum": 0,
                "lastUserInput": "别光说改好了，真跑一遍拿出证据给我看",
            },
            data_dir=self.data_dir,
        )
        self.assertIn("injectSteps", out)
        self.assertIn("实证", out["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_matches_blackbox_test_vibe(self) -> None:
        out = engine.run_pre_invocation_nudge(
            {
                "conversationId": "c-vibe-bb",
                "invocationNum": 0,
                "lastUserInput": "当前对话污染了，别带着答案自测，黑盒测一下这个技能",
            },
            data_dir=self.data_dir,
        )
        self.assertIn("injectSteps", out)
        self.assertIn("黑盒", out["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_does_not_repeat_when_already_explicit_or_disabled(self) -> None:
        # Already explicitly uses shift-left prompt -> skip
        out1 = engine.run_pre_invocation_nudge(
            {
                "conversationId": "c-exp",
                "invocationNum": 0,
                "lastUserInput": "修好这个问题，并把这次检查左移（shift left）：优先写成最小的自动测试",
            },
            data_dir=self.data_dir,
        )
        self.assertEqual(out1, {})

        # Toggle disabled -> skip
        engine.save_settings(self.data_dir, {"predictEnabled": True, "vibeEnhanceEnabled": False})
        out2 = engine.run_pre_invocation_nudge(
            {
                "conversationId": "c-dis",
                "invocationNum": 0,
                "lastUserInput": "别光说改好了，真跑一遍拿出证据给我看",
            },
            data_dir=self.data_dir,
        )
        self.assertEqual(out2, {})


class TestPickerGuiData(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_predictions_pinned_first_and_deduplicated(self) -> None:
        (self.data_dir / "predictions.json").write_text(
            json.dumps({
                "updatedAt": "2026-12-26T15:00:00Z",
                "contextTokens": 180000,
                "items": [
                    {"id": "shift-left", "tier": 0, "title": "把检查左移", "reason": "刚修完纠错", "text": "shift-left text"},
                ],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        entries, meta = picker_gui.load_picker_entries(self.data_dir)
        self.assertEqual(meta["contextTokens"], 180000)
        self.assertTrue(entries[0]["isPred"])
        self.assertEqual(entries[0]["id"], "shift-left")
        # 严格去重：shift-left 只能出现一次，总数为 29 条通用内置口令
        ids = [e["id"] for e in entries]
        self.assertEqual(ids.count("shift-left"), 1)
        self.assertEqual(len(entries), 29)

    def test_multi_token_chinese_search(self) -> None:
        entries, _ = picker_gui.load_picker_entries(self.data_dir)
        hits = picker_gui.filter_entries(entries, "左移 散文")
        self.assertTrue(any(e["id"] == "shift-left" for e in hits))
        self.assertEqual(picker_gui.filter_entries(entries, "绝对不存在的词xyz"), [])


class TestCustomLinksSupport(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.old_data_dir = server.DATA_DIR
        server.DATA_DIR = Path(self.tmp.name)

    def tearDown(self) -> None:
        server.DATA_DIR = self.old_data_dir
        self.tmp.cleanup()

    def test_missing_or_corrupt_custom_links_degrades_safely(self) -> None:
        self.assertEqual(server.load_custom_links(), [])
        (server.DATA_DIR / "custom_links.json").write_text("{broken json", encoding="utf-8")
        self.assertEqual(server.load_custom_links(), [])
        (server.DATA_DIR / "custom_links.json").write_text('{"not":"a list"}', encoding="utf-8")
        self.assertEqual(server.load_custom_links(), [])

    def test_custom_links_expand_home_and_merge_dedup(self) -> None:
        (server.DATA_DIR / "custom_links.json").write_text(
            json.dumps([
                {"group": "笔记", "title": "工作台", "path": "$HOME/Notes/index.md", "desc": "常用入口"},
                {"group": "笔记", "title": "重复路径", "path": "~/Notes/index.md", "desc": "应被去重"},
                {"title": "缺路径无效项", "path": ""},
            ], ensure_ascii=False),
            encoding="utf-8",
        )
        res = server.invoke("get_deck", {})
        links = res["links"]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["path"], str(Path.home() / "Notes/index.md"))
        self.assertEqual(links[0]["title"], "工作台")
        self.assertTrue(res["customLinksPath"].endswith("custom_links.json"))


if __name__ == "__main__":
    unittest.main()
