"""桌面自动化工具集 —— 安全优先的常用操作封装。

设计原则（与 .workbuddy/OPERATION_BOUNDARIES.md 一致）：
1. 扫描类操作只读，只输出报告，不改动任何文件。
2. 删除操作默认进入回收站，且需要显式确认。
3. 批量操作单批不超过 10 项。
4. 不对桌面/下载/文档/主目录做递归删除。

用法：
    python desktop_automation.py scan <目录> [--ext .txt .log] [--limit 500]
    python desktop_automation.py screenshot <输出路径> [--region x,y,w,h] [--monitor 0]
    python desktop_automation.py clip-get
    python desktop_automation.py clip-set "文本"
    python desktop_automation.py sysinfo
    python desktop_automation.py doctor
    python desktop_automation.py trash <file1> <file2> ... --yes [--allow-protected] [--dry-run]
    python desktop_automation.py mouse position|size|move|click|doubleclick|rightclick|drag|scroll
    python desktop_automation.py send <window> <text> [--profile fast|balanced|safe]
        # One-call chat send: resolve + activate + type + read-back verify
        # + click Send + verify sent, with per-step timings (see send_message.py).

鼠标控制详见 mouse_controller.py，支持 --dry-run 预览与左上角 Failsafe 急停。

2026-12-03 补丁说明（见 SKILL.md “Patch notes”）：
- trash：拒绝符号链接；受保护目录下的文件须 --allow-protected；
  删除前记录解析后的路径；--dry-run 只列出将要删除的项，不执行。
- scan：stat 失败的文件记入 skipped；扩展名自动补前导点；
  --limit（默认 500）；明确为非递归（仅顶层文件）。
- screenshot：只接受 png/jpg/bmp 后缀；新增 --region / --monitor。
- sysinfo：磁盘用量取 Path.home() 所在驱动器，不再写死 "/"。
- clip-get/set：剪贴板被锁或为空时返回 JSON 错误对象。
- mouse：经 subprocess 转发到同目录的 mouse_controller.py，
  并原样传递其退出码，不再改写 sys.argv 后 import。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import subprocess
import sys
from pathlib import Path

# Windows Recycle Bin support needs send2trash; without it, deletion
# is refused rather than falling back to permanent deletion.
try:
    from send2trash import send2trash

    HAS_TRASH = True
except ImportError:
    HAS_TRASH = False

# psutil is optional so that `doctor` can report it as missing instead
# of crashing at import time on a machine without it.
try:
    import psutil

    HAS_PSUTIL = True
except ImportError:
    psutil = None  # type: ignore[assignment]
    HAS_PSUTIL = False

# Optional config support (config.py / config.json next to the scripts).
# If config.py cannot be imported, built-in defaults are used.
try:
    from config import load_config as _load_config
except ImportError:
    _load_config = None  # type: ignore[assignment]

_CONFIG_PATH = Path(__file__).resolve().parent / "config.json"

# Packages doctor() checks for; a missing one is reported, not fatal.
REQUIRED_PACKAGES = ["send2trash", "psutil", "pyautogui", "pyperclip", "PIL"]
# Scripts doctor() checks for, relative to this file's directory.
EXPECTED_SCRIPTS = [
    "desktop_automation.py",
    "mouse_controller.py",
    "keyboard_input.py",
    "ui_detect.py",
    "uia_inspector.py",
    "dpi_utils.py",
    "detached_launcher.py",
    "config.py",
    "mcp_server.py",
    "send_message.py",
    "resident_cache.py",
    "wechat_send.py",
]
MIN_PYTHON = (3, 10)

logger = logging.getLogger(__name__)

MAX_BATCH = 10
DEFAULT_SCAN_LIMIT = 500
SCREENSHOT_SUFFIXES = {".png", ".jpg", ".bmp"}
PROTECTED_DIRS = {
    Path.home() / "Desktop",
    Path.home() / "Downloads",
    Path.home() / "Documents",
    Path.home(),
}


def _effective_protected_dirs() -> set[Path]:
    """Protected dirs in force: config.json's list when that file
    exists and yields a non-empty list, otherwise PROTECTED_DIRS."""
    if _load_config is not None and _CONFIG_PATH.exists():
        try:
            dirs = _load_config(path=_CONFIG_PATH).get("protected_dirs")
            if isinstance(dirs, list) and dirs:
                return {Path(str(d)).expanduser().resolve() for d in dirs}
        except Exception:  # noqa: BLE001 - bad config falls back silently
            pass
    return {p.expanduser().resolve() for p in PROTECTED_DIRS}


def _is_under_protected(path: Path, protected_dirs: set[Path]) -> bool:
    """Return True if *path* falls inside a protected directory.

    ``Path.home()`` protects only direct top-level files inside the home
    directory (not every nested temp/project folder under ``C:\\Users\\<me>``);
    all other protected directories (Desktop, Downloads, Documents, or
    custom directories from config.json) protect their entire subtree.
    """
    home = Path.home().resolve()
    for protected in protected_dirs:
        if protected == home:
            if path.parent == home:
                return True
        elif path.is_relative_to(protected):
            return True
    return False


def _effective_batch_limit() -> int:
    """Trash batch limit in force: config.json's value when that file
    exists, otherwise MAX_BATCH."""
    if _load_config is not None and _CONFIG_PATH.exists():
        try:
            limit = _load_config(path=_CONFIG_PATH).get("trash", {}).get(
                "batch_limit"
            )
            if isinstance(limit, int) and limit > 0:
                return limit
        except Exception:  # noqa: BLE001 - bad config falls back silently
            pass
    return MAX_BATCH


def _package_available(name: str) -> bool:
    """Best-effort check that a package is importable (never raises)."""
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:  # noqa: BLE001 - e.g. broken package metadata
        return False


def _dpi_aware_status() -> bool | None:
    """DPI awareness status, best-effort.

    Returns True/False on Windows (via dpi_utils when available),
    None on other platforms where the concept does not apply.
    """
    if sys.platform != "win32":
        return None
    try:
        from dpi_utils import ensure_dpi_awareness

        return bool(ensure_dpi_awareness())
    except Exception:  # noqa: BLE001 - DPI failure must not break doctor
        return False


def doctor() -> dict:
    """Check the environment and return a machine-readable JSON report.

    Keys: ok, python_version, python_ok, packages, dpi_aware,
    scripts_present, config_present. ``dpi_aware`` is None on
    non-Windows platforms (unavailable there). ``ok`` is True only
    when the Python version, every required package and every
    expected script are present; a missing config.json does not
    affect it because config is optional.
    """
    python_ok = sys.version_info >= MIN_PYTHON
    packages = {name: _package_available(name) for name in REQUIRED_PACKAGES}
    here = Path(__file__).resolve().parent
    scripts_present = {
        name: (here / name).exists() for name in EXPECTED_SCRIPTS
    }
    ok = bool(
        python_ok
        and all(packages.values())
        and all(scripts_present.values())
    )
    return {
        "ok": ok,
        "python_version": sys.version.split()[0],
        "python_ok": python_ok,
        "packages": packages,
        "dpi_aware": _dpi_aware_status(),
        "scripts_present": scripts_present,
        "config_present": _CONFIG_PATH.exists(),
    }


def _normalise_exts(exts: list[str] | None) -> list[str] | None:
    """扩展名归一化：缺前导点时补点，一律小写（"txt" 与 ".TXT" 等价）。"""
    if not exts:
        return None
    return [(e if e.startswith(".") else f".{e}").lower() for e in exts]


def scan_directory(
    target: str, exts: list[str] | None = None, limit: int = DEFAULT_SCAN_LIMIT
) -> dict:
    """只读扫描目录，输出文件报告（路径、大小、修改时间），不执行任何改动。

    非递归：只扫描目标目录的顶层文件，不进入子目录。
    stat() 失败的文件不使整个扫描失败，记入 ``skipped`` 并继续。
    ``limit`` 限制返回的文件数（默认 500，按大小降序取前 N 项）。
    """
    if limit < 0:
        return {"error": f"limit 不能为负数：{limit}"}
    path = Path(target).expanduser().resolve()
    if not path.exists():
        return {"error": f"路径不存在：{path}"}
    if not path.is_dir():
        return {"error": f"不是目录：{path}"}

    wanted = _normalise_exts(exts)
    files: list[dict] = []
    skipped: list[dict] = []
    try:
        entries = list(path.iterdir())
    except OSError as exc:
        return {"error": f"无法读取目录：{path}（{exc}）"}
    for item in entries:
        try:
            # 注意：Path.is_file() 只把“不存在”转为 False，权限错误等
            # OSError 会直接抛出来，所以这里也要包住并记入 skipped。
            if not item.is_file():
                continue
        except OSError as exc:
            skipped.append({"path": str(item), "reason": str(exc)})
            continue
        if wanted and item.suffix.lower() not in wanted:
            continue
        try:
            stat = item.stat()
        except OSError as exc:
            # 权限不足 / 文件在扫描中途消失等：跳过并报告，不中断扫描。
            skipped.append({"path": str(item), "reason": str(exc)})
            continue
        files.append(
            {
                "path": str(item),
                "size_bytes": stat.st_size,
                "modified": stat.st_mtime,
            }
        )
    files.sort(key=lambda f: f["size_bytes"], reverse=True)
    truncated = len(files) > limit
    files = files[:limit]
    return {
        "target": str(path),
        "recursive": False,
        "limit": limit,
        "truncated": truncated,
        "count": len(files),
        "total_bytes": sum(f["size_bytes"] for f in files),
        "files": files,
        "skipped": skipped,
    }


def parse_region(region) -> tuple[int, int, int, int]:
    """解析截图区域：接受 "x,y,w,h" 字符串或 4 元组/列表。

    要求 w > 0 且 h > 0，否则 raise ValueError。
    """
    if isinstance(region, str):
        parts = [v.strip() for v in region.split(",")]
    else:
        parts = list(region)
    try:
        values = [int(v) for v in parts]
    except (TypeError, ValueError):
        raise ValueError("region 需为 x,y,w,h 四个整数") from None
    if len(values) != 4:
        raise ValueError("region 需为 x,y,w,h 四个整数")
    x, y, w, h = values
    if w <= 0 or h <= 0:
        raise ValueError(f"region 宽高必须大于 0：{x},{y},{w},{h}")
    return x, y, w, h


def _monitor_count() -> int | None:
    """尽力而为地返回显示器数量；无法确定时返回 None。

    Windows 上用 EnumDisplayMonitors 计数；其他平台返回 None，
    调用方此时只接受 monitor 0（主屏）。
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        count = [0]

        def _cb(_hmon, _hdc, _rect, _data):
            count[0] += 1
            return 1

        cb = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p,
        )(_cb)
        ctypes.windll.user32.EnumDisplayMonitors(None, None, cb, 0)
        return count[0] or None
    except Exception:  # noqa: BLE001 - 计数失败时退回“未知”
        return None


def take_screenshot(
    output: str,
    region=None,
    monitor: int | None = None,
) -> str:
    """截取全屏（或指定区域）并保存到指定路径。

    只接受 .png / .jpg / .bmp 后缀，其他后缀直接报清晰错误。
    ``region`` 为 "x,y,w,h" 或四元组；``monitor`` 为显示器索引，
    pyautogui 本身没有 monitor 参数，本函数只做索引校验（越界即
    报错），截图仍取主屏——属尽力而为（best-effort），见 docstring。
    """
    import pyautogui

    out = Path(output).expanduser().resolve()
    if out.suffix.lower() not in SCREENSHOT_SUFFIXES:
        raise ValueError(
            f"截图后缀不受支持：{out.suffix or '(无后缀）'}，"
            f"仅支持 {', '.join(sorted(SCREENSHOT_SUFFIXES))}"
        )
    region_tuple = parse_region(region) if region is not None else None
    if monitor is not None:
        if monitor < 0:
            raise ValueError(f"monitor 索引不能为负数：{monitor}")
        count = _monitor_count()
        if count is not None and monitor >= count:
            raise ValueError(
                f"monitor 索引越界：{monitor}，当前共 {count} 个显示器"
            )
        if count is None and monitor != 0:
            raise ValueError(
                "无法在此平台确认显示器数量，仅支持 monitor 0（主屏）"
            )
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        if region_tuple is not None:
            image = pyautogui.screenshot(region=region_tuple)
        else:
            image = pyautogui.screenshot()
        image.save(str(out))
    except Exception as exc:  # noqa: BLE001 - 截图失败时给明确错误
        raise RuntimeError(f"截图失败：{exc}") from exc
    return str(out)


def clip_get() -> dict:
    """读取剪贴板文本（只读）。

    剪贴板为空返回 {"ok": False, "error": "clipboard empty"}；
    被锁或其他异常返回 {"ok": False, "error": <原因>}。
    """
    import pyperclip

    try:
        text = pyperclip.paste()
    except Exception as exc:  # noqa: BLE001 - 剪贴板被锁等
        return {"ok": False, "error": f"无法读取剪贴板：{exc}"}
    if text is None or text == "":
        return {"ok": False, "error": "clipboard empty"}
    return {"ok": True, "text": text}


def clip_set(text: str) -> dict:
    """写入剪贴板文本；被锁或其他异常返回 JSON 错误对象。"""
    import pyperclip

    try:
        pyperclip.copy(text)
    except Exception as exc:  # noqa: BLE001 - 剪贴板被锁等
        return {"ok": False, "error": f"无法写入剪贴板：{exc}"}
    return {"ok": True, "message": f"已写入剪贴板（{len(text)} 字符）"}


def system_info() -> dict:
    """Return a system resource overview (read-only). Disk usage is
    taken from the drive containing the home directory. Without
    psutil this returns a JSON error object instead of crashing."""
    if not HAS_PSUTIL or psutil is None:
        return {"ok": False, "error": "psutil is not installed"}
    mem = psutil.virtual_memory()
    # Windows 上 Path.home().anchor 如 "C:\\"；Linux 上为 "/"。
    # 原代码写死 "/"，在 Windows 上会报到错误的驱动器。
    disk_path = Path.home().anchor or "/"
    disk = psutil.disk_usage(disk_path)
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "memory_total_gb": round(mem.total / 1024**3, 2),
        "memory_used_percent": mem.percent,
        "disk_path": disk_path,
        "disk_total_gb": round(disk.total / 1024**3, 2),
        "disk_used_percent": disk.percent,
    }


def move_to_trash(
    paths: list[str],
    confirmed: bool,
    allow_protected: bool = False,
    dry_run: bool = False,
) -> dict:
    """Move files to the Recycle Bin; requires explicit confirmation,
    at most one batch (default 10 items, or the config value).

    - Symlinks are always refused (their target is never followed).
    - A protected directory itself is always refused; files under one
      need --allow-protected. Protected dirs come from config.json
      when it exists, otherwise from PROTECTED_DIRS.
    - The resolved absolute path is logged before deletion.
    - dry_run only lists what would be deleted; it does not call
      send2trash and does not need --yes.
    """
    if not dry_run and not HAS_TRASH:
        return {"error": "未安装 send2trash，出于安全考虑拒绝永久删除"}
    if not dry_run and not confirmed:
        return {"error": "删除操作需要 --yes 显式确认"}
    batch_limit = _effective_batch_limit()
    if len(paths) > batch_limit:
        return {"error": f"单批最多 {batch_limit} 项，当前 {len(paths)} 项"}
    protected_dirs = _effective_protected_dirs()

    results: dict = {
        "dry_run": dry_run,
        "allow_protected": allow_protected,
        "success": [],
        "failed": [],
    }
    would_trash: list[str] = []
    for raw in paths:
        raw_path = Path(raw).expanduser()
        # 符号链接必须在 resolve() 之前检查：resolve() 会跟随链接，
        # 之后 is_symlink() 恒为 False，链接目标会被误删。
        if raw_path.is_symlink():
            results["failed"].append(
                {"path": str(raw_path), "reason": "拒绝删除符号链接"}
            )
            continue
        p = raw_path.resolve()
        logger.info("准备移入回收站：%s", p)
        if not p.exists():
            results["failed"].append({"path": str(p), "reason": "不存在"})
            continue
        if p in protected_dirs:
            results["failed"].append(
                {"path": str(p), "reason": "拒绝删除受保护目录"}
            )
            continue
        if p.is_dir():
            results["failed"].append({"path": str(p), "reason": "拒绝删除目录"})
            continue
        if _is_under_protected(p, protected_dirs):
            if not allow_protected:
                results["failed"].append(
                    {
                        "path": str(p),
                        "reason": "位于受保护目录，需 --allow-protected 显式确认",
                    }
                )
                continue
        if dry_run:
            would_trash.append(str(p))
            continue
        try:
            send2trash(str(p))
            results["success"].append(str(p))
        except Exception as exc:  # noqa: BLE001
            results["failed"].append({"path": str(p), "reason": str(exc)})
    if dry_run:
        results["would_trash"] = would_trash
    return results


def print_report(data: dict) -> None:
    """以人类可读格式输出报告。"""
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="桌面自动化工具集")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="只读扫描目录（非递归，仅顶层文件）")
    p_scan.add_argument("target")
    p_scan.add_argument("--ext", nargs="*", default=None,
                        help="只列出这些扩展名（可省略前导点，如 txt）")
    p_scan.add_argument("--limit", type=int, default=DEFAULT_SCAN_LIMIT,
                        help=f"最多返回的文件数（默认 {DEFAULT_SCAN_LIMIT}）")

    p_shot = sub.add_parser("screenshot", help="截取全屏")
    p_shot.add_argument("output", help="输出路径，后缀仅支持 png/jpg/bmp")
    p_shot.add_argument("--region", default=None,
                        help='截图区域 "x,y,w,h"')
    p_shot.add_argument("--monitor", type=int, default=None,
                        help="显示器索引（尽力而为：仅做越界校验）")

    sub.add_parser("clip-get", help="读取剪贴板")
    p_clip = sub.add_parser("clip-set", help="写入剪贴板")
    p_clip.add_argument("text")
    sub.add_parser("sysinfo", help="系统资源概览")
    sub.add_parser("doctor", help="Check environment and print a JSON report")

    p_trash = sub.add_parser("trash", help="文件移入回收站（需确认）")
    p_trash.add_argument("paths", nargs="+")
    p_trash.add_argument("--yes", action="store_true", help="显式确认删除")
    p_trash.add_argument("--allow-protected", action="store_true",
                         help="允许删除受保护目录（桌面/下载/文档/主目录）下的文件")
    p_trash.add_argument("--dry-run", action="store_true",
                         help="只列出将要删除的项，不实际删除（不需 --yes）")

    p_mouse = sub.add_parser("mouse", help="鼠标控制（转发至 mouse_controller）")
    p_mouse.add_argument("mouse_args", nargs=argparse.REMAINDER)

    p_send = sub.add_parser(
        "send",
        help="Send a chat message in one call (resolve + activate + type "
             "+ read-back verify + click Send + verify sent)",
    )
    p_send.add_argument("window", help="Window title keyword, e.g. WeChat")
    p_send.add_argument("text", help="Message text to send")
    p_send.add_argument("--profile", choices=["fast", "balanced", "safe"],
                        default=None,
                        help="Timing profile (default: config default_profile, "
                             "balanced when unset)")
    p_send.add_argument("--send-button", nargs=2, type=int, default=None,
                        metavar=("X", "Y"),
                        help="Send-button coordinates for the mouse-click "
                             "fallback (used when the UIA Send element is "
                             "not found)")
    p_send.add_argument("--send-element-name", default="Send",
                        help="UIA name of the send button (default: Send; "
                             "empty string disables the UIA attempt)")
    p_send.add_argument("--send-via-enter", action="store_true",
                        help="Fall back to pressing Enter to send when no "
                             "send button can be clicked")
    p_send.add_argument("--verify-box", default=None,
                        help='Chat-area box "x0,y0,x1,y1" used to verify the '
                             "message arrived when no text read-back exists, "
                             "and for screenshot verification in the safe profile")
    p_send.add_argument("--append", action="store_true",
                        help="Append to the existing input text instead of "
                             "replacing it (API path only)")

    p_ws = sub.add_parser(
        "wechat-send",
        help="One-call WeChat PC contact search + send "
             "(activate + chat tab + Ctrl+F contact + type + verify + Send)",
    )
    p_ws.add_argument("contact", help="WeChat contact / group name to search")
    p_ws.add_argument("text", help="Message text to send")
    p_ws.add_argument("--window", default="微信",
                      help="WeChat window title keyword (default: 微信)")
    p_ws.add_argument("--profile", choices=["fast", "balanced", "safe"],
                      default=None,
                      help="Timing profile (default: balanced)")
    p_ws.add_argument("--send-via-enter", action="store_true",
                      help="Press Enter to send instead of clicking the Send button")
    p_ws.add_argument("--keep-existing-input", action="store_true",
                      help="Do not clear existing draft text before pasting")
    p_ws.add_argument("--dry-run", action="store_true",
                      help="Open the contact and paste the message without clicking Send")

    args = parser.parse_args()

    if args.command == "scan":
        print_report(scan_directory(args.target, args.ext, args.limit))
    elif args.command == "screenshot":
        try:
            print(take_screenshot(args.output, args.region, args.monitor))
        except (ValueError, RuntimeError) as exc:
            print_report({"ok": False, "error": str(exc)})
            sys.exit(2)
    elif args.command == "clip-get":
        print_report(clip_get())
    elif args.command == "clip-set":
        print_report(clip_set(args.text))
    elif args.command == "sysinfo":
        print_report(system_info())
    elif args.command == "doctor":
        try:
            print_report(doctor())
        except Exception as exc:  # noqa: BLE001 - doctor must emit JSON, never a traceback
            print_report({"ok": False, "error": f"doctor check failed: {exc}"})
            sys.exit(2)
    elif args.command == "trash":
        print_report(
            move_to_trash(args.paths, args.yes, args.allow_protected,
                          args.dry_run)
        )
    elif args.command == "send":
        try:
            from send_message import send_message
        except ImportError as exc:
            print_report({"ok": False,
                          "error": f"send_message.py could not be imported: {exc}"})
            sys.exit(1)
        result = send_message(
            args.window, args.text,
            profile=args.profile,
            send_button=tuple(args.send_button)
            if args.send_button is not None else None,
            send_element_name=args.send_element_name or None,
            send_via_enter=args.send_via_enter,
            verify_box=args.verify_box,
            append=args.append,
        )
        print_report(result)
        if _load_config is not None:
            try:
                from config import record_audit_event

                record_audit_event(
                    "chat_send_message",
                    {"window": args.window, "text": args.text},
                    result,
                    duration_ms=result.get("total_ms"),
                )
            except Exception:  # noqa: BLE001 - audit must never break send
                pass
        if not result.get("ok"):
            sys.exit(2)
    elif args.command == "wechat-send":
        try:
            from wechat_send import wechat_send
        except ImportError as exc:
            print_report({"ok": False,
                          "error": f"wechat_send.py could not be imported: {exc}"})
            sys.exit(1)
        result = wechat_send(
            args.contact, args.text,
            window=args.window,
            profile=args.profile,
            send_via_enter=args.send_via_enter,
            clear_existing_input=not args.keep_existing_input,
            dry_run=args.dry_run,
        )
        print_report(result)
        if _load_config is not None:
            try:
                from config import record_audit_event

                record_audit_event(
                    "wechat_send",
                    {"contact": args.contact, "text": args.text, "dry_run": args.dry_run},
                    result,
                    duration_ms=result.get("total_ms"),
                )
            except Exception:  # noqa: BLE001
                pass
        if not result.get("ok"):
            sys.exit(2)
    elif args.command == "mouse":
        # 经 subprocess 转发到同目录的 mouse_controller.py，不改写
        # sys.argv、不 import 对方模块；原样传递其退出码。
        script = Path(__file__).resolve().parent / "mouse_controller.py"
        if not script.exists():
            print_report({"ok": False, "error": f"找不到 mouse_controller.py：{script}"})
            sys.exit(1)
        result = subprocess.run(
            [sys.executable, str(script), *args.mouse_args]
        )
        sys.exit(result.returncode)


if __name__ == "__main__":
    main()
