"""鼠标控制模块 —— 带安全机制的鼠标自动化封装。

安全机制：
1. Failsafe 急停：鼠标移到屏幕左上角 (0,0) 可立即中止所有操作。
   因此 (0, 0) 本身也被 _validate 明确拒绝作为目标坐标。
2. DPI 感知：启动时调用 dpi_utils.ensure_dpi_awareness()，避免
   高 DPI 缩放下坐标错位；坐标按多显示器虚拟屏幕校验，左 / 上方
   显示器的负坐标是合法的。
3. 操作间暂停：pyautogui.PAUSE = 0，所有停顿由本模块显式管理
   （dwell / hold / 落点校验等待），不依赖全局 PAUSE。
4. dry-run 预览：只打印将要执行的操作，不实际移动鼠标。
5. 坐标范围校验：拒绝超出虚拟屏幕边界的坐标；浮点坐标先
   int(round()) 再校验；点击类操作 x 和 y 必须成对提供，只给
   一个时拒绝，绝不悄悄退回当前位置点击。
6. 落点校验：move / drag 后等待 0.05 秒读回实际位置，误差 ≤2px
   才算 landed，否则最多重试 3 次，结果里如实报告。

用法：
    python mouse_controller.py position
    python mouse_controller.py size
    python mouse_controller.py move 100 200 [--dry-run]
    python mouse_controller.py click [x] [y] [--dry-run]
    python mouse_controller.py doubleclick [x] [y] [--interval 0.12] [--dry-run]
    python mouse_controller.py rightclick [x] [y] [--dry-run]
    python mouse_controller.py drag 100 200 300 400 [--dry-run]
    python mouse_controller.py scroll 5 [--x X --y Y] [--dry-run]

返回：所有动作统一返回
    {"action", "expected", "actual", "landed", "error_px", "dry_run"}
    再加动作特有字段（如 drag 的 from / attempts，scroll 的 clicks）。
    其中 expected / actual 为 {"x": int, "y": int}；landed 表示最终
    位置与 expected 的误差 ≤2px；dry_run 下不执行任何操作，landed
    按 dry_run 前的实际位置如实计算。失败时 main() 打印结构化 JSON
    {"error": <异常类名>, "message": <说明>} 并以 exit code 1 退出。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time

import pyautogui

try:
    # 与 dpi_utils.py 同目录部署时使用共享实现。
    from dpi_utils import (
        ensure_dpi_awareness,
        get_scale_for_window,
        to_logical,
        to_physical,
        validate_point,
        virtual_screen,
    )
except ImportError:  # 独立拷贝 mouse_controller.py 时的退路
    def ensure_dpi_awareness() -> bool:
        """无 dpi_utils 时的 no-op：不做 DPI 设置，返回 False。"""
        return False

    def get_scale_for_window(hwnd=None) -> float:
        """无 dpi_utils 时的 no-op：默认无缩放。"""
        return 1.0

    def virtual_screen() -> tuple[int, int, int, int]:
        """无 dpi_utils 时退回主屏尺寸（不支持负坐标的多显示器）。"""
        w, h = pyautogui.size()
        return (0, 0, w, h)

    def validate_point(x: float, y: float) -> tuple[int, int]:
        """无 dpi_utils 时只按主屏校验（0 <= x < w，0 <= y < h）。"""
        ix, iy = int(round(x)), int(round(y))
        w, h = pyautogui.size()
        if not (0 <= ix < w and 0 <= iy < h):
            raise ValueError(f"坐标 ({ix}, {iy}) 超出屏幕范围 {w}x{h}")
        return ix, iy

    def to_physical(x: float, y: float, scale: float = 1.0) -> tuple[int, int]:
        return int(round(x * scale)), int(round(y * scale))

    def to_logical(x: float, y: float, scale: float = 1.0) -> tuple[int, int]:
        if scale == 0:
            raise ValueError("scale 不能为 0")
        return int(round(x / scale)), int(round(y / scale))


# 安全配置
pyautogui.FAILSAFE = True       # 移到左上角急停
pyautogui.PAUSE = 0             # 不用全局暂停，所有停顿显式管理

# 落点校验与点击时序常量
_LAND_TOLERANCE_PX = 2          # 落点误差容限（px）
_MAX_ATTEMPTS = 3               # move / drag 落点重试上限
_DWELL_SECONDS = 0.05           # 点击前：移到目标后停留
_HOLD_SECONDS = 0.05            # 点击时：按下后保持
_DOUBLECLICK_INTERVAL = 0.12    # 双击两次点击之间的间隔（秒）

# 启动时做 DPI 感知（失败也不影响后续操作）。
try:
    ensure_dpi_awareness()
except Exception:  # noqa: BLE001 - DPI 设置是尽力而为
    pass


def screen_size() -> dict:
    """返回屏幕尺寸（只读）。"""
    w, h = pyautogui.size()
    return {"width": w, "height": h}


def position() -> dict:
    """返回当前鼠标坐标（只读）。"""
    x, y = pyautogui.position()
    return {"x": x, "y": y}


def _error_px(expected: dict, actual: dict) -> float:
    """expected 与 actual 之间的欧氏距离（px，保留 2 位小数）。"""
    return round(
        math.hypot(expected["x"] - actual["x"], expected["y"] - actual["y"]),
        2,
    )


def _result(action: str, expected: dict, actual: dict, landed: bool,
            dry_run: bool, **extra) -> dict:
    """统一的动作返回结构。"""
    data = {
        "action": action,
        "expected": expected,
        "actual": actual,
        "landed": landed,
        "error_px": _error_px(expected, actual),
        "dry_run": dry_run,
    }
    data.update(extra)
    return data


def _validate(x: float, y: float) -> tuple[int, int]:
    """校验坐标：先 int(round())，再拒绝 (0, 0)，再按虚拟屏幕校验。

    (0, 0) 是 Failsafe 急停角，绝不能作为目标坐标；虚拟屏幕校验
    接受左 / 上方显示器的负坐标。返回四舍五入后的 (int, int)。
    """
    ix, iy = int(round(x)), int(round(y))
    if ix == 0 and iy == 0:
        raise ValueError(
            "坐标 (0, 0) 是 Failsafe 急停角，禁止作为目标坐标："
            "鼠标移到左上角会立即中止所有操作"
        )
    return validate_point(ix, iy)


def _require_pair(x, y, action: str) -> None:
    """点击类操作：x 和 y 必须同时提供或同时缺省。

    只给一个时 raise ValueError，绝不悄悄退回当前位置点击。
    """
    if (x is None) != (y is None):
        raise ValueError(
            f"{action} 需要同时提供 x 和 y，只给了一个坐标 "
            f"(x={x}, y={y})，拒绝执行"
        )


def move_duration_for_distance(distance_px: float,
                               max_duration: float = 0.2) -> float:
    """Mouse-move duration scaled by distance (speed, 0.4.0).

    Short hops are fast (a 10 px nudge takes 0.05 s); long sweeps keep
    the old 0.2 s ceiling so the pointer stays controllable. Landing
    verification is unchanged — only the transit time shrinks, and a
    failed landing still retries up to ``_MAX_ATTEMPTS`` times.
    """
    distance = max(0.0, float(distance_px))
    if distance <= 0.0:
        return 0.0
    return round(min(float(max_duration), 0.05 + distance / 5000.0), 3)


def _move_to_verified(x: int, y: int, dry_run: bool = False,
                      duration: float | None = None,
                      max_duration: float = 0.2) -> dict:
    """移动到 (x, y) 并校验落点：每次移动后 sleep 0.05 再读位置，
    误差 ≤2px 即 landed，否则最多重试 3 次。

    ``duration`` is the pyautogui transit time; when omitted it is
    scaled by the distance from the current position
    (:func:`move_duration_for_distance`), so short moves no longer pay
    the full 0.2 s. Returns {"expected", "actual", "landed",
    "error_px", "attempts", "duration"}. dry_run 下不移动，attempts
    为 0，landed 按当前实际位置如实计算。
    """
    expected = {"x": x, "y": y}
    if dry_run:
        actual = position()
        err = _error_px(expected, actual)
        return {
            "expected": expected,
            "actual": actual,
            "landed": err <= _LAND_TOLERANCE_PX,
            "error_px": err,
            "attempts": 0,
            "duration": 0.0,
        }
    actual = position()
    err = _error_px(expected, actual)
    landed = err <= _LAND_TOLERANCE_PX
    attempts = 0
    if duration is None:
        duration = move_duration_for_distance(err, max_duration)
    for attempts in range(1, _MAX_ATTEMPTS + 1):
        pyautogui.moveTo(x, y, duration=duration)
        time.sleep(0.05)
        actual = position()
        err = _error_px(expected, actual)
        landed = err <= _LAND_TOLERANCE_PX
        if landed:
            break
    return {
        "expected": expected,
        "actual": actual,
        "landed": landed,
        "error_px": err,
        "attempts": attempts,
        "duration": duration,
    }


def _click_once(button: str = "left") -> None:
    """一次按下-保持-松开：dwell 在调用方做，这里只做 hold 0.05 秒。"""
    pyautogui.mouseDown(button=button)
    time.sleep(_HOLD_SECONDS)
    pyautogui.mouseUp(button=button)


def move(x: float, y: float, dry_run: bool = False) -> dict:
    """移动鼠标到绝对坐标（虚拟屏幕坐标，负坐标合法）。"""
    x, y = _validate(x, y)
    res = _move_to_verified(x, y, dry_run=dry_run)
    return _result("move", res["expected"], res["actual"], res["landed"],
                   dry_run, attempts=res["attempts"], to=res["actual"],
                   duration=res["duration"])


def click(x: float | None = None, y: float | None = None,
          dry_run: bool = False) -> dict:
    """单击。提供坐标则先移动（带落点校验）再点击；都不提供时在
    当前位置点击；只提供一个坐标时拒绝，绝不悄悄点当前位置。

    点击时序：移到目标后 dwell 0.05 秒，按下后 hold 0.05 秒再松开。
    """
    _require_pair(x, y, "click")
    if x is not None and y is not None:
        x, y = _validate(x, y)
        expected = {"x": x, "y": y}
    else:
        expected = position()
    if dry_run:
        actual = position()
        landed = _error_px(expected, actual) <= _LAND_TOLERANCE_PX
        return _result("click", expected, actual, landed, True, at=actual)
    if x is not None and y is not None:
        _move_to_verified(x, y)
    time.sleep(_DWELL_SECONDS)
    _click_once(button="left")
    actual = position()
    landed = _error_px(expected, actual) <= _LAND_TOLERANCE_PX
    return _result("click", expected, actual, landed, False, at=actual)


def doubleclick(x: float | None = None, y: float | None = None,
                dry_run: bool = False,
                interval: float = _DOUBLECLICK_INTERVAL) -> dict:
    """双击：两次点击之间间隔 interval 秒（默认 0.12，可配置）。
    其余规则与 click 相同（坐标成对、落点校验、dwell + hold）。"""
    _require_pair(x, y, "doubleclick")
    interval = float(interval)
    if interval < 0:
        raise ValueError("双击间隔 interval 不能为负数")
    if x is not None and y is not None:
        x, y = _validate(x, y)
        expected = {"x": x, "y": y}
    else:
        expected = position()
    if dry_run:
        actual = position()
        landed = _error_px(expected, actual) <= _LAND_TOLERANCE_PX
        return _result("doubleclick", expected, actual, landed, True,
                       interval=interval, at=actual)
    if x is not None and y is not None:
        _move_to_verified(x, y)
    time.sleep(_DWELL_SECONDS)
    _click_once(button="left")
    time.sleep(interval)
    _click_once(button="left")
    actual = position()
    landed = _error_px(expected, actual) <= _LAND_TOLERANCE_PX
    return _result("doubleclick", expected, actual, landed, False,
                   interval=interval, at=actual)


def rightclick(x: float | None = None, y: float | None = None,
               dry_run: bool = False) -> dict:
    """右键点击。规则与 click 相同（坐标成对、落点校验、dwell + hold）。"""
    _require_pair(x, y, "rightclick")
    if x is not None and y is not None:
        x, y = _validate(x, y)
        expected = {"x": x, "y": y}
    else:
        expected = position()
    if dry_run:
        actual = position()
        landed = _error_px(expected, actual) <= _LAND_TOLERANCE_PX
        return _result("rightclick", expected, actual, landed, True, at=actual)
    if x is not None and y is not None:
        _move_to_verified(x, y)
    time.sleep(_DWELL_SECONDS)
    _click_once(button="right")
    actual = position()
    landed = _error_px(expected, actual) <= _LAND_TOLERANCE_PX
    return _result("rightclick", expected, actual, landed, False, at=actual)


def drag(x1: float, y1: float, x2: float, y2: float,
         dry_run: bool = False) -> dict:
    """从起点拖拽到终点。

    时序：移到起点（带落点校验），sleep 0.15，按下左键，sleep 0.1，
    按住拖到终点（时长按距离缩放：min 0.1 / max 0.5 秒，
    距离 / 3000），松开，sleep 0.05 后校验终点落点；终点误差 >2px
    时整个拖拽最多重试 3 次。
    """
    x1, y1 = _validate(x1, y1)
    x2, y2 = _validate(x2, y2)
    start = {"x": x1, "y": y1}
    end = {"x": x2, "y": y2}
    distance = math.hypot(x2 - x1, y2 - y1)
    duration = min(0.5, max(0.1, distance / 3000.0))
    if dry_run:
        actual = position()
        landed = _error_px(end, actual) <= _LAND_TOLERANCE_PX
        return _result("drag", end, actual, landed, True,
                       **{"from": start, "to": actual,
                          "duration": round(duration, 3), "attempts": 0})
    actual = position()
    landed = _error_px(end, actual) <= _LAND_TOLERANCE_PX
    attempts = 0
    for attempts in range(1, _MAX_ATTEMPTS + 1):
        _move_to_verified(x1, y1, duration=0.15)
        time.sleep(0.15)
        pyautogui.mouseDown(button="left")
        time.sleep(0.1)
        # 按住左键拖动（不用 dragTo，避免重复按下 / 松开）。
        pyautogui.moveTo(x2, y2, duration=duration)
        pyautogui.mouseUp(button="left")
        time.sleep(0.05)
        actual = position()
        landed = _error_px(end, actual) <= _LAND_TOLERANCE_PX
        if landed:
            break
    return _result("drag", end, actual, landed, False,
                   **{"from": start, "to": actual,
                      "duration": round(duration, 3),
                      "attempts": attempts})


def scroll(clicks: int, x: float | None = None, y: float | None = None,
           dry_run: bool = False) -> dict:
    """滚动滚轮。正数向上，负数向下，限幅 -100 到 100。

    可选 x, y：成对提供时先移动到该位置（带落点校验）再滚动；
    只给一个时拒绝。结果包含滚动时的位置。
    """
    clicks = int(round(clicks))
    if not -100 <= clicks <= 100:
        raise ValueError("滚动量需在 -100 到 100 之间")
    _require_pair(x, y, "scroll")
    if x is not None and y is not None:
        x, y = _validate(x, y)
        expected = {"x": x, "y": y}
    else:
        expected = position()
    if dry_run:
        actual = position()
        landed = _error_px(expected, actual) <= _LAND_TOLERANCE_PX
        return _result("scroll", expected, actual, landed, True,
                       clicks=clicks, at=actual)
    landed = True
    if x is not None and y is not None:
        res = _move_to_verified(x, y)
        landed = res["landed"]
    pyautogui.scroll(clicks)
    actual = position()
    if x is not None and y is not None:
        landed = _error_px(expected, actual) <= _LAND_TOLERANCE_PX
    return _result("scroll", expected, actual, landed, False,
                   clicks=clicks, at=actual)


def _print(data: dict) -> None:
    print(json.dumps(data, ensure_ascii=False))


def main() -> None:
    # 启动时再做一次 DPI 感知（模块导入时已做过一次；本函数内部
    # 不抛异常，失败也不影响后续操作）。
    try:
        ensure_dpi_awareness()
    except Exception:  # noqa: BLE001 - DPI 设置是尽力而为
        pass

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
        if name == "doubleclick":
            p.add_argument("--interval", type=float,
                           default=_DOUBLECLICK_INTERVAL,
                           help="双击间隔（秒，默认 0.12）")
        p.add_argument("--dry-run", action="store_true")

    p_drag = sub.add_parser("drag", help="拖拽")
    p_drag.add_argument("x1", type=int)
    p_drag.add_argument("y1", type=int)
    p_drag.add_argument("x2", type=int)
    p_drag.add_argument("y2", type=int)
    p_drag.add_argument("--dry-run", action="store_true")

    p_scroll = sub.add_parser("scroll", help="滚动滚轮")
    p_scroll.add_argument("clicks", type=int)
    p_scroll.add_argument("--x", type=int, default=None,
                          help="滚动前先移动到的 x 坐标（须与 --y 成对）")
    p_scroll.add_argument("--y", type=int, default=None,
                          help="滚动前先移动到的 y 坐标（须与 --x 成对）")
    p_scroll.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()
    dry = getattr(args, "dry_run", False)

    try:
        if args.command == "position":
            _print(position())
        elif args.command == "size":
            _print(screen_size())
        elif args.command == "move":
            _print(move(args.x, args.y, dry))
        elif args.command in ("click", "doubleclick", "rightclick"):
            # 只给一个坐标时 CLI 在这里就拒绝（函数内也会再校验）。
            _require_pair(args.x, args.y, args.command)
            if args.command == "click":
                _print(click(args.x, args.y, dry))
            elif args.command == "doubleclick":
                _print(doubleclick(args.x, args.y, dry, args.interval))
            else:
                _print(rightclick(args.x, args.y, dry))
        elif args.command == "drag":
            _print(drag(args.x1, args.y1, args.x2, args.y2, dry))
        elif args.command == "scroll":
            _require_pair(args.x, args.y, "scroll")
            _print(scroll(args.clicks, args.x, args.y, dry))
    except (ValueError, pyautogui.FailSafeException, OSError) as exc:
        # 结构化 JSON 错误：Failsafe 急停、坐标越界、IO 失败都走这里。
        print(json.dumps(
            {"error": type(exc).__name__, "message": str(exc)},
            ensure_ascii=False,
        ))
        sys.exit(1)


if __name__ == "__main__":
    main()
