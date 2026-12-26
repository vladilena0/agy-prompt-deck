#!/usr/bin/env python3
"""Antigravity 快捷口令原生 GTK4 + Libadwaita 浮窗选择器（零额外依赖）。

交互设计：
- 打开自动聚焦搜索框，顶部置顶「🎯 猜你下一句」1~2 条情境预测（带触发理由），下方接全部内置与自定义口令；
- ↑/↓（或 Ctrl+J/K）实时切换并在下方预览完整口令正文；
- Enter 复制当前选中口令到剪贴板并立刻关窗（焦点回到 Antigravity 输入框，Ctrl+V 粘贴）；
- Ctrl+E 切入下方可编辑预览框填槽微调，Ctrl+Enter 复制修改版并关窗；
- Ctrl+1 / Ctrl+2 一键直拷第 1 / 2 条；Esc 或再按一次 Mod+/ 立即关闭。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
import copy_prediction  # noqa: E402
import engine  # noqa: E402

ROOT = SCRIPTS_DIR.parent
APP_ID = "org.antigravity.prompt-deck-picker"

CSS = """
window.picker-win {
  border-radius: 14px;
}
.picker-root {
  padding: 12px;
}
.picker-search {
  min-height: 36px;
  font-size: 13.5px;
}
.picker-meta {
  font-size: 11px;
  opacity: 0.72;
}
.picker-list {
  background: transparent;
}
.picker-list row {
  border-radius: 8px;
  padding: 6px 10px;
  margin: 2px 0;
}
.picker-row-pred {
  background: alpha(@accent_bg_color, 0.14);
}
.picker-title {
  font-weight: 600;
  font-size: 13px;
}
.picker-sub {
  font-size: 11.5px;
  opacity: 0.74;
}
.picker-badge {
  font-size: 10.5px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: alpha(@window_fg_color, 0.08);
}
.picker-badge-pred {
  background: @accent_bg_color;
  color: @accent_fg_color;
}
.picker-preview-frame {
  border-radius: 10px;
  border: 1px solid alpha(@window_fg_color, 0.14);
  background: alpha(@window_fg_color, 0.04);
}
.picker-preview {
  padding: 8px 10px;
  font-size: 12.5px;
  background: transparent;
}
.picker-footer-tip {
  font-size: 11px;
  opacity: 0.68;
}
"""


def _load_custom_prompts(dirs: tuple[Path, ...]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for d in dirs:
        p = d / "custom_prompts.json"
        if not p.exists():
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict) and item.get("id") not in seen and item.get("text"):
                    seen.add(str(item["id"]))
                    out.append({**item, "custom": True})
    return out


def load_picker_entries(data_dir: Path | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """合并最新情境预测（置顶）+ 自定义口令 + 全部内置口令，按 ID 去重。"""
    dirs = (data_dir,) if data_dir else copy_prediction.DEFAULT_CANDIDATE_DIRS
    preds = copy_prediction.find_latest_predictions(dirs)
    pred_items = preds.get("items") or []

    builtin_raw = json.loads((ROOT / "data" / "builtin_prompts.json").read_text(encoding="utf-8"))
    builtin_prompts = builtin_raw.get("prompts") or []
    custom_prompts = _load_custom_prompts(dirs)

    entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, item in enumerate(pred_items, start=1):
        pid = str(item.get("id") or f"pred-{idx}")
        seen_ids.add(pid)
        text = str(item.get("text") or "")
        entries.append({
            "id": pid,
            "title": str(item.get("title") or pid),
            "subtitle": str(item.get("reason") or "情境预测下一句"),
            "badge": f"🎯 预测 {idx}",
            "category": "情境预测",
            "text": text,
            "hasSlot": bool(engine.SLOT_RE.search(text)),
            "isPred": True,
        })

    for item in custom_prompts + builtin_prompts:
        pid = str(item.get("id") or "")
        if pid in seen_ids:
            continue
        seen_ids.add(pid)
        text = str(item.get("text") or "")
        entries.append({
            "id": pid,
            "title": str(item.get("title") or pid),
            "subtitle": str(item.get("hint") or ""),
            "badge": str(item.get("category") or "口令"),
            "category": str(item.get("category") or "口令"),
            "text": text,
            "hasSlot": bool(engine.SLOT_RE.search(text)),
            "isPred": False,
        })

    return entries, preds


def filter_entries(entries: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    if not q:
        return entries
    tokens = [t for t in q.split() if t]
    matched: list[dict[str, Any]] = []
    for e in entries:
        hay = f"{e['title']} {e['subtitle']} {e['category']} {e['text']} {e['id']}".lower()
        if all(tok in hay for tok in tokens):
            matched.append(e)
    return matched


def run_gui(data_dir: Path | None = None) -> int:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gio, Gtk, Pango

    class PickerApp(Adw.Application):
        def __init__(self) -> None:
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
            self.win: Adw.ApplicationWindow | None = None
            self.all_entries: list[dict[str, Any]] = []
            self.visible_entries: list[dict[str, Any]] = []
            self.preds_meta: dict[str, Any] = {}
            self.list_box: Gtk.ListBox | None = None
            self.search_entry: Gtk.SearchEntry | None = None
            self.preview_view: Gtk.TextView | None = None
            self.preview_buf: Gtk.TextBuffer | None = None
            self.preview_hint: Gtk.Label | None = None

        def do_activate(self) -> None:
            # 再次按下 Mod+/ 时直接关闭已有浮窗（Raycast 式开关手感）
            if self.win is not None:
                self.win.close()
                return

            provider = Gtk.CssProvider()
            provider.load_from_string(CSS)
            display = Gdk.Display.get_default()
            if display is not None:
                Gtk.StyleContext.add_provider_for_display(
                    display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )

            self.all_entries, self.preds_meta = load_picker_entries(data_dir)
            self.visible_entries = list(self.all_entries)

            win = Adw.ApplicationWindow(application=self)
            win.set_title("快捷口令选择器")
            win.set_default_size(700, 500)
            win.add_css_class("picker-win")
            win.connect("close-request", self._on_close)
            self.win = win

            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            root.add_css_class("picker-root")
            win.set_content(root)

            # 顶部搜索栏 + 状态计数
            top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            search = Gtk.SearchEntry()
            search.set_hexpand(True)
            search.add_css_class("picker-search")
            search.set_placeholder_text("搜索口令、分类或关键词…（↑↓ 浏览 · Enter 复制 · Esc 取消）")
            search.connect("search-changed", self._on_search_changed)
            self.search_entry = search

            pred_cnt = sum(1 for e in self.all_entries if e["isPred"])
            ctx_tok = int(self.preds_meta.get("contextTokens") or 0)
            meta_parts = []
            if pred_cnt:
                meta_parts.append(f"🎯 {pred_cnt} 条预测")
            meta_parts.append(f"共 {len(self.all_entries)} 条")
            if ctx_tok >= 1000:
                meta_parts.append(f"{ctx_tok // 1000}k tok")
            meta_lbl = Gtk.Label(label=" · ".join(meta_parts))
            meta_lbl.add_css_class("picker-meta")

            top_bar.append(search)
            top_bar.append(meta_lbl)
            root.append(top_bar)

            # 中部候选列表
            scroller = Gtk.ScrolledWindow()
            scroller.set_vexpand(True)
            scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            lb = Gtk.ListBox()
            lb.set_selection_mode(Gtk.SelectionMode.SINGLE)
            lb.add_css_class("picker-list")
            lb.connect("row-selected", self._on_row_selected)
            lb.connect("row-activated", lambda *_: self._confirm_selected())
            scroller.set_child(lb)
            self.list_box = lb
            root.append(scroller)

            # 下方可编辑预览区
            p_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            p_lbl = Gtk.Label(label="完整口令预览（可直接点此或按 Ctrl+E 修改/填槽）")
            p_lbl.set_xalign(0)
            p_lbl.set_hexpand(True)
            p_lbl.add_css_class("picker-meta")
            self.preview_hint = p_lbl
            p_head.append(p_lbl)
            root.append(p_head)

            p_frame = Gtk.ScrolledWindow()
            p_frame.set_min_content_height(104)
            p_frame.set_max_content_height(136)
            p_frame.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            p_frame.add_css_class("picker-preview-frame")
            tv = Gtk.TextView()
            tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            tv.set_editable(True)
            tv.add_css_class("picker-preview")
            self.preview_view = tv
            self.preview_buf = tv.get_buffer()
            p_frame.set_child(tv)
            root.append(p_frame)

            # 底部操作条
            footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            tip = Gtk.Label(label="↑↓ 选择 · Enter 复制关窗 · Ctrl+E 填槽 · Ctrl+1/2 直拷前两条 · Esc 取消")
            tip.set_xalign(0)
            tip.set_hexpand(True)
            tip.set_ellipsize(Pango.EllipsizeMode.END)
            tip.add_css_class("picker-footer-tip")

            btn_cancel = Gtk.Button(label="取消")
            btn_cancel.connect("clicked", lambda *_: win.close())
            btn_copy = Gtk.Button(label="复制并关闭")
            btn_copy.add_css_class("suggested-action")
            btn_copy.connect("clicked", lambda *_: self._confirm_selected())

            footer.append(tip)
            footer.append(btn_cancel)
            footer.append(btn_copy)
            root.append(footer)

            # 窗口级按键捕获（确保光标在搜索框内时 ↑/↓/Enter/Esc/Ctrl+1/2 依然生效）
            key_ctrl = Gtk.EventControllerKey()
            key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            key_ctrl.connect("key-pressed", self._on_key_pressed)
            win.add_controller(key_ctrl)

            self._rebuild_rows()
            win.present()
            search.grab_focus()

        def _on_close(self, *_args: Any) -> bool:
            self.win = None
            return False

        def _rebuild_rows(self) -> None:
            assert self.list_box is not None
            while True:
                child = self.list_box.get_first_child()
                if child is None:
                    break
                self.list_box.remove(child)

            for entry in self.visible_entries:
                row = Gtk.ListBoxRow()
                if entry["isPred"]:
                    row.add_css_class("picker-row-pred")

                vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

                title = Gtk.Label(label=entry["title"])
                title.set_xalign(0)
                title.set_hexpand(True)
                title.set_ellipsize(Pango.EllipsizeMode.END)
                title.add_css_class("picker-title")

                badge = Gtk.Label(label=entry["badge"])
                badge.add_css_class("picker-badge")
                if entry["isPred"]:
                    badge.add_css_class("picker-badge-pred")

                hbox.append(title)
                hbox.append(badge)
                vbox.append(hbox)

                if entry["subtitle"]:
                    sub = Gtk.Label(label=entry["subtitle"])
                    sub.set_xalign(0)
                    sub.set_ellipsize(Pango.EllipsizeMode.END)
                    sub.add_css_class("picker-sub")
                    vbox.append(sub)

                row.set_child(vbox)
                self.list_box.append(row)

            first = self.list_box.get_row_at_index(0)
            if first is not None:
                self.list_box.select_row(first)
                self._sync_preview(0)
            elif self.preview_buf is not None:
                self.preview_buf.set_text("")

        def _selected_index(self) -> int:
            if self.list_box is None:
                return -1
            row = self.list_box.get_selected_row()
            return row.get_index() if row is not None else -1

        def _sync_preview(self, idx: int) -> None:
            if self.preview_buf is None or not (0 <= idx < len(self.visible_entries)):
                return
            entry = self.visible_entries[idx]
            self.preview_buf.set_text(entry["text"])
            if self.preview_hint is not None:
                if entry["hasSlot"]:
                    self.preview_hint.set_text("⚠ 含 {{占位符}}：按 Ctrl+E 可直接在此替换后再 Ctrl+Enter 复制")
                else:
                    self.preview_hint.set_text("完整口令预览（Enter 直接复制并关闭，Ctrl+E 可先微调）")

        def _on_row_selected(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
            if row is not None:
                self._sync_preview(row.get_index())

        def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
            self.visible_entries = filter_entries(self.all_entries, entry.get_text())
            self._rebuild_rows()

        def _move_selection(self, delta: int) -> None:
            if self.list_box is None or not self.visible_entries:
                return
            cur = self._selected_index()
            nxt = max(0, min(len(self.visible_entries) - 1, (cur if cur >= 0 else 0) + delta))
            row = self.list_box.get_row_at_index(nxt)
            if row is not None:
                self.list_box.select_row(row)
                row.grab_focus()
                if self.search_entry is not None:
                    self.search_entry.grab_focus()
                    self.search_entry.set_position(-1)

        def _focus_preview_editor(self) -> None:
            if self.preview_view is None or self.preview_buf is None:
                return
            self.preview_view.grab_focus()
            text = self.preview_buf.get_text(
                self.preview_buf.get_start_iter(), self.preview_buf.get_end_iter(), False
            )
            m = engine.SLOT_RE.search(text)
            if m:
                start = self.preview_buf.get_iter_at_offset(m.start())
                end = self.preview_buf.get_iter_at_offset(m.end())
                self.preview_buf.select_range(start, end)

        def _confirm_selected(self, force_index: int | None = None) -> None:
            idx = force_index if force_index is not None else self._selected_index()
            if not (0 <= idx < len(self.visible_entries)):
                return
            entry = self.visible_entries[idx]
            if force_index is None and self.preview_buf is not None:
                text = self.preview_buf.get_text(
                    self.preview_buf.get_start_iter(), self.preview_buf.get_end_iter(), False
                ).strip()
            else:
                text = entry["text"].strip()
            if not text:
                return

            if copy_prediction.copy_wayland(text):
                slot_tip = "（含占位符，粘贴后请替换）" if engine.SLOT_RE.search(text) else "（直接 Ctrl+V 粘贴）"
                copy_prediction.notify(f"🎯 已复制：{entry['title']}", f"{entry['subtitle']}\n{slot_tip}")
            else:
                copy_prediction.notify("复制失败", "未检测到 wl-copy")
            if self.win is not None:
                self.win.close()

        def _on_key_pressed(
            self, _ctrl: Gtk.EventControllerKey, keyval: int, _keycode: int, state: Gdk.ModifierType
        ) -> bool:
            ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
            in_editor = self.preview_view is not None and self.preview_view.has_focus()

            if keyval == Gdk.KEY_Escape:
                if self.win is not None:
                    self.win.close()
                return True
            if keyval == Gdk.KEY_Down or (ctrl and keyval in (Gdk.KEY_n, Gdk.KEY_j)):
                if not in_editor:
                    self._move_selection(1)
                    return True
            if keyval == Gdk.KEY_Up or (ctrl and keyval in (Gdk.KEY_p, Gdk.KEY_k)):
                if not in_editor:
                    self._move_selection(-1)
                    return True
            if ctrl and keyval == Gdk.KEY_e:
                self._focus_preview_editor()
                return True
            if ctrl and keyval == Gdk.KEY_1 and len(self.visible_entries) >= 1:
                self._confirm_selected(force_index=0)
                return True
            if ctrl and keyval == Gdk.KEY_2 and len(self.visible_entries) >= 2:
                self._confirm_selected(force_index=1)
                return True
            if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                if in_editor and not ctrl:
                    return False  # 在预览编辑框内普通回车允许换行，Ctrl+Enter 复制关窗
                self._confirm_selected()
                return True
            return False

    app = PickerApp()
    return int(app.run([]))


def main() -> int:
    parser = argparse.ArgumentParser(description="Native GTK4 floating picker for Antigravity prompt-deck")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--dump-entries", action="store_true", help="Print merged entries JSON without opening UI")
    parser.add_argument("--check-css", action="store_true", help="Validate GTK4/Adw imports and CSS without mapping UI")
    args = parser.parse_args()

    if args.dump_entries:
        entries, meta = load_picker_entries(args.data_dir)
        print(json.dumps({"count": len(entries), "predCount": sum(1 for e in entries if e["isPred"]), "top3": [e["title"] for e in entries[:3]], "contextTokens": meta.get("contextTokens", 0)}, ensure_ascii=False))
        return 0

    if args.check_css:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk  # noqa: F401
        css_errors: list[str] = []
        provider = Gtk.CssProvider()
        provider.connect("parsing-error", lambda _p, _sec, err: css_errors.append(str(err)))
        provider.load_from_string(CSS)
        if css_errors:
            print("CSS_ERRORS:", css_errors, file=sys.stderr)
            return 1
        print("GTK4_ADW_CSS_OK")
        return 0

    return run_gui(args.data_dir)


if __name__ == "__main__":
    raise SystemExit(main())
