"""界面状态识别模块 —— 用程序化像素 / Win32 数据替代截图视觉估算。

背景（2026-12-03 微信 4.x 两次端到端实测暴露的 7 类识别错误）：
E1 控件识别：Qt 自绘窗口无标准 Edit 控件，api_write 返回「未找到 Edit 控件」
E2 窗口状态：最小化到托盘时 IsWindowVisible=False，仅列标题不足以判断
E3 渲染状态：Qt 渲染滞后，点击后立即截图可能与点击前像素完全一致
E4 坐标识别：按放大截图视觉估算的坐标存在缩放偏差，误点相邻会话
E5 列表结构：会话列表按新消息实时重排，固定行号失效
E6 弹出层状态：表情面板等临时弹出层失焦即关闭，跨命令调用非原子
E7 发送前校验：无输入框内容校验，存在误发空/错内容风险

对应能力：
    windows / activate          -> E2、E6（前台校验）
    color_segments / highlight_row -> E4、E5
    grid_centers                -> E4（表情网格）
    verify_region               -> E7
    wait_for_change             -> E3
    atomic_flow                 -> E6

用法（box 均为屏幕绝对像素 x0,y0,x1,y1）：
    python ui_detect.py window 微信
    python ui_detect.py highlight shot.png 630,34,870,680
    python ui_detect.py grid shot.png 660,110,1130,430 yellow
    python ui_detect.py check shot.png 878,524,1438,634 yellow 15
    python ui_detect.py wait 558,34,1454,682 --timeout 6
"""

from __future__ import annotations

import argparse
import ctypes
import json
import time
from ctypes import wintypes

from PIL import Image, ImageChops

u = ctypes.windll.user32
u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
u.GetWindowRect.restype = wintypes.BOOL
u.IsWindowVisible.argtypes = [wintypes.HWND]
u.IsWindowVisible.restype = wintypes.BOOL
u.GetForegroundWindow.restype = wintypes.HWND
u.SetForegroundWindow.argtypes = [wintypes.HWND]
u.SetForegroundWindow.restype = wintypes.BOOL
u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
u.BringWindowToTop.argtypes = [wintypes.HWND]

SW_RESTORE = 9

# 颜色阈值针对浅色主题、微信 4.x 实测；深色主题或其他应用需重新标定
WECHAT_GREEN = {"r_max": 100, "g_min": 150, "b_max": 170}
EMOJI_YELLOW = {"r_min": 190, "g_min": 120, "g_max": 235, "b_max": 140, "r_gt_g": True}
COLORS = {"green": WECHAT_GREEN, "yellow": EMOJI_YELLOW}


def _match(rgb, spec: dict) -> bool:
    r, g, b = rgb[:3]
    if "r_min" in spec and r < spec["r_min"]:
        return False
    if "r_max" in spec and r > spec["r_max"]:
        return False
    if "g_min" in spec and g < spec["g_min"]:
        return False
    if "g_max" in spec and g > spec["g_max"]:
        return False
    if "b_min" in spec and b < spec["b_min"]:
        return False
    if "b_max" in spec and b > spec["b_max"]:
        return False
    if spec.get("r_gt_g") and not r > g:
        return False
    return True


def _rect(hwnd) -> list[int]:
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


def windows(keyword: str | None = None) -> list[dict]:
    """枚举顶层窗口，返回 hwnd / 标题 / 类名 / 可见性 / 矩形（解决 E2）。"""
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found: list[dict] = []

    def cb(hwnd, _):
        n = u.GetWindowTextLengthW(hwnd)
        if not n:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if keyword and keyword.lower() not in title.lower():
            return True
        cls = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, cls, 256)
        found.append({
            "hwnd": int(hwnd),
            "title": title,
            "class": cls.value,
            "visible": bool(u.IsWindowVisible(hwnd)),
            "rect": _rect(hwnd),
        })
        return True

    u.EnumWindows(proc(cb), 0)
    return found


def activate(hwnd: int, settle: float = 0.35) -> dict:
    """恢复窗口并置前，同时校验前台归属（解决 E2、E6）。

    WorkBuddy 等宿主会反复抢占前台，因此每次点击前都应重新调用本函数。
    """
    u.ShowWindow(hwnd, SW_RESTORE)
    u.BringWindowToTop(hwnd)
    u.SetForegroundWindow(hwnd)
    time.sleep(settle)
    fg = u.GetForegroundWindow()
    return {
        "hwnd": int(hwnd),
        "foreground": int(fg),
        "active": fg == hwnd,
        "rect": _rect(hwnd),
        "hint": "每次点击前重新调用；active=False 时不要继续点击",
    }


def parse_box(box) -> tuple[int, int, int, int]:
    parts = [int(v) for v in box.replace(" ", "").split(",")] if isinstance(box, str) else list(box)
    if len(parts) != 4:
        raise ValueError("box 需为 x0,y0,x1,y1")
    x0, y0, x1, y1 = parts
    if x1 <= x0 or y1 <= y0:
        raise ValueError("box 坐标非法")
    return x0, y0, x1, y1


def color_segments(image, box, color: dict = WECHAT_GREEN,
                   threshold: int = 15, gap: int = 4) -> dict:
    """在区域内按颜色统计像素，返回行/列方向的连续段与中心（解决 E4、E5）。"""
    x0, y0, x1, y1 = parse_box(box)
    img = image.convert("RGB")
    cols: dict[int, int] = {}
    rows: dict[int, int] = {}
    matched = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if _match(img.getpixel((x, y)), color):
                cols[x] = cols.get(x, 0) + 1
                rows[y] = rows.get(y, 0) + 1
                matched += 1

    def segments(d: dict[int, int]) -> list[dict]:
        ks = sorted(k for k, v in d.items() if v > threshold)
        out: list[dict] = []
        if not ks:
            return out
        s = p = ks[0]
        for k in ks[1:]:
            if k - p > gap:
                out.append({"start": s, "end": p, "center": (s + p) // 2})
                s = k
            p = k
        out.append({"start": s, "end": p, "center": (s + p) // 2})
        return out

    cs, rs = segments(cols), segments(rows)
    return {
        "col_segments": cs,
        "row_segments": rs,
        "cols": [s["center"] for s in cs],
        "rows": [s["center"] for s in rs],
        "matched_pixels": matched,
    }


def highlight_row(image, box, color: dict = WECHAT_GREEN,
                  threshold: int = 15, min_height: int = 40) -> dict:
    """检测列表当前选中（高亮）行的中心与行高（解决 E5）。

    实测微信会话列表：高亮段 (180,244)，中心 212，行高 65 px；
    相邻行中心 = center ± row_height。列表重排后必须重新检测。
    """
    data = color_segments(image, box, color, threshold)
    main = [s for s in data["row_segments"] if s["end"] - s["start"] + 1 >= min_height]
    if not main:
        return {"found": False, "hint": "未检测到高亮行；不要据此判定点击失败（可能渲染滞后）"}
    s = main[0]
    return {
        "found": True,
        "center": s["center"],
        "top": s["start"],
        "bottom": s["end"],
        "row_height": s["end"] - s["start"] + 1,
        "hint": "相邻行 = center ± row_height；列表重排时重新检测",
    }


def grid_centers(image, box, color: dict = EMOJI_YELLOW,
                 threshold: int = 15, gap: int = 4) -> dict:
    """检测规则网格（如表情面板）的行列中心（解决 E4）。

    实测微信表情面板：10 列中心 696..1092、5 行中心 226..402，间距 44 px；
    第一行第一列即黄脸「微笑」。
    """
    data = color_segments(image, box, color, threshold, gap)
    first = [data["cols"][0], data["rows"][0]] if data["cols"] and data["rows"] else None
    return {
        "cols": data["cols"],
        "rows": data["rows"],
        "first": first,
        "matched_pixels": data["matched_pixels"],
    }


def verify_region(image, box, color: dict = EMOJI_YELLOW, threshold: int = 15) -> dict:
    """校验目标区域是否出现预期内容（解决 E7：发送前确认输入框非空）。"""
    x0, y0, x1, y1 = parse_box(box)
    img = image.convert("RGB")
    matched = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if _match(img.getpixel((x, y)), color):
                matched += 1
    return {
        "matched_pixels": matched,
        "threshold": threshold,
        "passed": matched >= threshold,
        "hint": "发送前校验：passed=False 时拒绝点击发送",
    }


def wait_for_change(box, timeout: float = 6.0, interval: float = 0.5,
                    baseline=None) -> dict:
    """等待画面变化，避免把渲染滞后误判为点击失败（解决 E3）。"""
    import pyautogui

    box_t = parse_box(box)
    base = (baseline or pyautogui.screenshot()).crop(box_t).convert("RGB")
    start = time.time()
    while time.time() - start < timeout:
        time.sleep(interval)
        cur = pyautogui.screenshot().crop(box_t).convert("RGB")
        if ImageChops.difference(base, cur).convert("L").getbbox():
            return {"changed": True, "waited_s": round(time.time() - start, 2)}
    return {
        "changed": False,
        "waited_s": round(time.time() - start, 2),
        "warning": "超时未观察到变化：渲染可能滞后，不得判定点击失败",
    }


def atomic_flow(steps: list[tuple[str, object]]) -> dict:
    """在同一进程内顺序执行一组 UI 步骤（解决 E6：弹出层跨调用会失焦关闭）。

    steps: [(步骤名, 无参可调用)]。任一步返回 {"ok": False} 或 {"passed": False}
    即中止，避免把未完成的内容提交/发送出去。
    """
    results: list[dict] = []
    for name, fn in steps:
        try:
            result = fn()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "failed_step": name, "error": repr(exc), "results": results}
        results.append({"step": name, "result": result})
        if isinstance(result, dict) and (result.get("ok") is False or result.get("passed") is False):
            return {"ok": False, "failed_step": name, "results": results}
    return {"ok": True, "results": results}


def _load_image(path: str):
    return Image.open(path)


def main() -> None:
    parser = argparse.ArgumentParser(description="界面状态识别（程序化，不依赖视觉估算）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_win = sub.add_parser("window", help="枚举窗口及可见性/矩形")
    p_win.add_argument("keyword", nargs="?")

    p_hl = sub.add_parser("highlight", help="检测列表高亮行")
    p_hl.add_argument("image")
    p_hl.add_argument("box")
    p_hl.add_argument("--color", choices=list(COLORS), default="green")

    p_grid = sub.add_parser("grid", help="检测规则网格行列中心")
    p_grid.add_argument("image")
    p_grid.add_argument("box")
    p_grid.add_argument("--color", choices=list(COLORS), default="yellow")

    p_check = sub.add_parser("check", help="校验区域是否出现预期内容")
    p_check.add_argument("image")
    p_check.add_argument("box")
    p_check.add_argument("--color", choices=list(COLORS), default="yellow")
    p_check.add_argument("--threshold", type=int, default=15)

    p_wait = sub.add_parser("wait", help="等待画面变化")
    p_wait.add_argument("box")
    p_wait.add_argument("--timeout", type=float, default=6.0)
    p_wait.add_argument("--interval", type=float, default=0.5)

    args = parser.parse_args()
    if args.command == "window":
        out = windows(args.keyword)
    elif args.command == "highlight":
        out = highlight_row(_load_image(args.image), args.box, COLORS[args.color])
    elif args.command == "grid":
        out = grid_centers(_load_image(args.image), args.box, COLORS[args.color])
    elif args.command == "check":
        out = verify_region(_load_image(args.image), args.box, COLORS[args.color], args.threshold)
    else:
        out = wait_for_change(args.box, args.timeout, args.interval)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
