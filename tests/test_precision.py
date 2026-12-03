"""desktop-automation 精度补丁的单元测试。

可在 Linux 上运行（不需要 Windows / pyautogui / psutil）：
    python -m unittest discover -s tests -v

做法：在导入仓库模块之前，先把 Windows 专属依赖塞进 sys.modules：
- psutil / pyautogui / pyperclip 用 MagicMock 代替（本机未安装，
  且测试本来就只测逻辑，不测真实硬件）；
- ctypes.windll 在 Linux 上不存在，用一个 fake user32 代替，
  这样 ui_detect / keyboard_input 才能导入（只测不调用
  WINFUNCTYPE 的纯逻辑函数）。
真正需要 Windows 的用例用 unittest.skipUnless(sys.platform == "win32")
跳过，不伪装成已通过。
"""

import ctypes
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

# --- 仓库根目录进 sys.path（discover -s tests 时根目录不在 path 上）---
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

# --- 先 mock，再导入仓库模块 -------------------------------------------
psutil_mock = mock.MagicMock(name="psutil")
pyautogui_mock = mock.MagicMock(name="pyautogui")
pyperclip_mock = mock.MagicMock(name="pyperclip")
sys.modules.setdefault("psutil", psutil_mock)
sys.modules.setdefault("pyautogui", pyautogui_mock)
sys.modules.setdefault("pyperclip", pyperclip_mock)

# psutil 的异常类必须是真异常类，否则 except / raise 在 mock 上会失败。
class _FakeNoSuchProcess(Exception):
    pass


class _FakeAccessDenied(Exception):
    pass


class _FakeZombieProcess(Exception):
    pass


psutil_mock.NoSuchProcess = _FakeNoSuchProcess
psutil_mock.AccessDenied = _FakeAccessDenied
psutil_mock.ZombieProcess = _FakeZombieProcess

# fake Win32 user32：只满足模块顶层的 argtypes/restype 赋值。
_fake_user32 = mock.MagicMock(name="user32")
if not hasattr(ctypes, "windll"):
    ctypes.windll = types.SimpleNamespace(user32=_fake_user32)

# pyautogui 默认行为：1920x1080 主屏，鼠标在 (100, 200)。
pyautogui_mock.size.return_value = (1920, 1080)
pyautogui_mock.position.return_value = (100, 200)

import desktop_automation as da  # noqa: E402
import detached_launcher as dl  # noqa: E402
import dpi_utils as du  # noqa: E402
import keyboard_input as ki  # noqa: E402
import mouse_controller as mc  # noqa: E402
import ui_detect as ud  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402


def _make_image(w, h, color="white"):
    return Image.new("RGB", (w, h), color)


# ======================================================================
# desktop_automation: scan
# ======================================================================
class TestScan(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(__import__("tempfile").mkdtemp())
        (self.tmp / "a.txt").write_bytes(b"x" * 10)
        (self.tmp / "b.log").write_bytes(b"y" * 20)
        (self.tmp / "c.md").write_bytes(b"z" * 5)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ext_without_dot_is_normalised(self):
        # "txt"（无前导点）应与 ".txt" 等价。
        out = da.scan_directory(str(self.tmp), ["txt"])
        self.assertEqual([f["path"] for f in out["files"]],
                         [str(self.tmp / "a.txt")])

    def test_ext_case_insensitive(self):
        out = da.scan_directory(str(self.tmp), [".LOG"])
        self.assertEqual(len(out["files"]), 1)
        self.assertTrue(out["files"][0]["path"].endswith("b.log"))

    def test_limit_default_and_explicit(self):
        out = da.scan_directory(str(self.tmp))
        self.assertEqual(out["limit"], 500)
        self.assertFalse(out["truncated"])
        out2 = da.scan_directory(str(self.tmp), limit=2)
        self.assertEqual(out2["count"], 2)
        self.assertTrue(out2["truncated"])
        # 按大小降序取前 2：b.log(20) > a.txt(10)。
        self.assertEqual(out2["files"][0]["size_bytes"], 20)
        self.assertEqual(out2["files"][1]["size_bytes"], 10)

    def test_non_recursive(self):
        sub = self.tmp / "sub"
        sub.mkdir()
        (sub / "inner.txt").write_bytes(b"q" * 100)
        out = da.scan_directory(str(self.tmp), ["txt"])
        self.assertFalse(out["recursive"])
        self.assertEqual(len(out["files"]), 1)  # 不进入子目录

    def test_stat_failure_is_reported_as_skipped(self):
        (self.tmp / "bad.txt").write_bytes(b"bad")
        orig_stat = Path.stat

        def fake_stat(self, *args, **kwargs):
            # Path.exists() 会以 follow_symlinks=... 调用 stat，须透传。
            if self.name == "bad.txt":
                raise OSError("permission denied")
            return orig_stat(self, *args, **kwargs)

        with mock.patch.object(Path, "stat", autospec=True,
                               side_effect=fake_stat):
            out = da.scan_directory(str(self.tmp))
        self.assertEqual(len(out["files"]), 3)
        self.assertEqual(len(out["skipped"]), 1)
        self.assertIn("bad.txt", out["skipped"][0]["path"])

    def test_missing_and_not_a_dir(self):
        self.assertIn("error", da.scan_directory(str(self.tmp / "nope")))
        self.assertIn("error",
                      da.scan_directory(str(self.tmp / "a.txt")))


# ======================================================================
# desktop_automation: trash
# ======================================================================
class TestTrash(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = Path(tempfile.mkdtemp())
        self._orig_has_trash = da.HAS_TRASH
        self._orig_send2trash = getattr(da, "send2trash", None)
        self._orig_protected = da.PROTECTED_DIRS
        da.HAS_TRASH = True
        self.send2trash = mock.Mock()
        da.send2trash = self.send2trash

    def tearDown(self):
        import shutil

        da.HAS_TRASH = self._orig_has_trash
        if self._orig_send2trash is None:
            delattr(da, "send2trash")
        else:
            da.send2trash = self._orig_send2trash
        da.PROTECTED_DIRS = self._orig_protected
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _file(self, name="f.txt", content=b"hi"):
        p = self.tmp / name
        p.write_bytes(content)
        return p

    def test_success_and_missing(self):
        good = self._file()
        out = da.move_to_trash([str(good), str(self.tmp / "gone.txt")],
                               confirmed=True)
        self.assertEqual(out["success"], [str(good)])
        self.assertEqual(len(out["failed"]), 1)
        self.send2trash.assert_called_once_with(str(good))

    def test_requires_yes(self):
        out = da.move_to_trash([str(self._file())], confirmed=False)
        self.assertIn("error", out)
        self.send2trash.assert_not_called()

    def test_batch_limit(self):
        paths = [str(self._file(f"f{i}.txt")) for i in range(11)]
        out = da.move_to_trash(paths, confirmed=True)
        self.assertIn("error", out)
        self.send2trash.assert_not_called()

    def test_symlink_rejected_outright(self):
        target = self._file("target.txt")
        link = self.tmp / "link.txt"
        created_real_link = False
        try:
            link.symlink_to(target)
            created_real_link = True
        except OSError:
            # Windows 上无管理员/开发者模式权限时无法创建真实符号链接，
            # 改用 patch Path.is_symlink 模拟链接路径，同样验证拒绝逻辑。
            link.write_bytes(b"placeholder")
        if created_real_link:
            out = da.move_to_trash([str(link)], confirmed=True)
        else:
            orig_is_symlink = Path.is_symlink

            def fake_is_symlink(p):
                if p.name == "link.txt":
                    return True
                return orig_is_symlink(p)

            with mock.patch.object(Path, "is_symlink", autospec=True,
                                   side_effect=fake_is_symlink):
                out = da.move_to_trash([str(link)], confirmed=True)
        self.assertEqual(out["success"], [])
        self.assertIn("符号链接", out["failed"][0]["reason"])
        self.send2trash.assert_not_called()
        self.assertTrue(target.exists())  # 链接目标未被动

    def test_directory_rejected(self):
        out = da.move_to_trash([str(self.tmp)], confirmed=True)
        self.assertIn("目录", out["failed"][0]["reason"])
        self.send2trash.assert_not_called()

    def test_protected_file_needs_allow_protected(self):
        protected = self.tmp / "vault"
        protected.mkdir()
        da.PROTECTED_DIRS = {protected}
        victim = protected / "secret.txt"
        victim.write_bytes(b"s")
        out = da.move_to_trash([str(victim)], confirmed=True)
        self.assertEqual(out["success"], [])
        self.assertIn("allow-protected", out["failed"][0]["reason"])
        self.send2trash.assert_not_called()
        out2 = da.move_to_trash([str(victim)], confirmed=True,
                                allow_protected=True)
        self.assertEqual(out2["success"], [str(victim)])

    def test_protected_dir_itself_rejected(self):
        protected = self.tmp / "vault"
        protected.mkdir()
        da.PROTECTED_DIRS = {protected}
        out = da.move_to_trash([str(protected)], confirmed=True,
                               allow_protected=True)
        self.assertEqual(out["success"], [])
        self.assertIn("受保护目录", out["failed"][0]["reason"])

    def test_home_protects_top_level_only_not_nested_temp(self):
        home = Path.home().resolve()
        da.PROTECTED_DIRS = {home, home / "Desktop"}
        nested = self._file("nested.txt")
        # 位于 home 下的深层临时目录不应被误判为受保护目录。
        self.assertFalse(da._is_under_protected(nested.resolve(), da._effective_protected_dirs()))
        # 但 home 直属文件和 Desktop 子树仍受保护。
        self.assertTrue(da._is_under_protected(home / "direct.txt", da._effective_protected_dirs()))
        self.assertTrue(da._is_under_protected(home / "Desktop" / "sub" / "a.txt", da._effective_protected_dirs()))

    def test_dry_run_lists_without_trashing(self):
        good = self._file()
        with self.assertLogs("desktop_automation", level="INFO") as logs:
            out = da.move_to_trash([str(good)], confirmed=False,
                                   dry_run=True)
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["would_trash"], [str(good)])
        self.assertEqual(out["success"], [])
        self.send2trash.assert_not_called()
        self.assertTrue(good.exists())
        # 删除前记录了解析后的路径。
        self.assertTrue(any(str(good) in line for line in logs.output))


# ======================================================================
# desktop_automation: screenshot / sysinfo / clipboard
# ======================================================================
class TestScreenshot(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = Path(tempfile.mkdtemp())
        self.image = mock.MagicMock(name="screenshot-image")
        pyautogui_mock.screenshot.reset_mock()
        pyautogui_mock.screenshot.return_value = self.image

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_png_ok(self):
        out = da.take_screenshot(str(self.tmp / "shot.png"))
        self.assertTrue(out.endswith("shot.png"))
        self.image.save.assert_called_once()

    def test_bad_suffix_rejected(self):
        for bad in ["shot.gif", "shot.jpeg", "shot"]:
            with self.assertRaises(ValueError, msg=bad):
                da.take_screenshot(str(self.tmp / bad))
        pyautogui_mock.screenshot.assert_not_called()

    def test_region_passed_through(self):
        da.take_screenshot(str(self.tmp / "s.jpg"),
                           region="10,20,30,40")
        pyautogui_mock.screenshot.assert_called_once_with(
            region=(10, 20, 30, 40))

    def test_region_invalid(self):
        with self.assertRaises(ValueError):
            da.take_screenshot(str(self.tmp / "s.png"),
                               region="10,20,0,40")
        with self.assertRaises(ValueError):
            da.take_screenshot(str(self.tmp / "s.png"), region="10,20")

    def test_monitor_zero_ok_other_rejected_on_linux(self):
        da.take_screenshot(str(self.tmp / "s.bmp"), monitor=0)
        with self.assertRaises(ValueError):
            da.take_screenshot(str(self.tmp / "s.bmp"), monitor=5)
        with self.assertRaises(ValueError):
            da.take_screenshot(str(self.tmp / "s.bmp"), monitor=-1)


class TestSysinfoClipboard(unittest.TestCase):
    def setUp(self):
        psutil_mock.reset_mock()
        from types import SimpleNamespace

        psutil_mock.virtual_memory.return_value = SimpleNamespace(
            total=8 * 1024**3, percent=50.0)
        psutil_mock.disk_usage.return_value = SimpleNamespace(
            total=512 * 1024**3, percent=25.0)
        psutil_mock.cpu_percent.return_value = 12.5
        pyperclip_mock.reset_mock()

    def test_sysinfo_uses_home_drive(self):
        out = da.system_info()
        self.assertEqual(out["memory_total_gb"], 8.0)
        self.assertEqual(out["disk_total_gb"], 512.0)
        # 磁盘用量取 Path.home() 所在驱动器（Linux 上为 "/"）。
        psutil_mock.disk_usage.assert_called_once_with(Path.home().anchor)

    def test_clip_get_ok_and_empty(self):
        pyperclip_mock.paste.return_value = "hello"
        self.assertEqual(da.clip_get(), {"ok": True, "text": "hello"})
        pyperclip_mock.paste.return_value = ""
        out = da.clip_get()
        self.assertEqual(out, {"ok": False, "error": "clipboard empty"})

    def test_clip_locked_returns_json_error(self):
        pyperclip_mock.paste.side_effect = Exception("clipboard locked")
        out = da.clip_get()
        self.assertFalse(out["ok"])
        self.assertIn("locked", out["error"])
        pyperclip_mock.paste.side_effect = None
        pyperclip_mock.copy.side_effect = Exception("clipboard locked")
        out = da.clip_set("x")
        self.assertFalse(out["ok"])
        self.assertIn("locked", out["error"])
        pyperclip_mock.copy.side_effect = None

    def test_clip_set_ok(self):
        pyperclip_mock.copy.return_value = None
        out = da.clip_set("abc")
        self.assertTrue(out["ok"])
        self.assertIn("3", out["message"])


# ======================================================================
# desktop_automation: mouse forwarding via subprocess
# ======================================================================
class TestMouseForwarding(unittest.TestCase):
    def test_forwards_and_propagates_exit_code(self):
        script = REPO_ROOT / "mouse_controller.py"
        fake_run = mock.Mock(return_value=mock.Mock(returncode=3))
        with mock.patch.object(sys, "argv",
                               ["desktop_automation.py", "mouse",
                                "position"]), \
                mock.patch.object(da.subprocess, "run", fake_run):
            with self.assertRaises(SystemExit) as ctx:
                da.main()
        self.assertEqual(ctx.exception.code, 3)
        fake_run.assert_called_once_with(
            [sys.executable, str(script), "position"])

    def test_zero_exit_code_propagated(self):
        fake_run = mock.Mock(return_value=mock.Mock(returncode=0))
        with mock.patch.object(sys, "argv",
                               ["desktop_automation.py", "mouse",
                                "size"]), \
                mock.patch.object(da.subprocess, "run", fake_run):
            with self.assertRaises(SystemExit) as ctx:
                da.main()
        self.assertEqual(ctx.exception.code, 0)


# ======================================================================
# mouse_controller + dpi_utils: virtual screen, partial coords, landing
# ======================================================================
class TestMouseController(unittest.TestCase):
    def setUp(self):
        pyautogui_mock.reset_mock()
        pyautogui_mock.size.return_value = (1920, 1080)
        pyautogui_mock.position.return_value = (100, 200)

    def test_virtual_screen_validation(self):
        # 固定模拟 1920x1080 虚拟屏幕，确保在任意分辨率的 Windows/Linux 上一致。
        with mock.patch("dpi_utils.virtual_screen",
                        return_value=(0, 0, 1920, 1080)):
            self.assertEqual(du.virtual_screen(), (0, 0, 1920, 1080))
            self.assertEqual(du.validate_point(100, 200), (100, 200))
            with self.assertRaises(ValueError):
                du.validate_point(1920, 100)
            with self.assertRaises(ValueError):
                du.validate_point(-1, 100)
            self.assertEqual(mc._validate(100, 200), (100, 200))
            with self.assertRaises(ValueError):
                mc._validate(5000, 100)

    def test_virtual_screen_negative_coords_legal(self):
        # 左方显示器：虚拟屏幕原点为负时，负 x 是合法坐标。
        with mock.patch("dpi_utils.virtual_screen",
                        return_value=(-1920, 0, 3840, 1080)):
            self.assertEqual(mc._validate(-100, 100), (-100, 100))
            with self.assertRaises(ValueError):
                mc._validate(-2000, 100)

    def test_zero_zero_is_failsafe_corner(self):
        with self.assertRaises(ValueError):
            mc._validate(0, 0)

    def test_partial_coordinate_rejected(self):
        for fn in (mc.click, mc.doubleclick, mc.rightclick):
            with self.assertRaises(ValueError, msg=fn.__name__):
                fn(100, None, dry_run=True)
            with self.assertRaises(ValueError, msg=fn.__name__):
                fn(None, 200, dry_run=True)
        # 成对或都不给才合法。
        self.assertTrue(mc.click(100, 200, dry_run=True)["dry_run"])
        self.assertTrue(mc.click(None, None, dry_run=True)["dry_run"])

    def test_landing_verification_true(self):
        # mocked position 正好在目标上 -> landed。
        out = mc.move(100, 200)
        self.assertTrue(out["landed"])
        self.assertEqual(out["expected"], {"x": 100, "y": 200})
        self.assertEqual(out["actual"], {"x": 100, "y": 200})
        self.assertEqual(out["error_px"], 0)

    def test_landing_verification_false(self):
        # mocked position 一直偏离目标 -> landed 为 False，如实报告。
        pyautogui_mock.position.return_value = (150, 200)
        out = mc.move(100, 200)
        self.assertFalse(out["landed"])
        self.assertEqual(out["error_px"], 50.0)
        self.assertEqual(out["actual"], {"x": 150, "y": 200})

    def test_scroll_limit(self):
        with self.assertRaises(ValueError):
            mc.scroll(101)
        self.assertEqual(mc.scroll(5, dry_run=True)["clicks"], 5)


class TestDpiUtils(unittest.TestCase):
    def test_scale_conversions(self):
        self.assertEqual(du.to_physical(100, 50, 1.5), (150, 75))
        self.assertEqual(du.to_logical(150, 75, 1.5), (100, 50))
        with self.assertRaises(ValueError):
            du.to_logical(1, 1, 0)

    def test_is_in_virtual_screen(self):
        self.assertTrue(du.is_in_virtual_screen(100, 100))
        self.assertFalse(du.is_in_virtual_screen(5000, 100))


# ======================================================================
# ui_detect: parse_box / highlight_row / grid_centers
# ======================================================================
class TestUiDetect(unittest.TestCase):
    GREEN = (0, 200, 100)   # 匹配 WECHAT_GREEN
    YELLOW = (255, 200, 50)  # 匹配 EMOJI_YELLOW

    def test_parse_box_valid(self):
        self.assertEqual(ud.parse_box("0,0,10,20"), (0, 0, 10, 20))
        self.assertEqual(ud.parse_box((5, 5, 15, 25)), (5, 5, 15, 25))

    def test_parse_box_bounds_rejection(self):
        for bad in ["10,10,0,0", "0,0,10,10,5", "0,0,10",
                    "-5,0,10,10", "0,-1,10,10", "a,b,c,d",
                    "0,0,0,10", "0,0,10,0"]:
            with self.assertRaises(ValueError, msg=bad):
                ud.parse_box(bad)

    def test_highlight_row_picks_largest_segment(self):
        img = _make_image(300, 300)
        draw = ImageDraw.Draw(img)
        # 小段在前（40px 高），大段在后（80px 高）：应取大段。
        draw.rectangle([0, 20, 199, 59], fill=self.GREEN)
        draw.rectangle([0, 120, 199, 199], fill=self.GREEN)
        out = ud.highlight_row(img, "0,0,300,300")
        self.assertTrue(out["found"])
        self.assertEqual(out["center"], 159)
        self.assertEqual(out["row_height"], 80)

    def test_highlight_row_not_found(self):
        out = ud.highlight_row(_make_image(100, 100), "0,0,100,100")
        self.assertFalse(out["found"])

    def test_grid_spacing_outlier_rejected(self):
        img = _make_image(500, 300)
        draw = ImageDraw.Draw(img)
        cols = [20, 64, 108, 152]       # 中心 25/69/113/157，间距 44
        rows = [20, 64, 108]            # 中心 25/69/113，间距 44
        for cx in cols + [348]:         # 348..359：中心 353，离群列
            for ry in rows:
                draw.rectangle([cx, ry, cx + 11, ry + 11],
                               fill=self.YELLOW)
        out = ud.grid_centers(img, "0,0,500,300")
        self.assertEqual(out["cols"], [25, 69, 113, 157])
        self.assertEqual(out["rows"], [25, 69, 113])
        self.assertEqual(out["rejected_cols"], [353])
        self.assertEqual(out["rejected_rows"], [])
        self.assertEqual(out["first"], [25, 25])

    def test_verify_region(self):
        img = _make_image(100, 100)
        draw = ImageDraw.Draw(img)
        draw.rectangle([10, 10, 30, 30], fill=self.YELLOW)
        out = ud.verify_region(img, "0,0,100,100",
                               ud.EMOJI_YELLOW, threshold=15)
        self.assertTrue(out["passed"])
        self.assertGreaterEqual(out["matched_pixels"], 15)
        out2 = ud.verify_region(_make_image(100, 100), "0,0,100,100",
                                ud.EMOJI_YELLOW, threshold=15)
        self.assertFalse(out2["passed"])

    def test_grid_high_dpi_pitch_valid_by_default_and_rejected_when_expected_set(self):
        # 150% DPI 下间距约 66px：默认（expected_pitch=None）应判有效；
        # 显式指定 expected_pitch=44 时才按 ±25% 拒绝。
        img = _make_image(400, 300)
        draw = ImageDraw.Draw(img)
        for cx in (20, 86, 152, 218):
            for ry in (20, 86, 152):
                draw.rectangle([cx, ry, cx + 15, ry + 15], fill=self.YELLOW)
        out = ud.grid_centers(img, "0,0,400,300")
        self.assertTrue(out["valid"])
        self.assertEqual(out["col_pitch"], 66)
        out_strict = ud.grid_centers(img, "0,0,400,300", expected_pitch=44)
        self.assertFalse(out_strict["valid"])

    def test_atomic_flow_stops_on_failed_step(self):
        out = ud.atomic_flow([
            ("ok-step", lambda: {"ok": True}),
            ("bad-step", lambda: {"passed": False}),
            ("never-run", lambda: {"ok": True}),
        ])
        self.assertFalse(out["ok"])
        self.assertEqual(out["failed_step"], "bad-step")
        self.assertEqual(len(out["results"]), 2)

    def test_atomic_flow_timeout_returns_promptly(self):
        import time

        def slow():
            time.sleep(2.0)
            return {"ok": True}

        t0 = time.monotonic()
        out = ud.atomic_flow([("slow-step", slow, 0.1)])
        elapsed = time.monotonic() - t0
        self.assertFalse(out["ok"])
        self.assertEqual(out["failed_step"], "slow-step")
        self.assertIn("超时", out["error"])
        # 超时后不应阻塞等待整个 2 秒线程结束。
        self.assertLess(elapsed, 0.8)


# ======================================================================
# detached_launcher
# ======================================================================
class TestDetachedLauncher(unittest.TestCase):
    def setUp(self):
        psutil_mock.reset_mock()
        # reset_mock() 不清除 side_effect：之前用例留下的
        # NoSuchProcess side_effect 会污染后续用例，须显式清除。
        psutil_mock.Process.side_effect = None
        psutil_mock.process_iter.side_effect = None
        psutil_mock.Process.return_value.is_running.return_value = True

    def test_launch_not_found(self):
        out = dl.launch("definitely-not-a-real-exe-xyz.exe")
        self.assertFalse(out["ok"])
        self.assertIn("找不到可执行文件", out["error"])

    def test_launch_success_and_alive(self):
        proc = mock.Mock(pid=4242)
        with mock.patch.object(dl.subprocess, "Popen",
                               return_value=proc) as popen:
            out = dl.launch(sys.executable)
        self.assertTrue(out["ok"])
        self.assertEqual(out["pid"], 4242)
        self.assertTrue(out["alive"])
        popen.assert_called_once()

    def test_launch_oserror_is_json_error(self):
        with mock.patch.object(dl.subprocess, "Popen",
                               side_effect=OSError("boom")):
            out = dl.launch(sys.executable)
        self.assertFalse(out["ok"])
        self.assertIn("boom", out["error"])

    def test_launch_process_dies_immediately(self):
        proc = mock.Mock(pid=4242)
        psutil_mock.Process.return_value.is_running.return_value = False
        with mock.patch.object(dl.subprocess, "Popen",
                               return_value=proc):
            out = dl.launch(sys.executable)
        self.assertFalse(out["alive"])
        self.assertFalse(out["ok"])

    def test_check_by_pid_found(self):
        proc = mock.Mock(pid=1234)
        proc.name.return_value = "notepad.exe"
        proc.exe.return_value = r"C:\Windows\notepad.exe"
        proc.create_time.return_value = 1700000000.0
        psutil_mock.Process.return_value = proc
        out = dl.check(pid=1234)
        self.assertTrue(out["found"])
        self.assertEqual(out["process"]["pid"], 1234)
        self.assertEqual(out["process"]["exe"],
                         r"C:\Windows\notepad.exe")
        self.assertEqual(out["process"]["create_time"], 1700000000.0)

    def test_check_by_pid_not_found(self):
        psutil_mock.Process.side_effect = _FakeNoSuchProcess(999)
        out = dl.check(pid=999)
        self.assertFalse(out["found"])
        self.assertIsNone(out["process"])

    def test_check_by_pid_name_mismatch(self):
        proc = mock.Mock(pid=1234)
        proc.name.return_value = "chrome.exe"
        proc.exe.return_value = r"C:\x\chrome.exe"
        proc.create_time.return_value = 1.0
        psutil_mock.Process.return_value = proc
        out = dl.check(name="notepad", pid=1234)
        self.assertFalse(out["found"])
        self.assertTrue(out["name_mismatch"])

    def test_check_by_name_skips_denied_process(self):
        good = mock.Mock()
        good.info = {"pid": 11, "name": "notepad.exe",
                     "exe": r"C:\Windows\notepad.exe",
                     "create_time": 123.0}

        class _Denied:
            @property
            def info(self):
                raise _FakeAccessDenied(22)

        psutil_mock.process_iter.return_value = [good, _Denied()]
        out = dl.check(name="notepad")
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["processes"][0]["pid"], 11)
        self.assertEqual(out["processes"][0]["exe"],
                         r"C:\Windows\notepad.exe")

    def test_check_needs_name_or_pid(self):
        out = dl.check()
        self.assertFalse(out["ok"])


# ======================================================================
# ======================================================================
# keyboard_input: read length / replace-not-append / fallback
#
# 注意：本机是 Linux，ki.u（user32）是测试文件开头注入的 fake。
# 这里用 _FakeControl 模拟一个 Win32 Edit 控件：它实现
# SendMessageTimeoutW 的语义（WM_GETTEXTLENGTH 先报长度，
# WM_GETTEXT 按 length+1 分配的缓冲区写回，WM_SETTEXT 替换，
# EM_SETSEL+EM_REPLACESEL 追加），并把 ki._send_message_timeout
# 换成它。这样测的是真实的读长/替换/追加逻辑，不是 mock 的返回值。
# ======================================================================
class _FakeControl:
    """模拟一个 Edit 控件的 SendMessageTimeoutW 语义。

    注意：ki._text_lparam() 返回的是一个临时 c_wchar_p 的悬空地址
    （对象在函数返回后即被释放），测试里无法直接用 wstring_at
    读出文本，所以 WM_SETTEXT / EM_REPLACESEL 的文本改由
    get_text 回调提供（测试用 _text_lparam 的记录包装器填充）。
    """

    def __init__(self, text=""):
        self.text = text
        self.calls = []
        self.get_text = lambda: ""

    def send(self, hwnd, msg, wparam, lparam):
        self.calls.append((hwnd, msg, wparam, lparam))
        if msg == ki.WM_GETTEXTLENGTH:
            return (1, len(self.text))
        if msg == ki.WM_GETTEXT:
            src = ctypes.create_unicode_buffer(self.text)
            ctypes.memmove(lparam, src, ctypes.sizeof(src))
            return (1, len(self.text))
        if msg == ki.WM_SETTEXT:
            self.text = self.get_text()
            return (1, 0)
        if msg == ki.EM_SETSEL:
            return (1, 0)
        if msg == ki.EM_REPLACESEL:
            self.text += self.get_text()
            return (1, 0)
        return (1, 0)


class TestKeyboardInput(unittest.TestCase):
    def setUp(self):
        # ki.u 在 Linux 上是测试注入的 fake user32；显式保证非 None，
        # 否则 api_write/read_text 会直接返回“仅支持 Windows”。
        self._orig_u = ki.u
        if ki.u is None:
            ki.u = _fake_user32
        self.control = _FakeControl()
        self.recorded_texts: list[str] = []
        orig_text_lparam = ki._text_lparam

        def recording(text):
            self.recorded_texts.append(text)
            return orig_text_lparam(text)

        self.control.get_text = lambda: (
            self.recorded_texts[-1] if self.recorded_texts else "")
        self._patcher = mock.patch.object(
            ki, "_send_message_timeout", side_effect=self.control.send)
        self._patcher.start()
        self._lparam_patcher = mock.patch.object(
            ki, "_text_lparam", side_effect=recording)
        self._lparam_patcher.start()

    def tearDown(self):
        self._patcher.stop()
        self._lparam_patcher.stop()
        ki.u = self._orig_u

    def test_read_text_uses_length_plus_one_buffer(self):
        # 先 WM_GETTEXTLENGTH 取长度（11），再按 length+1 分配缓冲区，
        # WM_GETTEXT 的 wParam 必须是 12，否则长文本被截断。
        self.control.text = "hello world"
        out = ki.read_text(edit_hwnd=222)
        self.assertEqual(out["text"], "hello world")
        self.assertEqual(out["length"], 11)
        self.assertEqual(out["reported_length"], 11)
        self.assertFalse(out["truncated"])
        gettext_calls = [c for c in self.control.calls
                         if c[1] == ki.WM_GETTEXT]
        self.assertEqual(len(gettext_calls), 1)
        self.assertEqual(gettext_calls[0][2], 12)  # reported + 1

    def test_read_text_detects_truncation(self):
        # 控件报告 11 个字符，但实际只读到更短：truncated=True。
        self.control.text = "hi"
        with mock.patch.object(
                ki, "_send_message_timeout",
                side_effect=lambda h, m, w, l: (
                    (1, 11) if m == ki.WM_GETTEXTLENGTH
                    else self.control.send(h, m, w, l))):
            out = ki.read_text(edit_hwnd=222)
        self.assertEqual(out["reported_length"], 11)
        self.assertTrue(out["truncated"])

    def test_api_write_replaces_not_appends(self):
        # WM_SETTEXT 整体替换：写 "abc" 后重读应为 "abc"，不是旧文本+"abc"。
        self.control.text = "old text that should be gone"
        out = ki.api_write(text="abc", edit_hwnd=222)
        self.assertTrue(out["ok"])
        self.assertFalse(out["append"])
        self.assertEqual(out["expected"], "abc")
        self.assertEqual(self.control.text, "abc")
        settext = [c for c in self.control.calls
                   if c[1] == ki.WM_SETTEXT]
        self.assertEqual(len(settext), 1)
        # api_write 原样把 "abc" 传给了 _text_lparam（未拼接旧文本）。
        self.assertEqual(self.recorded_texts, ["abc"])

    def test_api_write_append_uses_replace_sel(self):
        # append=True 时：先读旧文本，EM_SETSEL(-1,-1) 移到末尾，
        # EM_REPLACESEL 追加，期望 = 旧文本 + 新文本，不用 WM_SETTEXT。
        self.control.text = "old "
        out = ki.api_write(text="abc", append=True, edit_hwnd=222)
        self.assertTrue(out["ok"])
        self.assertTrue(out["append"])
        self.assertEqual(out["expected"], "old abc")
        self.assertEqual(self.control.text, "old abc")
        self.assertFalse(any(c[1] == ki.WM_SETTEXT
                             for c in self.control.calls))
        self.assertTrue(any(c[1] == ki.EM_SETSEL
                            for c in self.control.calls))
        self.assertTrue(any(c[1] == ki.EM_REPLACESEL
                            for c in self.control.calls))

    def test_api_write_no_edit_returns_fallback(self):
        with mock.patch.object(ki, "resolve_window",
                               return_value=(111, None)), \
                mock.patch.object(ki, "find_edit", return_value=None):
            out = ki.api_write(keyword="微信", text="hi")
        self.assertFalse(out["ok"])
        self.assertEqual(out["fallback"], "clipboard")

    def test_write_text_falls_back_to_clipboard(self):
        # 只有窗口存在且 fallback=="clipboard" 时才降级；粘贴前激活
        # 成功、focus 点击后前台仍是目标窗口，才会走到 paste_text。
        fake_u = mock.MagicMock(name="fake_user32")
        fake_u.GetForegroundWindow.return_value = 111
        with mock.patch.object(ki, "u", fake_u), \
                mock.patch.object(
                    ki, "api_write",
                    return_value={"ok": False, "method": "api",
                                  "error": "未找到 Edit 控件",
                                  "fallback": "clipboard"}), \
                mock.patch.object(ki, "resolve_window",
                                  return_value=(111, None)), \
                mock.patch.object(ki, "_activate_window",
                                  return_value={"ok": True, "hwnd": 111}), \
                mock.patch.object(
                    ki, "paste_text",
                    return_value={"ok": True, "method": "clipboard",
                                  "chars": 2}):
            out = ki.write_text("微信", "hi", focus_point=(10, 20))
        self.assertEqual(out["method"], "clipboard")
        self.assertTrue(out["ok"])
        pyautogui_mock.click.assert_called_with(10, 20)

    def test_restore_clipboard_does_not_clobber_non_text(self):
        pyperclip_mock.copy.reset_mock()
        ok, err = ki._restore_clipboard({"text": None, "had_text": False})
        self.assertFalse(ok)
        self.assertIsNotNone(err)
        pyperclip_mock.copy.assert_not_called()

    def test_send_unicode_text_encodes_emoji_surrogate_pairs(self):
        captured = []

        def fake_send_input(count, arr, size):
            captured.append((count, [arr[i].u.ki.wScan for i in range(count)], size))
            return count

        fake_u = mock.MagicMock(name="fake_user32")
        fake_u.SendInput.side_effect = fake_send_input
        with mock.patch.object(ki, "u", fake_u):
            ok = ki._send_unicode_text("😊")
        self.assertTrue(ok)
        self.assertEqual(len(captured), 1)
        count, scans, _size = captured[0]
        # 😊 = U+1F60A -> UTF-16LE 代理对 0xD83D, 0xDE0A，每个码元按下+抬起 = 4 个 INPUT
        self.assertEqual(count, 4)
        self.assertEqual(scans, [0xD83D, 0xD83D, 0xDE0A, 0xDE0A])

    def test_write_text_no_fallback_when_window_missing(self):
        with mock.patch.object(
                ki, "api_write",
                return_value={"ok": False, "method": "api",
                              "error": "未找到窗口：微信"}):
            out = ki.write_text("微信", "hi")
        self.assertFalse(out["ok"])
        self.assertEqual(out["method"], "api")



# Windows-only: 跳过，不伪装通过
# ======================================================================
class TestWindowsOnly(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32",
                         "needs real Windows Win32 APIs")
    def test_real_window_enumeration(self):
        self.assertIsInstance(ud.windows(), list)


if __name__ == "__main__":
    unittest.main()
