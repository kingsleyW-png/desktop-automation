"""鼠标控制模块 —— 带安全机制的鼠标自动化封装。

安全机制：
1. Failsafe 急停：鼠标移到屏幕左上角 (0,0) 可立即中止所有操作。
2. 操作间暂停：每次操作后默认暂停 0.1 秒，避免失控连击。
3. dry-run 预览：只打印将要执行的操作，不实际移动鼠标。
4. 坐标范围校验：拒绝超出屏幕边界的坐标。

用法：
    python mouse_controller.py position
    python mouse_controller.py size
    python mouse_controller.py move 100 200 [--dry-run]
    python mouse_controller.py click [x] [y] [--dry-run]
    python mouse_controller.py doubleclick [x] [y] [--dry-run]
    python mouse_controller.py rightclick [x] [y] [--dry-run]
    python mouse_controller.py drag 100 200 300 400 [--dry-run]
    python mouse_controller.py scroll 5 [--dry-run]
"""

from __future__ import annotations

import argparse
import time

import pyautogui

# 安全配置
pyautogui.FAILSAFE = True       # 移到左上角急停
pyautogui.PAUSE = 0.1           # 操作间暂停


def screen_size() -> dict:
    """返回屏幕尺寸（只读）。"""
    w, h = pyautogui.size()
    return {"width": w, "height": h}


def position() -> dict:
    """返回当前鼠标坐标（只读）。"""
    x, y = pyautogui.position()
    return {"x": x, "y": y}


def _validate(x: int, y: int) -> None:
    """校验坐标是否在屏幕范围内。"""
    w, h = pyautogui.size()
    if not (0 <= x < w and 0 <= y < h):
        raise ValueError(f"坐标 ({x}, {y}) 超出屏幕范围 {w}x{h}")


def move(x: int, y: int, dry_run: bool = False) -> dict:
    """移动鼠标到绝对坐标。"""
    _validate(x, y)
    if dry_run:
        return {"action": "move", "to": {"x": x, "y": y}, "dry_run": True}
    pyautogui.moveTo(x, y, duration=0.2)
    return {"action": "move", "to": position(), "dry_run": False}


def click(x: int | None, y: int | None, dry_run: bool = False) -> dict:
    """单击。提供坐标则先移动再点击，否则在当前位置点击。"""
    if x is not None and y is not None:
        _validate(x, y)
    if dry_run:
        return {"action": "click", "at": {"x": x, "y": y}, "dry_run": True}
    if x is not None and y is not None:
        pyautogui.click(x, y)
    else:
        pyautogui.click()
    return {"action": "click", "at": position(), "dry_run": False}


def doubleclick(x: int | None, y: int | None, dry_run: bool = False) -> dict:
    """双击。"""
    if x is not None and y is not None:
        _validate(x, y)
    if dry_run:
        return {"action": "doubleclick", "at": {"x": x, "y": y}, "dry_run": True}
    if x is not None and y is not None:
        pyautogui.doubleClick(x, y)
    else:
        pyautogui.doubleClick()
    return {"action": "doubleclick", "at": position(), "dry_run": False}


def rightclick(x: int | None, y: int | None, dry_run: bool = False) -> dict:
    """右键点击。"""
    if x is not None and y is not None:
        _validate(x, y)
    if dry_run:
        return {"action": "rightclick", "at": {"x": x, "y": y}, "dry_run": True}
    if x is not None and y is not None:
        pyautogui.rightClick(x, y)
    else:
        pyautogui.rightClick()
    return {"action": "rightclick", "at": position(), "dry_run": False}


def drag(x1: int, y1: int, x2: int, y2: int, dry_run: bool = False) -> dict:
    """从起点拖拽到终点。"""
    _validate(x1, y1)
    _validate(x2, y2)
    if dry_run:
        return {
            "action": "drag",
            "from": {"x": x1, "y": y1},
            "to": {"x": x2, "y": y2},
            "dry_run": True,
        }
    pyautogui.moveTo(x1, y1, duration=0.15)
    pyautogui.dragTo(x2, y2, duration=0.4, button="left")
    return {"action": "drag", "to": position(), "dry_run": False}


def scroll(clicks: int, dry_run: bool = False) -> dict:
    """滚动滚轮。正数向上，负数向下。"""
    if not -100 <= clicks <= 100:
        raise ValueError("滚动量需在 -100 到 100 之间")
    if dry_run:
        return {"action": "scroll", "clicks": clicks, "dry_run": True}
    pyautogui.scroll(clicks)
    return {"action": "scroll", "clicks": clicks, "dry_run": False}


def _print(data: dict) -> None:
    import json

    print(json.dumps(data, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description="鼠标控制模块")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("position", help="当前鼠标坐标")
    sub.add_parser("size", help="屏幕尺寸")

    p_move = sub.add_parser("move", help="移动到绝对坐标")
    p_move.add_argument("x", type=int)
    p_move.add_argument("y", type=int)
    p_move.add_argument("--dry-run", action="store_true")

    for name, help_text in [
        ("click", "单击"),
        ("doubleclick", "双击"),
        ("rightclick", "右键点击"),
    ]:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("x", type=int, nargs="?")
        p.add_argument("y", type=int, nargs="?")
        p.add_argument("--dry-run", action="store_true")

    p_drag = sub.add_parser("drag", help="拖拽")
    p_drag.add_argument("x1", type=int)
    p_drag.add_argument("y1", type=int)
    p_drag.add_argument("x2", type=int)
    p_drag.add_argument("y2", type=int)
    p_drag.add_argument("--dry-run", action="store_true")

    p_scroll = sub.add_parser("scroll", help="滚动滚轮")
    p_scroll.add_argument("clicks", type=int)
    p_scroll.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()
    dry = getattr(args, "dry_run", False)

    if args.command == "position":
        _print(position())
    elif args.command == "size":
        _print(screen_size())
    elif args.command == "move":
        _print(move(args.x, args.y, dry))
    elif args.command in ("click", "doubleclick", "rightclick"):
        fn = {"click": click, "doubleclick": doubleclick, "rightclick": rightclick}[args.command]
        _print(fn(args.x, args.y, dry))
    elif args.command == "drag":
        _print(drag(args.x1, args.y1, args.x2, args.y2, dry))
    elif args.command == "scroll":
        _print(scroll(args.clicks, dry))


if __name__ == "__main__":
    main()
