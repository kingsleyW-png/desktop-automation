"""Speed tests for desktop-automation 0.4.0.

Composite send, resident caching, early-exit polling, distance-scaled
mouse moves, profiles and per-step timings.

Runs on Linux (no Windows / real hardware needed):
    python -m unittest discover -s tests -v
    python -m unittest tests.test_speed -v

Windows-only dependencies (psutil / pyautogui / pyperclip) are stubbed
in sys.modules before the repo modules are imported, following
tests/test_public.py. The composite send is tested with injected fake
dependencies, never with real Win32 calls.
"""

import json
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

# --- Repo root on sys.path (discover -s tests leaves it out) ------------
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

# --- Mock Windows-only deps before importing repo modules ----------------
sys.modules.setdefault("psutil", mock.MagicMock(name="psutil"))
sys.modules.setdefault("pyautogui", mock.MagicMock(name="pyautogui"))
sys.modules.setdefault("pyperclip", mock.MagicMock(name="pyperclip"))

import config as cfg  # noqa: E402
import resident_cache as rc  # noqa: E402
import send_message as sm  # noqa: E402


# ======================================================================
# Fake Windows dependencies for the composite send
# ======================================================================
class FakeDeps:
    """Stand-in for the Win32-backed callables in send_message._deps.

    Simulates a standard Edit-control chat window: api_write fills the
    input, read-back returns it, and clicking Send (UIA or mouse) or
    pressing Enter clears the input.
    """

    def __init__(self, *, api_ok=True, api_fallback=False,
                 uia_ok=True, uia_drift=False, read_text_override=None):
        self.calls: dict[str, list] = {}
        self.input_text = ""
        self.api_ok = api_ok
        self.api_fallback = api_fallback
        self.uia_ok = uia_ok
        self.uia_drift = uia_drift
        self.read_text_override = read_text_override
        self.cache = rc.ResidentCache(ttl_s=30.0)

    def _record(self, name, *args, **kwargs):
        self.calls.setdefault(name, []).append((args, kwargs))

    def as_dict(self) -> dict:
        return {
            "resolve_window": self.resolve_window,
            "window_title": self.window_title,
            "foreground_hwnd": lambda: 1234,
            "activate": self.activate,
            "resolve_edit": self.resolve_edit,
            "api_write": self.api_write,
            "write_text": self.write_text,
            "read_text": self.read_text,
            "uia_click_element": self.uia_click_element,
            "mouse_click": self.mouse_click,
            "hotkey_enter": self.hotkey_enter,
            "wait_for_change": self.wait_for_change,
            "verify_region_screenshot": self.verify_region_screenshot,
            "cache": self.cache,
        }

    def resolve_window(self, keyword):
        self._record("resolve_window", keyword)
        return 1234, None

    def window_title(self, hwnd):
        self._record("window_title", hwnd)
        return "WeChat"

    def activate(self, hwnd, timeout, settle, poll_interval):
        self._record("activate", hwnd, timeout, settle, poll_interval)
        return {"ok": True, "hwnd": hwnd, "active": True}

    def resolve_edit(self, keyword, parent_hwnd):
        self._record("resolve_edit", keyword, parent_hwnd)
        return parent_hwnd, 5678, None

    def api_write(self, keyword, text, parent_hwnd, edit_hwnd, append):
        self._record("api_write", keyword, text)
        if self.api_fallback:
            return {"ok": False, "method": "api",
                    "fallback": "clipboard",
                    "error": "no Edit control"}
        if not self.api_ok:
            return {"ok": False, "method": "api",
                    "error": "WM_SETTEXT timed out"}
        self.input_text = (self.input_text + text) if append else text
        return {"ok": True, "method": "api"}

    def write_text(self, keyword, text, focus_point, append,
                   clipboard_timeout):
        self._record("write_text", keyword, text)
        self.input_text = (self.input_text + text) if append else text
        return {"ok": True, "method": "clipboard"}

    def read_text(self, keyword=None, edit_hwnd=None):
        self._record("read_text", keyword, edit_hwnd)
        if self.read_text_override is not None:
            return {"text": self.read_text_override}
        return {"text": self.input_text}

    def uia_click_element(self, window, name, expected_rect, max_drift_px):
        self._record("uia_click_element", window, name)
        if self.uia_drift:
            return {"ok": False, "drift_detected": True,
                    "error": "element centre drifted"}
        if not self.uia_ok:
            return {"ok": False, "error": "target element not found"}
        self.input_text = ""
        return {"ok": True, "rect": [900, 600, 960, 630]}

    def mouse_click(self, x, y):
        self._record("mouse_click", x, y)
        self.input_text = ""
        return {"action": "click", "landed": True,
                "expected": {"x": x, "y": y}, "actual": {"x": x, "y": y}}

    def hotkey_enter(self, window):
        self._record("hotkey_enter", window)
        self.input_text = ""
        return {"ok": True}

    def wait_for_change(self, box, timeout, interval):
        self._record("wait_for_change", box, timeout, interval)
        return {"changed": True, "changed_pixels": 100}

    def verify_region_screenshot(self, box):
        self._record("verify_region_screenshot", box)
        return {"passed": True}


def send_with(fake: FakeDeps, **kwargs) -> dict:
    kwargs.setdefault("config", {})
    return sm.send_message("WeChat", "hello", _deps=fake.as_dict(), **kwargs)


# ======================================================================
# Early-exit polling
# ======================================================================
class TestWaitUntil(unittest.TestCase):
    def test_returns_immediately_when_condition_holds(self):
        sleeps: list[float] = []
        clock = [0.0]
        satisfied, elapsed, polls = sm.wait_until(
            lambda: True, timeout=5.0, interval=0.05,
            clock=lambda: clock[0], sleeper=sleeps.append)
        self.assertTrue(satisfied)
        self.assertEqual(polls, 1)
        self.assertEqual(sleeps, [])
        self.assertEqual(elapsed, 0.0)

    def test_times_out_only_after_the_ceiling(self):
        started = time.monotonic()
        satisfied, elapsed, polls = sm.wait_until(
            lambda: False, timeout=0.06, interval=0.02)
        self.assertFalse(satisfied)
        self.assertGreaterEqual(polls, 2)
        # Wall time stays near the ceiling, far below any fixed wait.
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertLess(elapsed, 0.5)

    def test_returns_as_soon_as_condition_turns_true(self):
        attempts = [0]

        def condition():
            attempts[0] += 1
            return attempts[0] >= 3

        satisfied, _elapsed, polls = sm.wait_until(
            condition, timeout=5.0, interval=0.01)
        self.assertTrue(satisfied)
        self.assertEqual(polls, 3)


# ======================================================================
# Composite send (mocked Windows)
# ======================================================================
class TestCompositeSend(unittest.TestCase):
    def test_one_call_does_the_whole_flow_with_timings(self):
        fake = FakeDeps()
        result = send_with(fake)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["method"], "api")
        self.assertEqual(result["send_method"], "uia")
        self.assertTrue(result["input_verified"])
        self.assertTrue(result["sent_verified"])
        self.assertEqual(result["verification"], "text-readback")
        self.assertEqual(result["profile"], "balanced")
        # Each step resolved exactly once: no repeated Win32 lookups.
        self.assertEqual(len(fake.calls["resolve_window"]), 1)
        self.assertEqual(len(fake.calls["resolve_edit"]), 1)
        self.assertEqual(len(fake.calls["api_write"]), 1)
        # Per-step timings are present and add up to total_ms.
        timings = result["timings_ms"]
        for step in ("resolve_window", "activate", "resolve_input", "type",
                     "verify_input", "click_send", "verify_sent"):
            self.assertIn(step, timings, timings)
            self.assertGreaterEqual(timings[step], 0)
        self.assertIn("total_ms", timings)
        self.assertEqual(result["total_ms"], timings["total_ms"])
        self.assertGreaterEqual(result["total_ms"],
                                sum(timings[s] for s in
                                    ("resolve_window", "activate")))

    def test_second_send_reuses_the_cached_window_handle(self):
        fake = FakeDeps()
        self.assertTrue(send_with(fake)["ok"])
        self.assertTrue(send_with(fake)["ok"])
        # The window was resolved once; the second send reused the cache.
        self.assertEqual(len(fake.calls["resolve_window"]), 1)

    def test_clipboard_fallback_when_no_edit_control(self):
        fake = FakeDeps(api_fallback=True)
        result = send_with(fake)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["method"], "clipboard")
        self.assertEqual(len(fake.calls["write_text"]), 1)

    def test_readback_mismatch_aborts_before_sending(self):
        fake = FakeDeps(read_text_override="something else")
        result = send_with(fake)
        self.assertFalse(result["ok"])
        self.assertIn("read-back", result["error"])
        self.assertNotIn("uia_click_element", fake.calls)
        self.assertNotIn("mouse_click", fake.calls)

    def test_mouse_fallback_when_uia_send_button_missing(self):
        fake = FakeDeps(uia_ok=False)
        result = send_with(fake, send_button=(930, 615))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["send_method"], "mouse")
        self.assertEqual(fake.calls["mouse_click"][0][0], (930, 615))

    def test_drift_detected_refuses_to_click_a_stale_target(self):
        fake = FakeDeps(uia_drift=True)
        result = send_with(fake, send_button=(930, 615))
        self.assertFalse(result["ok"])
        self.assertIn("drifted", result["error"])
        self.assertNotIn("mouse_click", fake.calls)

    def test_no_send_target_is_an_error_not_a_silent_send(self):
        fake = FakeDeps(uia_ok=False)
        result = send_with(fake, send_element_name=None,
                           send_button=None, send_via_enter=False)
        self.assertFalse(result["ok"])
        self.assertIn("no send target", result["error"])

    def test_enter_fallback_when_asked(self):
        fake = FakeDeps(uia_ok=False)
        result = send_with(fake, send_element_name=None,
                           send_button=None, send_via_enter=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["send_method"], "enter")

    def test_input_not_cleared_after_send_is_a_failure(self):
        fake = FakeDeps()
        # Clicking Send "works" but the input keeps the text: the send
        # did not happen, so the composite must report failure. The
        # short wait_timeout keeps the (correct) polling bounded.
        fake.uia_click_element = lambda w, n, r, d: {"ok": True}
        result = send_with(
            fake, config={"profiles": {"balanced": {"wait_timeout_s": 0.3}}})
        self.assertFalse(result["ok"])
        self.assertFalse(result["sent_verified"])

    def test_empty_text_is_rejected(self):
        fake = FakeDeps()
        result = sm.send_message("WeChat", "", _deps=fake.as_dict(),
                                 config={})
        self.assertFalse(result["ok"])
        self.assertIn("empty", result["error"])

    def test_fast_profile_uses_short_timeouts(self):
        fake = FakeDeps()
        result = send_with(fake, profile="fast")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["profile"], "fast")
        activate_args = fake.calls["activate"][0][0]
        self.assertEqual(activate_args[1], 1.0)   # timeout
        self.assertEqual(activate_args[3], 0.02)  # poll_interval

    def test_unknown_profile_is_an_error(self):
        fake = FakeDeps()
        result = send_with(fake, profile="turbo")
        self.assertFalse(result["ok"])
        self.assertIn("unknown profile", result["error"])


# ======================================================================
# Profiles & config
# ======================================================================
class TestProfiles(unittest.TestCase):
    def test_builtin_profiles(self):
        fast = cfg.resolve_profile("fast", {})
        self.assertEqual(fast["wait_timeout_s"], 3.0)
        self.assertEqual(fast["activate_timeout_s"], 1.0)
        self.assertEqual(fast["poll_interval_s"], 0.02)
        self.assertFalse(fast["verify_screenshot"])
        balanced = cfg.resolve_profile("balanced", {})
        self.assertEqual(balanced["wait_timeout_s"], 6.0)
        self.assertEqual(balanced["activate_timeout_s"], 2.0)
        safe = cfg.resolve_profile("safe", {})
        self.assertTrue(safe["verify_screenshot"])
        self.assertEqual(safe["wait_timeout_s"], 6.0)

    def test_config_overrides_merge_per_key(self):
        merged = cfg.resolve_profile(
            "fast", {"profiles": {"fast": {"wait_timeout_s": 1.5}}})
        self.assertEqual(merged["wait_timeout_s"], 1.5)
        # Untouched keys keep the built-in fast values.
        self.assertEqual(merged["activate_timeout_s"], 1.0)

    def test_defaults_include_profiles_and_cache(self):
        out = cfg.load_config(path=Path(tempfile.mkdtemp()) / "nope.json")
        self.assertEqual(out["default_profile"], "balanced")
        self.assertEqual(out["cache"], {"enabled": True, "ttl_s": 30.0})
        self.assertEqual(set(out["profiles"]),
                         {"fast", "balanced", "safe"})

    def test_example_config_matches_defaults(self):
        example = json.loads((REPO_ROOT / "config.example.json")
                             .read_text(encoding="utf-8"))
        self.assertEqual(example["default_profile"], "balanced")
        self.assertEqual(example["cache"], {"enabled": True, "ttl_s": 30.0})
        self.assertEqual(example["profiles"]["fast"]["poll_interval_s"], 0.02)
        self.assertTrue(example["profiles"]["safe"]["verify_screenshot"])

    def test_bad_profile_values_fall_back_with_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({
                "default_profile": "turbo",
                "profiles": {"fast": {"wait_timeout_s": -1}},
            }))
            out = cfg.load_config(path=path)
            self.assertEqual(out["default_profile"], "balanced")
            self.assertEqual(out["profiles"]["fast"]["wait_timeout_s"], 3.0)
            self.assertIsNotNone(out["warning"])


# ======================================================================
# Resident cache
# ======================================================================
class TestResidentCache(unittest.TestCase):
    def test_hit_miss_and_ttl_expiry(self):
        clock = [1000.0]
        cache = rc.ResidentCache(ttl_s=30.0, time_fn=lambda: clock[0])
        self.assertIsNone(cache.lookup_window("WeChat"))
        cache.cache_window("WeChat", 1234, title="WeChat")
        self.assertEqual(cache.lookup_window("WeChat"), 1234)
        clock[0] += 31.0
        self.assertIsNone(cache.lookup_window("WeChat"))

    def test_title_change_invalidates(self):
        cache = rc.ResidentCache(ttl_s=30.0)
        cache.cache_window("WeChat", 1234, title="WeChat")
        self.assertEqual(cache.lookup_window("WeChat"), 1234)
        # A lookup tagged with a different title means the window
        # behind the handle changed: a miss, and the stale entry is
        # dropped so a later untagged lookup cannot reuse it either.
        self.assertIsNone(cache.lookup_window("WeChat", title="Notepad"))
        self.assertIsNone(cache.lookup_window("WeChat"))

    def test_invalidate_on_failure(self):
        cache = rc.ResidentCache(ttl_s=30.0)
        cache.cache_window("WeChat", 1234, title="WeChat")
        cache.cache_edit(1234, 5678)
        cache.invalidate_window("WeChat")
        self.assertIsNone(cache.lookup_window("WeChat"))
        self.assertEqual(cache.lookup_edit(1234), 5678)
        cache.invalidate_edit(1234)
        self.assertIsNone(cache.lookup_edit(1234))

    def test_dpi_and_uia_rect_round_trip(self):
        cache = rc.ResidentCache(ttl_s=30.0)
        cache.cache_dpi(1234, 1.5)
        self.assertEqual(cache.lookup_dpi(1234), 1.5)
        cache.cache_uia_rect("WeChat:Send", [900, 600, 960, 630])
        self.assertEqual(cache.lookup_uia_rect("WeChat:Send"),
                         [900, 600, 960, 630])


# ======================================================================
# Distance-scaled mouse moves
# ======================================================================
class TestMouseDuration(unittest.TestCase):
    def test_short_moves_are_faster_than_long_moves(self):
        import mouse_controller as mc

        durations: list[float] = []
        pos = {"x": 0, "y": 0}

        def fake_move_to(x, y, duration):
            durations.append(duration)
            pos["x"], pos["y"] = x, y

        with mock.patch.object(mc, "position",
                               lambda: dict(pos)), \
             mock.patch.object(mc.pyautogui, "moveTo", fake_move_to):
            self.assertTrue(mc.move(10, 10)["landed"])
            short_duration = durations[-1]
            self.assertTrue(mc.move(1500, 900)["landed"])
            long_duration = durations[-1]
        self.assertLess(short_duration, long_duration)
        self.assertLess(short_duration, 0.2)
        self.assertEqual(long_duration, 0.2)

    def test_duration_helper_bounds(self):
        import mouse_controller as mc

        self.assertEqual(mc.move_duration_for_distance(0), 0.0)
        self.assertLess(mc.move_duration_for_distance(50), 0.1)
        self.assertEqual(mc.move_duration_for_distance(100000), 0.2)
        self.assertEqual(
            mc.move_duration_for_distance(100000, max_duration=0.1), 0.1)


# ======================================================================
# MCP wiring
# ======================================================================
class TestMcpChatSend(unittest.TestCase):
    def test_tool_listed_and_dispatched_with_timings(self):
        import mcp_server as ms

        ms._TOOLS_CACHE = None
        names = [t["name"] for t in ms.list_tools()]
        self.assertIn("chat_send_message", names)
        self.assertIn("chat_send_message", ms._HANDLERS)
        self.assertIn("wechat_send", names)
        self.assertIn("wechat_send", ms._HANDLERS)
        self.assertEqual(len(names), 26)

        fake_result = {"ok": True, "window": "WeChat", "method": "api",
                       "send_method": "uia", "input_verified": True,
                       "sent_verified": True,
                       "timings_ms": {"total_ms": 5.0}, "total_ms": 5.0}
        fake_module = types.SimpleNamespace(
            send_message=lambda *a, **k: fake_result)
        real_import = ms._import

        def patched_import(name):
            if name == "send_message":
                return fake_module
            return real_import(name)

        with mock.patch.object(ms, "_import", patched_import):
            response = ms._handle_request({
                "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {"name": "chat_send_message",
                           "arguments": {"window": "WeChat",
                                         "text": "hello",
                                         "profile": "fast"}},
            })
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["timings_ms"]["total_ms"], 5.0)
        self.assertFalse(response["result"]["isError"])

    def test_every_mcp_result_carries_timings(self):
        import mcp_server as ms

        # A handler result without timings must gain them from the
        # tools/call wrapper (handler wall time).
        fake_module = types.SimpleNamespace(
            send_message=lambda *a, **k: {"ok": True, "window": "WeChat"})
        real_import = ms._import

        def patched_import(name):
            if name == "send_message":
                return fake_module
            return real_import(name)

        with mock.patch.object(ms, "_import", patched_import):
            response = ms._handle_request({
                "jsonrpc": "2.0", "id": 8, "method": "tools/call",
                "params": {"name": "chat_send_message",
                           "arguments": {"window": "WeChat",
                                         "text": "hello"}},
            })
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertIn("timings_ms", payload)
        self.assertIn("total_ms", payload)
        self.assertGreaterEqual(payload["total_ms"], 0)

    def test_audit_event_records_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.jsonl"
            config = {"audit": {"enabled": True, "path": str(path)}}
            self.assertTrue(cfg.record_audit_event(
                "chat_send_message", {"window": "WeChat", "text": "hello"},
                {"ok": True}, config=config, duration_ms=412.3))
            entry = json.loads(path.read_text(encoding="utf-8").strip())
            self.assertEqual(entry["action"], "chat_send_message")
            self.assertEqual(entry["duration_ms"], 412.3)
            # The message text itself is redacted in the audit log.
            self.assertNotIn("hello", json.dumps(entry))


# ======================================================================
# CLI
# ======================================================================
class TestSendCli(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "Linux-only behaviour")
    def test_send_on_linux_returns_a_json_error_not_a_traceback(self):
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "desktop_automation.py"),
             "send", "WeChat", "hello", "--profile", "fast"],
            capture_output=True, text=True, cwd=str(REPO_ROOT))
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertFalse(result["ok"])
        self.assertIn("timings_ms", result)

    def test_send_help_lists_the_profile_option(self):
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "desktop_automation.py"),
             "send", "--help"],
            capture_output=True, text=True, cwd=str(REPO_ROOT))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--profile", proc.stdout)


if __name__ == "__main__":
    unittest.main()
