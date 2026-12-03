"""DPI 感知与虚拟屏幕工具 —— Windows 专用 API 的安全封装。

本模块只做一件事：把“逻辑坐标 / 物理坐标 / 多显示器虚拟屏幕”
的换算集中到一处，供 mouse_controller.py 等脚本复用。

Windows-only 的代码全部做了防护：在 Linux/macOS 上导入本模块不会
崩溃，所有函数都会退回安全的默认值（见各函数说明），因此可以在
非 Windows 环境下做 py_compile / 导入检查。

提供的能力：
1. ensure_dpi_awareness()：进程 DPI 感知（Per-Monitor V2 优先，
   失败则退回 SetProcessDPIAware），避免高 DPI 下 pyautogui 坐标错位。
2. get_scale_for_window(hwnd)：指定窗口的 DPI 缩放因子（dpi / 96）。
3. virtual_screen()：多显示器虚拟屏幕矩形 (x, y, w, h)，左 / 上方
   的显示器会使 x / y 为负数。
4. is_in_virtual_screen(x, y)：点是否在虚拟屏幕内。
5. to_physical / to_logical：逻辑坐标与物理像素互转。
6. validate_point(x, y)：校验点在虚拟屏幕内，否则 raise ValueError。

注意：validate_point 只校验“是否在虚拟屏幕内”，不拒绝 (0, 0)。
(0, 0) 是 pyautogui 的 Failsafe 急停角，由调用方（mouse_controller
的 _validate）在校验后额外拒绝。
"""

from __future__ import annotations

import ctypes

try:
    # Windows 上才存在 ctypes.windll；Linux/macOS 会抛 AttributeError。
    _windll = ctypes.windll
    _user32 = _windll.user32
    _shcore = _windll.shcore
    _gdi32 = _windll.gdi32
except Exception:  # noqa: BLE001 - 非 Windows 环境：全部退回 dummy
    _windll = None
    _user32 = None
    _shcore = None
    _gdi32 = None

__all__ = [
    "ensure_dpi_awareness",
    "get_scale_for_window",
    "virtual_screen",
    "is_in_virtual_screen",
    "is_windows",
    "to_logical",
    "to_physical",
    "validate_point",
]

# GetSystemMetrics 索引（虚拟屏幕）
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

# GetDeviceCaps 索引：每英寸逻辑像素数（横向）
LOGPIXELSX = 88

# 非 Windows 或取不到真实值时的退路：单块 1920x1080 主屏。
_FALLBACK_VIRTUAL_SCREEN = (0, 0, 1920, 1080)


def is_windows() -> bool:
    """当前是否在 Windows 上（即 Win32 API 是否可用）。"""
    return _windll is not None


def ensure_dpi_awareness() -> bool:
    """让当前进程 DPI 感知，避免高 DPI 缩放下坐标错位。

    优先级：
    1. SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
       （真正的 Per-Monitor V2，Win10 1703+）；
    2. SetProcessDpiAwareness(2)（PROCESS_PER_MONITOR_DPI_AWARE，V1；检查
       HRESULT 为 S_OK 或 E_ACCESSDENIED）；
    3. SetProcessDPIAware()（系统级感知）。
    非 Windows 环境直接返回 False，绝不抛异常。
    """
    if _windll is None:
        return False
    # 1. Per-Monitor V2 (DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == -4)
    try:
        fn = getattr(_user32, "SetProcessDpiAwarenessContext", None)
        if fn is not None:
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_bool
            if fn(ctypes.c_void_p(-4)):
                return True
    except Exception:  # noqa: BLE001 - 旧系统不支持或已设置过时走退路
        pass
    # 2. Per-Monitor V1 (PROCESS_PER_MONITOR_DPI_AWARE == 2)
    #    S_OK (0) 表示设置成功；E_ACCESSDENIED (0x80070005 / -2147024891)
    #    表示进程此前已设置过 DPI 感知。
    try:
        res = int(_shcore.SetProcessDpiAwareness(2))
        if res in (0, -2147024891, 0x80070005):
            return True
    except Exception:  # noqa: BLE001 - 旧系统不支持时走退路
        pass
    # 3. System DPI aware fallback
    try:
        return bool(_user32.SetProcessDPIAware())
    except Exception:  # noqa: BLE001 - 尽力而为，失败也不影响调用方
        return False


def get_scale_for_window(hwnd=None) -> float:
    """返回指定窗口的 DPI 缩放因子（dpi / 96.0）。

    hwnd 为 None 时取主显示器的缩放。非 Windows 或取不到时返回 1.0。
    """
    if _windll is None:
        return 1.0
    if hwnd is not None:
        try:
            dpi = _user32.GetDpiForWindow(hwnd)
            if dpi:
                return dpi / 96.0
        except Exception:  # noqa: BLE001 - 退回设备级 DPI
            pass
    try:
        hdc = _user32.GetDC(0)
        try:
            dpi = _gdi32.GetDeviceCaps(hdc, LOGPIXELSX)
        finally:
            _user32.ReleaseDC(0, hdc)
        if dpi:
            return dpi / 96.0
    except Exception:  # noqa: BLE001 - 取不到就按无缩放处理
        pass
    return 1.0


def virtual_screen() -> tuple[int, int, int, int]:
    """返回多显示器虚拟屏幕矩形 (x, y, w, h)。

    Windows 上取 GetSystemMetrics(SM_XVIRTUALSCREEN/Y/CX/CY)；左方或
    上方的显示器会使 x / y 为负数。非 Windows 或调用失败时返回
    (0, 0, 1920, 1080)。
    """
    if _user32 is None:
        return _FALLBACK_VIRTUAL_SCREEN
    try:
        x = _user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        y = _user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        w = _user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        h = _user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        if w > 0 and h > 0:
            return (int(x), int(y), int(w), int(h))
    except Exception:  # noqa: BLE001 - 取不到就用退路值
        pass
    return _FALLBACK_VIRTUAL_SCREEN


def is_in_virtual_screen(x: float, y: float) -> bool:
    """点 (x, y) 是否在虚拟屏幕内（接受浮点，先四舍五入再判断）。"""
    ix, iy = int(round(x)), int(round(y))
    vx, vy, vw, vh = virtual_screen()
    return vx <= ix < vx + vw and vy <= iy < vy + vh


def to_physical(x: float, y: float, scale: float = 1.0) -> tuple[int, int]:
    """逻辑坐标 -> 物理像素：int(round(coord * scale))。"""
    return int(round(x * scale)), int(round(y * scale))


def to_logical(x: float, y: float, scale: float = 1.0) -> tuple[int, int]:
    """物理像素 -> 逻辑坐标：int(round(coord / scale))。"""
    if scale == 0:
        raise ValueError("scale 不能为 0")
    return int(round(x / scale)), int(round(y / scale))


def validate_point(x: float, y: float) -> tuple[int, int]:
    """校验点在虚拟屏幕内，返回四舍五入后的 (int, int)。

    超出虚拟屏幕时 raise ValueError（附虚拟屏幕范围）。不拒绝 (0, 0)，
    (0, 0) 是 pyautogui Failsafe 急停角，由调用方额外处理。
    """
    ix, iy = int(round(x)), int(round(y))
    vx, vy, vw, vh = virtual_screen()
    if not (vx <= ix < vx + vw and vy <= iy < vy + vh):
        raise ValueError(
            f"坐标 ({ix}, {iy}) 超出虚拟屏幕范围 "
            f"({vx}, {vy}, {vw}x{vh})"
        )
    return ix, iy
