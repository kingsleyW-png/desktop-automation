"""键盘文字输入模块 —— 提供三种打字方式，按可靠性排序。

实测结论（2026-12-03，Windows 桌面环境）：
1. 模拟按键（pyautogui.write）：当前环境焦点竞争激烈，键盘事件可能发给错误窗口，
   实测写入目标记事本失败（文本为空）。仅在确认目标窗口持有焦点时可用。
2. 剪贴板粘贴（clipboard）：成功，支持中文，依赖目标窗口焦点。
3. API 直接写入（SendMessage WM_SETTEXT）：成功，支持中文，不依赖焦点，最可靠。
   注意：WM_SETTEXT 会整体替换控件文本，而非追加。

2026-12-03 补充（E1 控件识别）：
- Qt / Chromium 等自绘窗口没有标准 Win32 Edit 子控件，api_write 会返回
  「未找到 Edit 控件」。此后不应由人工猜测，改用 write_text() 自动降级，
  或按返回值中的 fallback 字段走剪贴板流程。

用法：
    python keyboard_input.py list                          # 列出窗口标题
    python keyboard_input.py window <关键字>                # 窗口可见性与矩形
    python keyboard_input.py api <窗口关键字> <文本>          # API 直接写入（推荐）
    python keyboard_input.py write <窗口关键字> <文本> [--focus X Y]  # 自动降级
    python keyboard_input.py read <窗口关键字>              # 读取控件文本（只读验证）
    python keyboard_input.py paste <文本>                  # 剪贴板粘贴
    python keyboard_input.py keys <文本>                   # 模拟按键
"""

from __future__ import annotations

import argparse
import ctypes
import time
from ctypes import wintypes

import pyautogui
import pyperclip

u = ctypes.windll.user32
WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D


def _windows() -> list[tuple[int, str]]:
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found = []

    def cb(hwnd, _):
        n = u.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            found.append((hwnd, buf.value))
        return True

    u.EnumWindows(proc(cb), 0)
    return found


def find_window(keyword: str) -> int | None:
    for hwnd, title in _windows():
        if keyword.lower() in title.lower():
            return hwnd
    return None


def find_edit(hwnd: int) -> int | None:
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    edits = []

    def cb(h, _):
        buf = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(h, buf, 256)
        if "Edit" in buf.value:
            edits.append(h)
        return True

    u.EnumChildWindows(hwnd, proc(cb), 0)
    return edits[0] if edits else None


def probe_window(keyword: str) -> list[dict]:
    """返回匹配窗口的可见性与矩形（E2：标题存在不代表窗口可见）。"""
    info = []
    for hwnd, title in _windows():
        if keyword.lower() not in title.lower():
            continue
        cls = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, cls, 256)
        r = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        info.append({
            "hwnd": int(hwnd),
            "title": title,
            "class": cls.value,
            "visible": bool(u.IsWindowVisible(hwnd)),
            "rect": [r.left, r.top, r.right, r.bottom],
        })
    return info


def api_write(keyword: str, text: str) -> dict:
    """通过 WM_SETTEXT 直接写入，不依赖焦点。会替换控件原有文本。

    找不到 Edit 控件时返回明确的 fallback，供 write_text() 或调用方自动降级。
    """
    parent = find_window(keyword)
    if not parent:
        return {"error": f"未找到窗口：{keyword}"}
    edit = find_edit(parent)
    if not edit:
        return {
            "error": "未找到 Edit 控件",
            "fallback": "clipboard",
            "hint": "自绘控件（Qt / Chromium / 微信）不支持 WM_SETTEXT；"
                    "先点击输入框取得焦点，再用 paste 或 write 命令",
        }
    u.SendMessageW(edit, WM_SETTEXT, 0, ctypes.c_wchar_p(text))
    return {"method": "api", "window": keyword, "result": read_text(keyword)}


def read_text(keyword: str) -> str | None:
    """通过 WM_GETTEXT 读取控件文本，只读且不受截图焦点干扰。"""
    parent = find_window(keyword)
    if not parent:
        return None
    edit = find_edit(parent)
    if not edit:
        return None
    buf = ctypes.create_unicode_buffer(8192)
    u.SendMessageW(edit, WM_GETTEXT, len(buf), buf)
    return buf.value


def paste_text(text: str) -> dict:
    """写入剪贴板并 Ctrl+V 粘贴，支持中文，依赖目标窗口焦点。"""
    pyperclip.copy(text)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.3)
    return {"method": "clipboard", "chars": len(text)}


def write_text(keyword: str, text: str, focus_point: tuple[int, int] | None = None) -> dict:
    """优先 API 直写；自绘控件无 Edit 时自动降级为剪贴板粘贴（解决 E1）。

    focus_point 为 (x, y) 时，粘贴前先点击该点取得输入框焦点。
    发送前请用 ui_detect.verify_region 校验输入框内容，避免误发。
    """
    attempt = api_write(keyword, text)
    if "error" not in attempt:
        return {"method": "api", "detail": attempt}
    if focus_point:
        pyautogui.click(focus_point[0], focus_point[1])
        time.sleep(0.3)
    pasted = paste_text(text)
    return {
        "method": "clipboard",
        "fallback_reason": attempt,
        "detail": pasted,
        "hint": "剪贴板路径依赖控件焦点；发送前须校验输入框内容",
    }


def keys_text(text: str) -> dict:
    """模拟键盘逐键输入。当前环境焦点竞争激烈，可能失败。"""
    pyautogui.write(text, interval=0.01)
    return {"method": "keys", "chars": len(text), "warning": "依赖目标窗口焦点，实测可能失败"}


def main() -> None:
    import json

    parser = argparse.ArgumentParser(description="键盘文字输入模块")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="列出所有窗口标题")

    p_window = sub.add_parser("window", help="窗口可见性与矩形")
    p_window.add_argument("keyword", nargs="?")

    p_api = sub.add_parser("api", help="API 直接写入（推荐，不依赖焦点）")
    p_api.add_argument("keyword")
    p_api.add_argument("text")

    p_write = sub.add_parser("write", help="自动降级写入（API 失败转剪贴板）")
    p_write.add_argument("keyword")
    p_write.add_argument("text")
    p_write.add_argument("--focus", nargs=2, type=int, metavar=("X", "Y"))

    p_read = sub.add_parser("read", help="读取控件文本（只读）")
    p_read.add_argument("keyword")

    p_paste = sub.add_parser("paste", help="剪贴板粘贴")
    p_paste.add_argument("text")

    p_keys = sub.add_parser("keys", help="模拟按键")
    p_keys.add_argument("text")

    args = parser.parse_args()
    if args.command == "list":
        print(json.dumps([t for _, t in _windows()], ensure_ascii=False, indent=2))
    elif args.command == "window":
        print(json.dumps(probe_window(args.keyword or ""), ensure_ascii=False, indent=2))
    elif args.command == "api":
        print(json.dumps(api_write(args.keyword, args.text), ensure_ascii=False))
    elif args.command == "write":
        print(json.dumps(write_text(args.keyword, args.text, tuple(args.focus) if args.focus else None), ensure_ascii=False))
    elif args.command == "read":
        print(json.dumps({"text": read_text(args.keyword)}, ensure_ascii=False))
    elif args.command == "paste":
        print(json.dumps(paste_text(args.text), ensure_ascii=False))
    elif args.command == "keys":
        print(json.dumps(keys_text(args.text), ensure_ascii=False))


if __name__ == "__main__":
    main()
