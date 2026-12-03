"""Tests for Win32 foreground activation fixes and one-call wechat_send.

Runs cleanly on both Windows and Linux with mocked Win32 / Pillow images:
    python -m unittest tests.test_wechat_send -v
"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

sys.modules.setdefault("psutil", mock.MagicMock(name="psutil"))
sys.modules.setdefault("pyautogui", mock.MagicMock(name="pyautogui"))
sys.modules.setdefault("pyperclip", mock.MagicMock(name="pyperclip"))

import resident_cache as rc  # noqa: E402
import ui_detect as ud  # noqa: E402
import wechat_send as ws  # noqa: E402


def _make_sidebar_img(active_green: bool) -> Image.Image:
    img = Image.new("RGB", (50, 63), (228, 228, 228))
    draw = ImageDraw.Draw(img)
    color = (7, 193, 96) if active_green else (80, 80, 80)
    draw.rectangle([15, 20, 35, 38], fill=color)
    return img


def _make_send_btn_img() -> Image.Image:
    img = Image.new("RGB", (90, 52), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 8, 80, 44], fill=(233, 233, 233))
    return img


def _make_input_img(has_text: bool) -> Image.Image:
    img = Image.new("RGB", (500, 80), (255, 255, 255))
    if has_text:
        draw = ImageDraw.Draw(img)
        draw.rectangle([12, 12, 80, 28], fill=(25, 25, 25))
    return img


def _make_chat_img(sent: bool) -> Image.Image:
    img = Image.new("RGB", (520, 400), (245, 245, 245))
    if sent:
        draw = ImageDraw.Draw(img)
        draw.rectangle([380, 320, 490, 360], fill=(149, 236, 105))
    return img


class TestActivateHardening(unittest.TestCase):
    def test_activate_handles_none_foreground_without_typeerror(self):
        fake_u = mock.MagicMock(name="user32")
        # Simulate Windows returning NULL/None from GetForegroundWindow()
        # during focus transition, then settling on target hwnd 394490.
        fake_u.GetForegroundWindow.side_effect = [None, None, 394490, 394490]
        fake_u.IsIconic.return_value = False
        fake_u.IsWindowVisible.return_value = True
        fake_u.SetForegroundWindow.return_value = True

        with mock.patch.object(ud, "u", fake_u), \
             mock.patch.object(ud, "_rect", return_value=[0, 0, 900, 650]), \
             mock.patch.object(ud, "_client_rect", return_value=[8, 0, 892, 642]):
            res = ud.activate(394490, settle=0.0, timeout=0.5, poll_interval=0.005)
        self.assertTrue(res["ok"])
        self.assertTrue(res["active"])
        self.assertEqual(res["foreground"], 394490)

    def test_activate_escalates_on_foreground_lock(self):
        fake_u = mock.MagicMock(name="user32")
        # Attempt 0 blocked; attempt 1 (AttachThreadInput) succeeds.
        fg_state = {"val": 198592}

        def _get_fg():
            return fg_state["val"]

        calls = {"set": 0}

        def _set_fg(hwnd):
            calls["set"] += 1
            if calls["set"] >= 2:
                fg_state["val"] = int(hwnd)
                return True
            return False

        fake_u.GetForegroundWindow.side_effect = _get_fg
        fake_u.SetForegroundWindow.side_effect = _set_fg
        fake_u.IsIconic.return_value = False
        fake_u.IsWindowVisible.return_value = True
        fake_u.GetWindowThreadProcessId.side_effect = [111, 222, 111, 222]
        fake_u.AttachThreadInput.return_value = True

        with mock.patch.object(ud, "u", fake_u), \
             mock.patch.object(ud, "_rect", return_value=[0, 0, 900, 650]), \
             mock.patch.object(ud, "_client_rect", return_value=[8, 0, 892, 642]):
            res = ud.activate(394490, settle=0.0, timeout=1.0, poll_interval=0.01)
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(calls["set"], 2)


class FakeWeChatDeps:
    def __init__(self, *, start_on_chat_tab=True, paste_populates_input=True,
                 send_updates_chat=True, search_opens_dropdown=True,
                 search_leaks_into_input=False, enter_closes_dropdown=True):
        self.on_chat_tab = start_on_chat_tab
        self.paste_populates_input = paste_populates_input
        self.send_updates_chat = send_updates_chat
        self.search_opens_dropdown = search_opens_dropdown
        self.search_leaks_into_input = search_leaks_into_input
        self.enter_closes_dropdown = enter_closes_dropdown
        self.search_pasted = False
        self.dropdown_open = False
        self.leaked_into_input = False
        self.msg_pasted = False
        self.msg_sent = False
        self.events: list[tuple] = []
        self.cache = rc.ResidentCache(ttl_s=30.0)
        self.client_rect = [268, 13, 1148, 653]
        self.layout = ws.compute_wechat_layout(self.client_rect)

    def as_dict(self) -> dict:
        return {
            "resolve_window": self.resolve_window,
            "window_title": lambda hwnd: "微信",
            "foreground_hwnd": lambda: 394490,
            "activate": self.activate,
            "capture_box": self.capture_box,
            "hotkey": self.hotkey,
            "paste_text": self.paste_text,
            "mouse_position": lambda: (2700, 1000),
            "mouse_move": self.mouse_move,
            "mouse_click": self.mouse_click,
            "green_spec": {"r_max": 100, "g_min": 150, "b_max": 170},
            "cache": self.cache,
            "sleep": lambda _s: None,
            "clock": self._clock(),
        }

    def _clock(self):
        t = [0.0]

        def _now():
            t[0] += 0.05
            return t[0]

        return _now

    def resolve_window(self, keyword):
        self.events.append(("resolve_window", keyword))
        return 394490, None

    def activate(self, hwnd, timeout, settle, poll_interval):
        self.events.append(("activate", hwnd))
        return {"ok": True, "hwnd": hwnd, "active": True,
                "client_rect": list(self.client_rect),
                "rect": [260, 13, 1156, 661]}

    def capture_box(self, box):
        if box == self.layout["sidebar_chat_box"]:
            return _make_sidebar_img(self.on_chat_tab)
        if box == self.layout["search_dropdown_box"]:
            img = Image.new("RGB", (250, 250), (255, 255, 255))
            if self.dropdown_open:
                ImageDraw.Draw(img).rectangle([10, 10, 200, 70], fill=(220, 220, 220))
            return img
        if box == self.layout["input_text_box"]:
            has_text = self.leaked_into_input or (self.msg_pasted and self.paste_populates_input)
            return _make_input_img(has_text)
        if box == self.layout["send_btn_search_box"]:
            return _make_send_btn_img()
        if box == self.layout["chat_area_box"]:
            return _make_chat_img(self.msg_sent and self.send_updates_chat)
        return Image.new("RGB", (50, 50), (255, 255, 255))

    def hotkey(self, keys, keyword=None):
        self.events.append(("hotkey", list(keys), keyword))
        if keys == ["backspace"] and self.leaked_into_input:
            self.leaked_into_input = False
        if keys == ["escape"]:
            self.dropdown_open = False
        if keys == ["enter"]:
            if self.dropdown_open and not self.msg_pasted:
                if self.enter_closes_dropdown:
                    self.dropdown_open = False
            elif self.msg_pasted:
                self.msg_sent = True
        return {"ok": True, "keys": list(keys)}

    def paste_text(self, text, timeout):
        self.events.append(("paste", text))
        if not self.search_pasted:
            self.search_pasted = True
            if self.search_opens_dropdown:
                self.dropdown_open = True
            if self.search_leaks_into_input:
                self.leaked_into_input = True
        else:
            self.msg_pasted = True
        return {"ok": True, "chars": len(text), "clipboard_verified": True}

    def mouse_click(self, x, y):
        self.events.append(("click", x, y))
        sx0, sy0, sx1, sy1 = self.layout["sidebar_chat_box"]
        if sx0 <= x <= sx1 and sy0 <= y <= sy1:
            self.on_chat_tab = True
        bx0, by0, bx1, by1 = self.layout["send_btn_search_box"]
        if bx0 <= x <= bx1 and by0 <= y <= by1:
            self.msg_sent = True
        return {"ok": True, "landed": True, "x": x, "y": y}

    def mouse_move(self, x, y):
        self.events.append(("move", x, y))
        return {"ok": True, "landed": True, "x": x, "y": y}


class TestWeChatSend(unittest.TestCase):
    def test_layout_and_detectors(self):
        layout = ws.compute_wechat_layout([268, 13, 1148, 653])
        green_state = ws.detect_chat_icon_state(
            _make_sidebar_img(True), layout["sidebar_chat_box"])
        self.assertTrue(green_state["is_chat_tab"])
        gray_state = ws.detect_chat_icon_state(
            _make_sidebar_img(False), layout["sidebar_chat_box"])
        self.assertFalse(gray_state["is_chat_tab"])

        btn_center = ws.detect_send_button_center(
            _make_send_btn_img(), layout["send_btn_search_box"],
            layout["send_btn_fallback"])
        bx0, by0, bx1, by1 = layout["send_btn_search_box"]
        self.assertTrue(bx0 <= btn_center[0] <= bx1)
        self.assertTrue(by0 <= btn_center[1] <= by1)

    def test_full_flow_switches_tab_searches_sends_and_restores_mouse(self):
        deps = FakeWeChatDeps(start_on_chat_tab=False)
        res = ws.wechat_send("Alice", "你好世界", profile="fast",
                             _deps=deps.as_dict())
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["switched_to_chat_tab"])
        self.assertTrue(res["input_verified"])
        self.assertTrue(res["sent_verified"])
        self.assertEqual(res["send_method"], "mouse")
        self.assertIn("select_contact", res["timings_ms"])
        # Original mouse position (2700, 1000) must be restored at the end.
        self.assertEqual(deps.events[-1], ("move", 2700, 1000))

    def test_skips_tab_click_when_already_on_chat_tab(self):
        deps = FakeWeChatDeps(start_on_chat_tab=True)
        res = ws.wechat_send("Alice", "你好", profile="fast",
                             _deps=deps.as_dict())
        self.assertTrue(res["ok"], res)
        self.assertFalse(res["switched_to_chat_tab"])

    def test_dry_run_types_without_sending(self):
        deps = FakeWeChatDeps(start_on_chat_tab=True)
        res = ws.wechat_send("Alice", "测试草稿", dry_run=True,
                             _deps=deps.as_dict())
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["dry_run"])
        self.assertTrue(res["input_verified"])
        self.assertFalse(res["sent_verified"])
        self.assertFalse(deps.msg_sent)

    def test_aborts_if_input_box_is_empty_after_paste(self):
        deps = FakeWeChatDeps(start_on_chat_tab=True, paste_populates_input=False)
        res = ws.wechat_send("Alice", "不应发送", profile="fast",
                             _deps=deps.as_dict())
        self.assertFalse(res["ok"])
        self.assertIn("empty", res["error"])
        self.assertFalse(deps.msg_sent)

    def test_aborts_without_enter_when_dropdown_never_appears(self):
        deps = FakeWeChatDeps(start_on_chat_tab=True, search_opens_dropdown=False)
        res = ws.wechat_send("Alice", "不应发送", profile="fast",
                             _deps=deps.as_dict())
        self.assertFalse(res["ok"])
        self.assertFalse(res["search_verified"])
        self.assertIn("dropdown", res["error"])
        enter_events = [e for e in deps.events if e[0] == "hotkey" and e[1] == ["enter"]]
        self.assertEqual(enter_events, [], "Must NEVER press Enter when search dropdown did not open")
        self.assertFalse(deps.msg_pasted)
        self.assertFalse(deps.msg_sent)

    def test_aborts_and_cleans_up_when_contact_leaks_into_chat_input(self):
        # Regression test: if Ctrl+F fails and the contact name is pasted into
        # the currently open chat's message box, wechat_send MUST NOT press
        # Enter (which would send the contact name to the wrong chat) and must
        # clear the leaked draft.
        deps = FakeWeChatDeps(
            start_on_chat_tab=True,
            search_opens_dropdown=False,
            search_leaks_into_input=True,
        )
        res = ws.wechat_send("Bob", "不应发送", profile="fast",
                             _deps=deps.as_dict())
        self.assertFalse(res["ok"])
        self.assertFalse(res["search_verified"])
        self.assertIn("leaked", res["error"])
        enter_events = [e for e in deps.events if e[0] == "hotkey" and e[1] == ["enter"]]
        self.assertEqual(enter_events, [], "Must NEVER press Enter when contact name leaked into chat input")
        self.assertFalse(deps.leaked_into_input, "Leaked contact name should be cleared from chat input")
        self.assertFalse(deps.msg_pasted)
        self.assertFalse(deps.msg_sent)

    def test_aborts_when_dropdown_does_not_close_after_enter(self):
        deps = FakeWeChatDeps(
            start_on_chat_tab=True,
            search_opens_dropdown=True,
            enter_closes_dropdown=False,
        )
        res = ws.wechat_send("NonExistentUser", "不应发送", profile="fast",
                             _deps=deps.as_dict())
        self.assertFalse(res["ok"])
        self.assertFalse(res["search_verified"])
        self.assertIn("did not close", res["error"])
        self.assertFalse(deps.msg_pasted)
        self.assertFalse(deps.msg_sent)

    def test_mcp_dispatch_wechat_send(self):
        import mcp_server as ms

        deps = FakeWeChatDeps(start_on_chat_tab=True)
        with mock.patch("wechat_send._default_deps", return_value=deps.as_dict()):
            resp = ms._handle_request({
                "jsonrpc": "2.0", "id": 99, "method": "tools/call",
                "params": {
                    "name": "wechat_send",
                    "arguments": {
                        "contact": "Alice",
                        "text": "你好世界",
                        "profile": "fast",
                    },
                },
            })
        self.assertFalse(resp["result"]["isError"])
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["contact"], "Alice")
        self.assertIn("total_ms", payload)


if __name__ == "__main__":
    unittest.main()
