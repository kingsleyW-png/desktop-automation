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
        self.assertIn("ui_check", expected)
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


# Windows-only: skip cleanly on Linux
class TestWindowsOnly(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32",
                         "needs real Windows Win32 APIs")
    def test_doctor_dpi_aware_is_bool_on_windows(self):
        self.assertIsInstance(da.doctor()["dpi_aware"], bool)


if __name__ == "__main__":
    unittest.main()
