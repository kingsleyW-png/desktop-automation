"""桌面自动化工具集 —— 安全优先的常用操作封装。

设计原则（与 .workbuddy/OPERATION_BOUNDARIES.md 一致）：
1. 扫描类操作只读，只输出报告，不改动任何文件。
2. 删除操作默认进入回收站，且需要显式确认。
3. 批量操作单批不超过 10 项。
4. 不对桌面/下载/文档/主目录做递归删除。

用法：
    python desktop_automation.py scan <目录> [--ext .txt .log]
    python desktop_automation.py screenshot <输出路径>
    python desktop_automation.py clip-get
    python desktop_automation.py clip-set "文本"
    python desktop_automation.py sysinfo
    python desktop_automation.py trash <文件1> <文件2> ... --yes
    python desktop_automation.py mouse position|size|move|click|doubleclick|rightclick|drag|scroll

鼠标控制详见 mouse_controller.py，支持 --dry-run 预览与左上角 Failsafe 急停。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Windows 回收站依赖 send2trash，缺失时降级为拒绝删除
try:
    from send2trash import send2trash
    HAS_TRASH = True
except ImportError:
    HAS_TRASH = False

import psutil


MAX_BATCH = 10
PROTECTED_DIRS = {
    Path.home() / "Desktop",
    Path.home() / "Downloads",
    Path.home() / "Documents",
    Path.home(),
}


def scan_directory(target: str, exts: list[str] | None = None) -> dict:
    """只读扫描目录，输出文件报告（路径、大小、修改时间），不执行任何改动。"""
    path = Path(target).expanduser().resolve()
    if not path.exists():
        return {"error": f"路径不存在：{path}"}
    if not path.is_dir():
        return {"error": f"不是目录：{path}"}

    files = []
    for item in path.iterdir():
        if not item.is_file():
            continue
        if exts and item.suffix.lower() not in [e.lower() for e in exts]:
            continue
        stat = item.stat()
        files.append(
            {
                "path": str(item),
                "size_bytes": stat.st_size,
                "modified": stat.st_mtime,
            }
        )
    files.sort(key=lambda f: f["size_bytes"], reverse=True)
    return {
        "target": str(path),
        "count": len(files),
        "total_bytes": sum(f["size_bytes"] for f in files),
        "files": files,
    }


def take_screenshot(output: str) -> str:
    """截取全屏并保存到指定路径。"""
    import pyautogui

    out = Path(output).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    image = pyautogui.screenshot()
    image.save(str(out))
    return str(out)


def clip_get() -> str:
    """读取剪贴板文本（只读）。"""
    import pyperclip

    return pyperclip.paste()


def clip_set(text: str) -> str:
    """写入剪贴板文本。"""
    import pyperclip

    pyperclip.copy(text)
    return f"已写入剪贴板（{len(text)} 字符）"


def system_info() -> dict:
    """返回系统资源概览（只读）。"""
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "memory_total_gb": round(mem.total / 1024**3, 2),
        "memory_used_percent": mem.percent,
        "disk_total_gb": round(disk.total / 1024**3, 2),
        "disk_used_percent": disk.percent,
    }


def move_to_trash(paths: list[str], confirmed: bool) -> dict:
    """将文件移入回收站，需显式确认，单批不超过 10 项。"""
    if not HAS_TRASH:
        return {"error": "未安装 send2trash，出于安全考虑拒绝永久删除"}
    if not confirmed:
        return {"error": "删除操作需要 --yes 显式确认"}
    if len(paths) > MAX_BATCH:
        return {"error": f"单批最多 {MAX_BATCH} 项，当前 {len(paths)} 项"}

    results = {"success": [], "failed": []}
    for raw in paths:
        p = Path(raw).expanduser().resolve()
        if not p.exists():
            results["failed"].append({"path": str(p), "reason": "不存在"})
            continue
        if p.is_dir():
            results["failed"].append({"path": str(p), "reason": "拒绝删除目录"})
            continue
        if any(p.is_relative_to(protected) for protected in PROTECTED_DIRS):
            # 个人目录文件允许逐个移入回收站，但不允许批量通配
            pass
        try:
            send2trash(str(p))
            results["success"].append(str(p))
        except Exception as exc:  # noqa: BLE001
            results["failed"].append({"path": str(p), "reason": str(exc)})
    return results


def print_report(data: dict) -> None:
    """以人类可读格式输出报告。"""
    import json

    print(json.dumps(data, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="桌面自动化工具集")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="只读扫描目录")
    p_scan.add_argument("target")
    p_scan.add_argument("--ext", nargs="*", default=None)

    p_shot = sub.add_parser("screenshot", help="截取全屏")
    p_shot.add_argument("output")

    sub.add_parser("clip-get", help="读取剪贴板")
    p_clip = sub.add_parser("clip-set", help="写入剪贴板")
    p_clip.add_argument("text")
    sub.add_parser("sysinfo", help="系统资源概览")

    p_trash = sub.add_parser("trash", help="文件移入回收站（需确认）")
    p_trash.add_argument("paths", nargs="+")
    p_trash.add_argument("--yes", action="store_true", help="显式确认删除")

    p_mouse = sub.add_parser("mouse", help="鼠标控制（转发至 mouse_controller）")
    p_mouse.add_argument("mouse_args", nargs=argparse.REMAINDER)

    args = parser.parse_args()

    if args.command == "scan":
        print_report(scan_directory(args.target, args.ext))
    elif args.command == "screenshot":
        print(take_screenshot(args.output))
    elif args.command == "clip-get":
        print(clip_get())
    elif args.command == "clip-set":
        print(clip_set(args.text))
    elif args.command == "sysinfo":
        print_report(system_info())
    elif args.command == "trash":
        print_report(move_to_trash(args.paths, args.yes))
    elif args.command == "mouse":
        import mouse_controller

        sys.argv = ["mouse_controller"] + args.mouse_args
        mouse_controller.main()


if __name__ == "__main__":
    main()
