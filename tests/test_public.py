"""Public / machine-readable interface tests for desktop-automation.

Runs on Linux (no Windows / real hardware needed):
    python -m unittest discover -s tests -v
    python -m unittest tests.test_public -v

Mocking follows tests/test_precision.py: Windows-only dependencies
(psutil / pyautogui / pyperclip) are stubbed in sys.modules before
the repo modules are imported, and ctypes.windll is faked on Linux.
"""

import ctypes
import importlib.util
import io
import json
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

# --- Repo root on sys.path (discover -s tests leaves it out) ------------
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

# --- Mock Windows-only deps before importing repo modules ----------------
psutil_mock = mock.MagicMock(name="psutil")
pyautogui_mock = mock.MagicMock(name="pyautogui")
pyperclip_mock = mock.MagicMock(name="pyperclip")
sys.modules.setdefault("psutil", psutil_mock)
sys.modules.setdefault("pyautogui", pyautogui_mock)
sys.modules.setdefault("pyperclip", pyperclip_mock)

_fake_user32 = mock.MagicMock(name="user32")
if not hasattr(ctypes, "windll"):
    ctypes.windll = types.SimpleNamespace(user32=_fake_user32)

import config as cfg  # noqa: E402
import desktop_automation as da  # noqa: E402
import ui_detect as ud  # noqa: E402


# ======================================================================
# config.py
# ======================================================================
class TestConfig(unittest.TestCase):
    def test_defaults_when_no_config_file(self):
        missing = Path(tempfile.mkdtemp()) / "no-such-config.json"
        out = cfg.load_config(path=missing)
        self.assertEqual(out["protected_dirs"], cfg._defaults()["protected_dirs"])
        self.assertEqual(out["require_confirm_actions"], ["trash", "delete"])
        self.assertEqual(
            out["colour_thresholds"]["wechat_green"],
            {"r_max": 100, "g_min": 150, "b_max": 170},
        )
        self.assertEqual(
            out["colour_thresholds"]["emoji_yellow"],
            {"r_min": 190, "g_min": 120, "g_max": 235, "b_max": 140,
             "r_gt_g": True},
        )
        self.assertEqual(out["verify_region"]["min_proportion"], 0.005)
        self.assertEqual(out["trash"]["batch_limit"], 10)
        # Missing file is reported, not fatal.
        self.assertIsNotNone(out["warning"])
        self.assertIn("not found", out["warning"])

    def test_loads_overrides_from_temp_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({
                "protected_dirs": ["/tmp/vault"],
                "require_confirm_actions": ["trash"],
                "colour_thresholds": {
                    "wechat_green": {"r_max": 90, "g_min": 160, "b_max": 150},
                },
                "verify_region": {"min_proportion": 0.02},
                "trash": {"batch_limit": 3},
                "allowed_apps": ["WeChat"],
            }), encoding="utf-8")
            out = cfg.load_config(path=path)
            self.assertIsNone(out["warning"])
            self.assertEqual(out["protected_dirs"], ["/tmp/vault"])
            self.assertEqual(out["require_confirm_actions"], ["trash"])
            # Deep merge: overridden green, untouched yellow default.
            self.assertEqual(
                out["colour_thresholds"]["wechat_green"],
                {"r_max": 90, "g_min": 160, "b_max": 150},
            )
            self.assertEqual(
                out["colour_thresholds"]["emoji_yellow"]["r_min"], 190)
            self.assertEqual(out["verify_region"]["min_proportion"], 0.02)
            self.assertEqual(out["trash"]["batch_limit"], 3)
            self.assertEqual(out["allowed_apps"], ["WeChat"])

    def test_malformed_config_returns_defaults_with_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("{not valid json", encoding="utf-8")
            out = cfg.load_config(path=path)
            self.assertEqual(out["trash"]["batch_limit"], 10)
            self.assertIsNotNone(out["warning"])
            # A JSON array instead of an object is also handled.
            path.write_text("[1, 2, 3]", encoding="utf-8")
            out2 = cfg.load_config(path=path)
            self.assertEqual(out2["trash"]["batch_limit"], 10)
            self.assertIsNotNone(out2["warning"])

    def test_wrongly_typed_values_fall_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({
                "protected_dirs": "not-a-list",
                "trash": {"batch_limit": "ten"},
            }), encoding="utf-8")
            out = cfg.load_config(path=path)
            self.assertIsInstance(out["protected_dirs"], list)
            self.assertEqual(out["trash"]["batch_limit"], 10)
            self.assertIsNotNone(out["warning"])

    def test_get_config_is_cached(self):
        cfg.clear_config_cache()
        try:
            first = cfg.get_config()
            second = cfg.get_config()
            self.assertIs(first, second)
        finally:
            cfg.clear_config_cache()

    def test_example_config_is_valid_json(self):
        example = REPO_ROOT / "config.example.json"
        data = json.loads(example.read_text(encoding="utf-8"))
        self.assertIn("_comment", data)
        self.assertIn("protected_dirs", data)
        self.assertIn("require_confirm_actions", data)
        self.assertIn("colour_thresholds", data)
        self.assertIn("verify_region", data)
        self.assertIn("trash", data)
        self.assertIn("allowed_apps", data)
        self.assertIn("dpi", data)
        # The example must itself load cleanly as a config.
        out = cfg.load_config(path=example)
        self.assertIsNone(out["warning"])
        self.assertEqual(out["allowed_apps"], ["WeChat"])


# ======================================================================
# ui_detect: config defaults (no config.json in the repo)
# ======================================================================
class TestUiDetectConfigDefaults(unittest.TestCase):
    def test_threshold_constants_equal_legacy_defaults(self):
        self.assertEqual(
            ud.WECHAT_GREEN, {"r_max": 100, "g_min": 150, "b_max": 170})
        self.assertEqual(
            ud.EMOJI_YELLOW,
            {"r_min": 190, "g_min": 120, "g_max": 235, "b_max": 140,
             "r_gt_g": True},
        )
        self.assertEqual(ud.VERIFY_CONTENT_FRACTION, 0.005)
        self.assertIs(ud.COLORS["green"], ud.WECHAT_GREEN)
        self.assertIs(ud.COLORS["yellow"], ud.EMOJI_YELLOW)


# ======================================================================
# desktop_automation: doctor
# ======================================================================
class TestDoctor(unittest.TestCase):
    EXPECTED_KEYS = {
        "ok", "python_version", "python_ok", "packages",
        "dpi_aware", "scripts_present", "config_present",
    }

    def test_doctor_returns_expected_keys(self):
        report = da.doctor()
        self.assertEqual(set(report.keys()), self.EXPECTED_KEYS)
        self.assertIsInstance(report["ok"], bool)
        self.assertIsInstance(report["python_ok"], bool)
        self.assertTrue(report["python_ok"])  # Python 3.12 on this machine
        self.assertEqual(report["python_version"], sys.version.split()[0])
        self.assertIsInstance(report["packages"], dict)
        for name in da.REQUIRED_PACKAGES:
            self.assertIn(name, report["packages"])
            self.assertIsInstance(report["packages"][name], bool)
        self.assertIsInstance(report["scripts_present"], dict)
        for name in da.EXPECTED_SCRIPTS:
            self.assertIn(name, report["scripts_present"])
        self.assertIsInstance(report["config_present"], bool)
        # DPI awareness is unavailable on non-Windows.
        if sys.platform != "win32":
            self.assertIsNone(report["dpi_aware"])

    def test_doctor_reports_missing_package(self):
        orig_find_spec = importlib.util.find_spec

        def fake_find_spec(name, *args, **kwargs):
            if name == "pyautogui":
                return None
            return orig_find_spec(name, *args, **kwargs)

        with mock.patch.object(importlib.util, "find_spec",
                               side_effect=fake_find_spec):
            report = da.doctor()
        self.assertFalse(report["packages"]["pyautogui"])
        self.assertFalse(report["ok"])

    def test_doctor_cli_prints_json(self):
        buf = io.StringIO()
        with mock.patch.object(
                sys, "argv", ["desktop_automation.py", "doctor"]), \
                redirect_stdout(buf):
            da.main()
        report = json.loads(buf.getvalue())
        self.assertEqual(set(report.keys()), self.EXPECTED_KEYS)

    def test_doctor_cli_never_prints_traceback_on_error(self):
        buf = io.StringIO()
        with mock.patch.object(da, "doctor",
                               side_effect=RuntimeError("boom")), \
                mock.patch.object(
                    sys, "argv", ["desktop_automation.py", "doctor"]), \
                redirect_stdout(buf):
            with self.assertRaises(SystemExit) as ctx:
                da.main()
        self.assertEqual(ctx.exception.code, 2)
        report = json.loads(buf.getvalue())
        self.assertFalse(report["ok"])
        self.assertIn("boom", report["error"])
        self.assertNotIn("Traceback", buf.getvalue())


# ======================================================================
# desktop_automation: trash honours config.json protected dirs / limit
# ======================================================================
class TestTrashConfigWiring(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = Path(tempfile.mkdtemp())
        self._orig_has_trash = da.HAS_TRASH
        self._orig_send2trash = getattr(da, "send2trash", None)
        self._orig_config_path = da._CONFIG_PATH
        da.HAS_TRASH = True
        self.send2trash = mock.Mock()
        da.send2trash = self.send2trash
        # A config file in a temp dir, pointed at via _CONFIG_PATH.
        self.vault = self.tmp / "vault"
        self.vault.mkdir()
        self.cfg_path = self.tmp / "config.json"
        self.cfg_path.write_text(json.dumps({
            "protected_dirs": [str(self.vault)],
            "trash": {"batch_limit": 2},
        }), encoding="utf-8")
        da._CONFIG_PATH = self.cfg_path

    def tearDown(self):
        import shutil

        da.HAS_TRASH = self._orig_has_trash
        if self._orig_send2trash is None:
            delattr(da, "send2trash")
        else:
            da.send2trash = self._orig_send2trash
        da._CONFIG_PATH = self._orig_config_path
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_config_protected_dir_needs_allow_protected(self):
        victim = self.vault / "secret.txt"
        victim.write_bytes(b"s")
        out = da.move_to_trash([str(victim)], confirmed=True)
        self.assertEqual(out["success"], [])
        self.assertIn("allow-protected", out["failed"][0]["reason"])
        self.send2trash.assert_not_called()
        out2 = da.move_to_trash([str(victim)], confirmed=True,
                                allow_protected=True)
        self.assertEqual(out2["success"], [str(victim)])

    def test_config_batch_limit(self):
        paths = []
        for i in range(3):
            p = self.tmp / f"f{i}.txt"
            p.write_bytes(b"x")
            paths.append(str(p))
        out = da.move_to_trash(paths, confirmed=True)
        self.assertIn("error", out)
        self.assertIn("2", out["error"])  # config limit, not the default 10
        self.send2trash.assert_not_called()


# ======================================================================
# tools.json / mcp_server.py
# ======================================================================
class TestSiblingArtifacts(unittest.TestCase):
    def test_tools_json_is_valid_when_present(self):
        path = REPO_ROOT / "tools.json"
        self.assertTrue(path.exists())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertIsInstance(data, dict)
        self.assertIn("tools", data)

    def test_mcp_server_tools_list_matches_tools_json(self):
        import mcp_server as ms

        ms._TOOLS_CACHE = None
        tools = ms.list_tools()
        self.assertIsInstance(tools, list)
        manifest = json.loads(
            (REPO_ROOT / "tools.json").read_text(encoding="utf-8")
        )
        expected = [
            t["name"] for t in manifest["tools"] if t.get("mcp_exposed")
        ]
        self.assertEqual([t["name"] for t in tools], expected)
        self.assertEqual(len(expected), 26)
        for required_tool in (
            "ui_check", "ui_snapshot", "ui_click_element", "ui_activate",
            "ui_wait", "keyboard_hotkey", "mouse_doubleclick", "mouse_rightclick",
            "chat_send_message", "wechat_send",
        ):
            self.assertIn(required_tool, expected)
        # Every exposed tool must have a registered handler.
        for name in expected:
            self.assertIn(name, ms._HANDLERS)

    def test_mcp_server_initialize_and_ping(self):
        import mcp_server as ms

        init = ms._handle_request({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        })
        self.assertEqual(init["id"], 1)
        self.assertEqual(init["result"]["serverInfo"]["name"], "desktop-automation")
        ping = ms._handle_request({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(ping["result"], {})

    def test_mcp_server_mouse_dry_run_is_not_error(self):
        import mcp_server as ms

        pyautogui_mock.position.return_value = (10, 10)
        with mock.patch("dpi_utils.virtual_screen",
                        return_value=(0, 0, 1920, 1080)):
            resp = ms._handle_request({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {
                    "name": "mouse_move",
                    "arguments": {"x": 500, "y": 500, "dry_run": True},
                },
            })
        self.assertFalse(resp["result"]["isError"])
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["dry_run"])
        self.assertNotIn("error", payload)

    def test_mcp_server_ui_check_tool(self):
        if importlib.util.find_spec("PIL") is None:
            self.skipTest("Pillow is not installed")
        import mcp_server as ms
        from PIL import Image, ImageDraw

        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "shot.png"
            img = Image.new("RGB", (100, 100), "white")
            ImageDraw.Draw(img).rectangle([10, 10, 40, 40], fill=(20, 20, 20))
            img.save(img_path)
            resp = ms._handle_request({
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {
                    "name": "ui_check",
                    "arguments": {
                        "image": str(img_path),
                        "box": "0,0,100,100",
                    },
                },
            })
        self.assertFalse(resp["result"]["isError"])
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["mode"], "content")

    def test_mcp_server_unknown_tool_returns_rpc_error(self):
        import mcp_server as ms

        resp = ms._handle_request({
            "jsonrpc": "2.0", "id": 5, "method": "tools/call",
            "params": {"name": "no_such_tool", "arguments": {}},
        })
        self.assertEqual(resp["error"]["code"], -32602)

    def test_mcp_server_keyboard_hotkey_dry_run_and_blocked(self):
        import mcp_server as ms

        resp_ok = ms._handle_request({
            "jsonrpc": "2.0", "id": 6, "method": "tools/call",
            "params": {
                "name": "keyboard_hotkey",
                "arguments": {"keys": ["ctrl", "l"], "dry_run": True},
            },
        })
        self.assertFalse(resp_ok["result"]["isError"])
        payload_ok = json.loads(resp_ok["result"]["content"][0]["text"])
        self.assertTrue(payload_ok["ok"])
        self.assertEqual(payload_ok["keys"], ["ctrl", "l"])

        resp_blk = ms._handle_request({
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {
                "name": "keyboard_hotkey",
                "arguments": {"keys": ["ctrl", "alt", "delete"]},
            },
        })
        self.assertTrue(resp_blk["result"]["isError"])
        payload_blk = json.loads(resp_blk["result"]["content"][0]["text"])
        self.assertFalse(payload_blk["ok"])
        self.assertIn("blocked", payload_blk["error"])


# ======================================================================
# v0.3.0: allowed_apps allowlist & JSONL audit log
# ======================================================================
class TestAllowedAppsAndAudit(unittest.TestCase):
    def test_allowed_apps_empty_allows_everything(self):
        ok, reason = cfg.check_allowed_app("Anything", config={"allowed_apps": []})
        self.assertTrue(ok)
        self.assertIsNone(reason)

    def test_allowed_apps_enforced_case_insensitive(self):
        policy = {"allowed_apps": ["Chrome", "Notepad"]}
        ok, _ = cfg.check_allowed_app("Google Chrome - Example", config=policy)
        self.assertTrue(ok)
        ok2, reason = cfg.check_allowed_app("Bank Vault", config=policy)
        self.assertFalse(ok2)
        self.assertIn("allowed_apps", reason)

    def test_audit_log_writes_and_redacts_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "audit.jsonl"
            audit_cfg = {"audit": {"enabled": True, "path": str(log_path)}}
            wrote = cfg.record_audit_event(
                "keyboard_write",
                {"keyword": "Notepad", "text": "super secret"},
                {"ok": True},
                config=audit_cfg,
            )
            self.assertTrue(wrote)
            lines = log_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)
            rec = json.loads(lines[0])
            self.assertEqual(rec["action"], "keyboard_write")
            self.assertTrue(rec["ok"])
            self.assertNotIn("super secret", rec["params"]["text"])
            self.assertIn("redacted", rec["params"]["text"])

    def test_audit_log_disabled_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "audit.jsonl"
            wrote = cfg.record_audit_event(
                "sysinfo", {}, {"ok": True},
                config={"audit": {"enabled": False, "path": str(log_path)}},
            )
            self.assertFalse(wrote)
            self.assertFalse(log_path.exists())


# ======================================================================
# v0.3.0: keyboard_input.hotkey
# ======================================================================
class TestKeyboardHotkey(unittest.TestCase):
    def test_blocked_combos_rejected(self):
        import keyboard_input as ki

        for combo in (["ctrl", "alt", "delete"], ["win", "l"]):
            out = ki.hotkey(combo)
            self.assertFalse(out["ok"])
            self.assertIn("blocked", out["error"])

    def test_single_key_and_combo_dispatch(self):
        import keyboard_input as ki

        fake_pg = mock.MagicMock(name="fake_pyautogui")
        fake_u = mock.MagicMock(name="fake_user32")
        fake_u.GetForegroundWindow.return_value = 99
        fake_u.GetWindowTextLengthW.return_value = 0
        with mock.patch.object(ki, "pyautogui", fake_pg), \
                mock.patch.object(ki, "u", fake_u), \
                mock.patch.object(ki, "_check_allowed_app", return_value=(True, None)):
            out1 = ki.hotkey(["enter"])
            out2 = ki.hotkey(["ctrl", "l"])
        self.assertTrue(out1["ok"])
        self.assertTrue(out2["ok"])
        fake_pg.press.assert_called_once_with("enter")
        fake_pg.hotkey.assert_called_once_with("ctrl", "l")


# ======================================================================
# v0.3.0: uia_inspector (UIA tree walk, browser DOM, SoM, perception guard)
# ======================================================================
class _FakeRect:
    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom


class _FakeUiaCtrl:
    def __init__(self, ctype, name="", aid="", cls="", rect=(0, 0, 100, 40),
                 enabled=True, focused=False, offscreen=False, children=None):
        self.ControlTypeName = ctype
        self.Name = name
        self.AutomationId = aid
        self.ClassName = cls
        self.BoundingRectangle = _FakeRect(*rect) if rect else None
        self.IsEnabled = enabled
        self.HasKeyboardFocus = focused
        self.IsOffscreen = offscreen
        self._children = list(children or [])

    def GetChildren(self):
        return self._children


class TestUiaInspector(unittest.TestCase):
    def test_browser_dom_root_and_element_collection(self):
        import uia_inspector as uia

        btn_search = _FakeUiaCtrl("ButtonControl", "Search", rect=(100, 120, 180, 150))
        edit_box = _FakeUiaCtrl("EditControl", "Query", rect=(10, 120, 95, 150))
        hidden = _FakeUiaCtrl("ButtonControl", "Hidden", rect=(10, 10, 50, 30), offscreen=True)
        dom = _FakeUiaCtrl(
            "DocumentControl", "Example Page", aid="RootWebArea",
            rect=(0, 80, 1000, 800), children=[edit_box, btn_search, hidden],
        )
        chrome_tab = _FakeUiaCtrl("TabItemControl", "Tab 1", rect=(10, 10, 120, 40))
        root = _FakeUiaCtrl(
            "WindowControl", "Chrome", rect=(0, 0, 1000, 800),
            children=[chrome_tab, dom],
        )

        found_dom = uia._find_browser_dom_root(root)
        self.assertIs(found_dom, dom)
        elements, truncated = uia._collect_uia_elements(
            found_dom, [0, 0, 1000, 800], max_depth=8, max_elements=50
        )
        self.assertFalse(truncated)
        self.assertEqual([e["name"] for e in elements], ["Query", "Search"])
        self.assertEqual(elements[0]["id"], 1)
        self.assertEqual(elements[1]["center"], [140, 135])

    def test_annotate_elements_writes_som_image(self):
        if importlib.util.find_spec("PIL") is None:
            self.skipTest("Pillow is not installed")
        import uia_inspector as uia
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "som.png"
            img = Image.new("RGB", (300, 200), "white")
            saved = uia.annotate_elements(
                img,
                [{"id": 1, "control_type": "ButtonControl", "rect": [20, 30, 120, 70]}],
                out_path,
            )
            self.assertTrue(Path(saved).exists())
            with self.assertRaises(ValueError):
                uia.annotate_elements(img, [], Path(tmp) / "bad.gif")

    def test_click_element_perception_guard_aborts_on_drift_and_disabled(self):
        import uia_inspector as uia

        live_snap = {
            "ok": True,
            "window": {"hwnd": 42, "title": "Chrome"},
            "elements": [
                {
                    "id": 1, "name": "Submit", "control_type": "ButtonControl",
                    "rect": [500, 500, 600, 540], "center": [550, 520],
                    "enabled": True, "focused": False,
                },
                {
                    "id": 2, "name": "DisabledBtn", "control_type": "ButtonControl",
                    "rect": [100, 100, 200, 140], "center": [150, 120],
                    "enabled": False, "focused": False,
                },
            ],
        }
        with mock.patch.object(uia, "_resolve_target_window",
                               return_value=(42, {"hwnd": 42, "title": "Chrome"}, None)), \
                mock.patch.object(uia, "check_allowed_app", return_value=(True, None)), \
                mock.patch.object(uia, "snapshot", return_value=live_snap), \
                mock.patch("dpi_utils.virtual_screen", return_value=(0, 0, 1920, 1080)):
            # 1. Drift > 20px -> aborted before clicking
            out_drift = uia.click_element(
                "Chrome", element_id=1, expected_rect=[100, 100, 200, 140],
                max_drift_px=20, dry_run=True,
            )
            self.assertFalse(out_drift["ok"])
            self.assertTrue(out_drift["drift_detected"])
            # 2. Disabled element -> refused
            out_dis = uia.click_element("Chrome", element_id=2, dry_run=True)
            self.assertFalse(out_dis["ok"])
            self.assertIn("disabled", out_dis["error"])
            # 3. Matching rect within tolerance -> dry_run succeeds
            out_ok = uia.click_element(
                "Chrome", name="Submit", expected_rect=[502, 500, 602, 540],
                max_drift_px=20, dry_run=True,
            )
            self.assertTrue(out_ok["ok"])
            self.assertEqual(out_ok["element"]["id"], 1)


# Windows-only: skip cleanly on Linux
class TestWindowsOnly(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32",
                         "needs real Windows Win32 APIs")
    def test_doctor_dpi_aware_is_bool_on_windows(self):
        self.assertIsInstance(da.doctor()["dpi_aware"], bool)


if __name__ == "__main__":
    unittest.main()
