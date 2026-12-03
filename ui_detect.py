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

2026-12-03 补丁（在本仓库本地版已有的 parse_box / highlight_row /
grid_centers 小修基础上继续加固）：
- DPI：导入 dpi_utils.ensure_dpi_awareness / get_scale_for_window，
  不存在时用本文件内置的 Windows 后备实现（SetProcessDpiAwareness /
  SetProcessDPIAware），非 Windows 平台直接返回 False，绝不崩溃；
  模块加载与 main() 入口都会调用一次。
- windows()/activate() 除 window_rect（原 rect 键保留）外，另用
  GetClientRect + ClientToScreen 返回 client_rect（内容区屏幕坐标）。
- verify_region 默认不再只查黄色：按“非背景像素占比”校验内容是否出现
  （默认阈值 0.5% 面积占比）；黄色检查仅保留为 emoji 模式（--mode emoji
  或 --color yellow），阈值一律按面积占比计，旧的绝对像素数按 area 换算。
- wait_for_change 要求变化像素 > max(50, 0.1% 面积) 且 0.3s 后二次采样
  仍超阈值（防单帧抖动），返回 changed_pixels。
- highlight_row 取匹配像素最多的行段（本地版取最长段；匹配像素更能
  代表“最大的高亮块”），min_height 由实测行距（行中心间距中位数）
  的一半推导，不再硬编码 40。
- grid_centers 校验行列间距中位数（实测约 44px），剔除偏离中位数 >25%
  的离群中心（本地版容差为 0.5x~1.5x，现收紧到 25%），要求过滤后
  至少 2 行 2 列，返回间距信息与 valid 标志。
- activate 检查 SetForegroundWindow 返回值，2s 内轮询
  GetForegroundWindow()==hwnd，失败返回 ok=False。
- color_segments：parse_box 在本地版拒绝负坐标/倒置 box 的基础上，
  增加图片边界检查（越界抛清晰 ValueError）；计数优先用 NumPy
  向量化，其次用 Pillow load() 像素访问，仅在两者都不可用时退回
  逐像素 getpixel 循环。
- atomic_flow 要求每步返回 {"ok": bool}（缺失/None/非 dict 即失败；
  仅含 passed 的旧式结果按 passed 折算），支持每步超时；文档明确：
  失败即中止，但不是事务——已完成的步骤不会回滚。
- 魔法数字全部收敛为带注释的模块常量（注明来源）。

用法（box 均为屏幕绝对像素 x0,y0,x1,y1）：
    python ui_detect.py window 微信
    python ui_detect.py highlight shot.png 630,34,870,680
    python ui_detect.py highlight shot.png 630,34,870,680 --color green
    python ui_detect.py grid shot.png 660,110,1130,430
    python ui_detect.py grid shot.png 660,110,1130,430 yellow
    python ui_detect.py grid shot.png 660,110,1130,430 --color yellow
    python ui_detect.py check shot.png 878,524,1438,634
    python ui_detect.py check shot.png 878,524,1438,634 --mode emoji --threshold 0.01
    python ui_detect.py check shot.png 878,524,1438,634 yellow 0.01
    python ui_detect.py wait 558,34,1454,682 --timeout 6
"""

from __future__ import annotations

import argparse
import ctypes
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from ctypes import wintypes

# Pillow 缺失时模块仍可导入，图像函数使用时再报明确错误。
try:
    from PIL import Image, ImageChops
except ImportError:
    Image = None  # type: ignore[assignment]
    ImageChops = None  # type: ignore[assignment]

try:
    import numpy as _np
except ImportError:
    _np = None

# ---------------------------------------------------------------------------
# DPI 感知：优先用仓库 dpi_utils，不存在时用内置后备实现。
# ---------------------------------------------------------------------------
try:
    from dpi_utils import ensure_dpi_awareness as _imported_ensure_dpi_awareness
    # dpi_utils 的缩放函数名为 get_scale_for_window（dpi / 96.0）。
    from dpi_utils import get_scale_for_window as _imported_get_dpi_scale
except ImportError:
    _imported_ensure_dpi_awareness = None
    _imported_get_dpi_scale = None


def _local_ensure_dpi_awareness() -> bool:
    """内置 DPI 后备：SetProcessDpiAwareness(2) 失败则退回 SetProcessDPIAware。

    非 Windows 平台返回 False。任何异常都吞掉——DPI 失败绝不能阻断主流程。
    """
    if sys.platform != "win32":
        return False
    try:
        shcore = ctypes.windll.shcore  # type: ignore[attr-defined]
        # PROCESS_PER_MONITOR_DPI_AWARE = 2；S_OK == 0
        if shcore.SetProcessDpiAwareness(2) == 0:
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        return bool(ctypes.windll.user32.SetProcessDPIAware())  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return False


def _local_get_dpi_scale(hwnd: int | None = None) -> float:
    """内置 DPI 缩放后备：取不到时返回 1.0（即按 96 DPI 计）。"""
    if sys.platform != "win32":
        return 1.0
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if hwnd and hasattr(user32, "GetDpiForWindow"):
            return user32.GetDpiForWindow(hwnd) / 96.0
        gdc = ctypes.windll.gdi32.GetDeviceCaps  # type: ignore[attr-defined]
        hdc = user32.GetDC(0)
        try:
            return gdc(hdc, 88) / 96.0  # LOGPIXELSX == 88
        finally:
            user32.ReleaseDC(0, hdc)
    except Exception:  # noqa: BLE001
        return 1.0


def ensure_dpi_awareness() -> bool:
    """启用进程 DPI 感知：优先 dpi_utils，否则用内置后备实现。"""
    if _imported_ensure_dpi_awareness is not None:
        try:
            return bool(_imported_ensure_dpi_awareness())
        except Exception:  # noqa: BLE001
            return _local_ensure_dpi_awareness()
    return _local_ensure_dpi_awareness()


def get_dpi_scale(hwnd: int | None = None) -> float:
    """返回指定窗口（或主显示器）的 DPI 缩放因子，取不到时为 1.0。"""
    if _imported_get_dpi_scale is not None:
        try:
            return float(_imported_get_dpi_scale(hwnd))
        except Exception:  # noqa: BLE001
            return _local_get_dpi_scale(hwnd)
    return _local_get_dpi_scale(hwnd)


try:
    _DPI_AWARE = ensure_dpi_awareness()
except Exception:  # noqa: BLE001 - 启动时 DPI 失败不阻断导入
    _DPI_AWARE = False

# ---------------------------------------------------------------------------
# Win32 句柄（非 Windows 平台为 None，窗口函数返回明确错误/空列表）。
# ---------------------------------------------------------------------------
try:
    u = ctypes.windll.user32  # type: ignore[attr-defined]
except AttributeError:
    u = None  # type: ignore[assignment]

SW_SHOW = 5
SW_RESTORE = 9
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002
ASFW_ANY = 0xFFFFFFFF

# --- 魔法数字收敛（来源见各注释）-------------------------------------------
# Colour thresholds calibrated for a light theme, WeChat 4.x;
# re-calibrate for dark themes or other apps. Values may be
# overridden via config.json (colour_thresholds); when no config
# file exists the defaults below apply unchanged.
WECHAT_GREEN = {"r_max": 100, "g_min": 150, "b_max": 170}
EMOJI_YELLOW = {"r_min": 190, "g_min": 120, "g_max": 235, "b_max": 140, "r_gt_g": True}

# verify_region: minimum proportion of non-background pixels
# (fraction of region area) that counts as content present (0.5%).
VERIFY_CONTENT_FRACTION = 0.005

# --- Config overrides (trivial, safe) ------------------------------------
# Only well-formed config values replace the constants above; any
# missing, malformed or partial config leaves the defaults in place,
# so detection logic and behaviour are unchanged without config.json.
try:
    from config import load_config as _ui_load_config

    _ui_cfg = _ui_load_config()
    _ui_thresholds = _ui_cfg.get("colour_thresholds") or {}
    if isinstance(_ui_thresholds.get("wechat_green"), dict):
        WECHAT_GREEN = dict(_ui_thresholds["wechat_green"])
    if isinstance(_ui_thresholds.get("emoji_yellow"), dict):
        EMOJI_YELLOW = dict(_ui_thresholds["emoji_yellow"])
    _ui_verify = _ui_cfg.get("verify_region") or {}
    if isinstance(_ui_verify.get("min_proportion"), (int, float)):
        VERIFY_CONTENT_FRACTION = float(_ui_verify["min_proportion"])
except Exception:  # noqa: BLE001 - config is optional; keep defaults
    pass

COLORS = {"green": WECHAT_GREEN, "yellow": EMOJI_YELLOW}
# verify_region：像素与众数背景色任一通道差超过该值即算“非背景”。
BACKGROUND_DELTA = 30
# verify_region：单独统计的“深色像素”定义（各通道均低于该值即算深色）。
DARK_PIXEL_MAX = 80

# wait_for_change：变化像素下限 = max(绝对下限, 面积占比)。
WAIT_MIN_CHANGED_PIXELS = 50
WAIT_CHANGED_FRACTION = 0.001  # 0.1% 面积
# wait_for_change：确认变化需二次采样，间隔与采样次数。
PERSISTENCE_DELAY_S = 0.3
PERSISTENCE_SAMPLES = 2
# wait_for_change：灰度差分高于该值（0-255）的像素计为变化。
DIFF_PIXEL_THRESHOLD = 10

# highlight_row：行高下限的绝对保底（行距推导失败时用）。
MIN_ROW_HEIGHT_PX = 8
# highlight_row：min_height 默认取行距中位数的一半。
ROW_HEIGHT_FROM_PITCH = 0.5

# grid_centers：微信表情面板实测行列间距（2026-12-03：10 列 696..1092、
# 5 行 226..402，间距约 44px）。
GRID_EXPECTED_PITCH_PX = 44
# grid_centers：间距偏离中位数超过该比例即判为离群中心并剔除。
GRID_OUTLIER_TOLERANCE = 0.25
GRID_MIN_ROWS = 2
GRID_MIN_COLS = 2

# activate：置前重试总超时与轮询间隔；成功后等待界面稳定的时间。
ACTIVATE_TIMEOUT_S = 2.0
ACTIVATE_POLL_INTERVAL_S = 0.1
ACTIVATE_SETTLE_S = 0.35


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


if u is not None:
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.GetWindowRect.restype = wintypes.BOOL
    u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.GetClientRect.restype = wintypes.BOOL
    u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(_POINT)]
    u.ClientToScreen.restype = wintypes.BOOL
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.IsWindowVisible.restype = wintypes.BOOL
    u.IsIconic.argtypes = [wintypes.HWND]
    u.IsIconic.restype = wintypes.BOOL
    u.GetForegroundWindow.restype = wintypes.HWND
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.SetForegroundWindow.restype = wintypes.BOOL
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.BringWindowToTop.argtypes = [wintypes.HWND]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    u.AttachThreadInput.restype = wintypes.BOOL
    u.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    u.AllowSetForegroundWindow.restype = wintypes.BOOL
    u.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]


def _require_user32():
    if u is None:
        raise RuntimeError("仅支持 Windows：当前平台无 user32")
    return u


def _require_pil():
    if Image is None:
        raise RuntimeError("Pillow 未安装，无法处理图像")
    return Image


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


def _client_rect(hwnd) -> list[int] | None:
    """用 GetClientRect + ClientToScreen 返回内容区屏幕坐标 [x0,y0,x1,y1]。

    失败（如窗口已销毁）返回 None；调用方不得因此崩溃。
    """
    try:
        user32 = _require_user32()
        r = wintypes.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(r)):
            return None
        p0 = _POINT(r.left, r.top)
        p1 = _POINT(r.right, r.bottom)
        if not user32.ClientToScreen(hwnd, ctypes.byref(p0)):
            return None
        if not user32.ClientToScreen(hwnd, ctypes.byref(p1)):
            return None
        return [p0.x, p0.y, p1.x, p1.y]
    except Exception:  # noqa: BLE001
        return None


def windows(keyword: str | None = None) -> list[dict]:
    """枚举顶层窗口，返回 hwnd / 标题 / 类名 / 可见性 / 矩形（解决 E2）。

    rect 为窗口矩形（原键保留），client_rect 为内容区屏幕坐标。
    """
    try:
        user32 = _require_user32()
    except RuntimeError:
        return []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found: list[dict] = []

    def cb(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if not n:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if keyword and keyword.lower() not in title.lower():
            return True
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        found.append({
            "hwnd": int(hwnd),
            "title": title,
            "class": cls.value,
            "visible": bool(user32.IsWindowVisible(hwnd)),
            "rect": _rect(hwnd),
            "client_rect": _client_rect(hwnd),
        })
        return True

    user32.EnumWindows(proc(cb), 0)
    return found


def _safe_foreground_hwnd(user32) -> int:
    """Safely read GetForegroundWindow() as int (0 when Windows returns NULL/None)."""
    try:
        return int(user32.GetForegroundWindow() or 0)
    except Exception:  # noqa: BLE001
        return 0


def _show_window_preserving_state(user32, hwnd: int) -> None:
    """Restore if minimized/hidden; otherwise SW_SHOW so maximized windows stay maximized."""
    try:
        is_iconic = bool(user32.IsIconic(hwnd))
    except Exception:  # noqa: BLE001
        is_iconic = False
    try:
        is_visible = bool(user32.IsWindowVisible(hwnd))
    except Exception:  # noqa: BLE001
        is_visible = True
    cmd = SW_RESTORE if (is_iconic or not is_visible) else SW_SHOW
    user32.ShowWindow(hwnd, cmd)


def _force_foreground_attempt(user32, hwnd: int, attempt: int) -> bool:
    """Bring *hwnd* to foreground, escalating past Windows foreground lock on retry.

    Attempt 0: standard ShowWindow + BringWindowToTop + SetForegroundWindow.
    Attempt 1+: AttachThreadInput to current foreground/target threads +
    AllowSetForegroundWindow; if still blocked, send a benign Alt key tap
    (VK_MENU down+up) before SetForegroundWindow.
    """
    _show_window_preserving_state(user32, hwnd)
    if attempt == 0:
        user32.BringWindowToTop(hwnd)
        return bool(user32.SetForegroundWindow(hwnd))

    set_ok = False
    attached: list[tuple[int, int]] = []
    try:
        try:
            user32.AllowSetForegroundWindow(ASFW_ANY)
        except Exception:  # noqa: BLE001
            pass
        cur_tid = 0
        try:
            cur_tid = int(ctypes.windll.kernel32.GetCurrentThreadId() or 0)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            cur_tid = 0
        fg_hwnd = _safe_foreground_hwnd(user32)
        fg_tid = 0
        tgt_tid = 0
        try:
            if fg_hwnd:
                fg_tid = int(user32.GetWindowThreadProcessId(fg_hwnd, None) or 0)
            tgt_tid = int(user32.GetWindowThreadProcessId(hwnd, None) or 0)
        except Exception:  # noqa: BLE001
            pass
        if cur_tid:
            for other_tid in (fg_tid, tgt_tid):
                if other_tid and other_tid != cur_tid and (cur_tid, other_tid) not in attached:
                    try:
                        if user32.AttachThreadInput(cur_tid, other_tid, True):
                            attached.append((cur_tid, other_tid))
                    except Exception:  # noqa: BLE001
                        pass
        if attempt >= 2:
            # Benign Alt press+release unlocks Windows ForegroundLockTimeout
            # for background automation processes (MCP servers).
            try:
                user32.keybd_event(VK_MENU, 0, 0, 0)
                user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
            except Exception:  # noqa: BLE001
                pass
        _show_window_preserving_state(user32, hwnd)
        user32.BringWindowToTop(hwnd)
        set_ok = bool(user32.SetForegroundWindow(hwnd))
    finally:
        for cur_tid, other_tid in reversed(attached):
            try:
                user32.AttachThreadInput(cur_tid, other_tid, False)
            except Exception:  # noqa: BLE001
                pass
    return set_ok


def activate(hwnd: int, settle: float = ACTIVATE_SETTLE_S,
             timeout: float = ACTIVATE_TIMEOUT_S,
             poll_interval: float = ACTIVATE_POLL_INTERVAL_S) -> dict:
    """恢复窗口并置前，同时校验前台归属（解决 E2、E6）。

    检查 SetForegroundWindow 返回值，timeout 秒内轮询
    GetForegroundWindow()==hwnd；若被 Windows 前台锁拦截，自动通过
    AttachThreadInput 与 Alt 解锁重试；超时未成功返回 ok=False，调用方不得继续点击。
    WorkBuddy 等宿主会反复抢占前台，因此每次点击前都应重新调用本函数。
    Polls every *poll_interval* (default 0.1 s; the composite send
    uses 0.02 s) and returns as soon as ownership holds — *timeout*
    is a ceiling, not a fixed wait.
    """
    try:
        user32 = _require_user32()
    except RuntimeError as exc:
        return {"ok": False, "hwnd": int(hwnd), "error": str(exc)}
    target = int(hwnd)
    deadline = time.time() + max(0.0, float(timeout))
    poll = max(0.005, float(poll_interval))
    set_ok = False
    fg = _safe_foreground_hwnd(user32)
    if fg == target:
        set_ok = True
    attempt = 0
    while fg != target:
        if _force_foreground_attempt(user32, target, attempt):
            set_ok = True
        attempt += 1
        step_deadline = min(deadline, time.time() + 0.2)
        while True:
            fg = _safe_foreground_hwnd(user32)
            if fg == target:
                break
            now = time.time()
            if now >= step_deadline:
                break
            time.sleep(min(poll, max(0.0, step_deadline - now)))
        if fg == target or time.time() >= deadline:
            break
    active = fg == target
    if active and settle > 0:
        time.sleep(settle)
    return {
        "ok": active,
        "hwnd": target,
        "foreground": int(fg),
        "active": active,
        "set_foreground_returned": set_ok,
        "rect": _rect(target),
        "client_rect": _client_rect(target),
        "hint": "每次点击前重新调用；active=False 时不要继续点击",
        **({} if active else {"error": "激活超时：前台窗口不是目标窗口"}),
    }


def parse_box(box, image_size: tuple[int, int] | None = None) -> tuple[int, int, int, int]:
    """解析 box 为 (x0, y0, x1, y1)，并做边界校验。

    接受 "x0,y0,x1,y1" 字符串或 4 元组。以下情况 raise ValueError：
    不是 4 个整数、x1 <= x0 或 y1 <= y0（倒置/零面积）、
    x0 < 0 或 y0 < 0（屏幕绝对像素不能为负，本地版已有此检查）。
    传入 image_size=(w, h) 时额外检查 box 不超出图片范围。
    """
    try:
        parts = [int(v) for v in box.replace(" ", "").split(",")] if isinstance(box, str) else list(box)
    except (TypeError, ValueError):
        raise ValueError("box 需为 x0,y0,x1,y1 四个整数") from None
    if len(parts) != 4:
        raise ValueError("box 需为 x0,y0,x1,y1")
    x0, y0, x1, y1 = parts
    if x0 < 0 or y0 < 0:
        raise ValueError(f"box 坐标不能为负：{x0},{y0},{x1},{y1}")
    if x1 <= x0 or y1 <= y0:
        raise ValueError("box 坐标非法")
    if image_size is not None:
        w, h = image_size
        if x1 > w or y1 > h:
            raise ValueError(
                f"box {x0},{y0},{x1},{y1} 超出图片范围（图片 {w}x{h}）"
            )
    return x0, y0, x1, y1


def _match_mask_numpy(arr, color: dict):
    """NumPy 向量化颜色匹配，返回布尔掩码（arr 为 HxWx3 uint8 数组）。"""
    mask = _np.ones(arr.shape[:2], dtype=bool)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    if "r_min" in color:
        mask &= r >= color["r_min"]
    if "r_max" in color:
        mask &= r <= color["r_max"]
    if "g_min" in color:
        mask &= g >= color["g_min"]
    if "g_max" in color:
        mask &= g <= color["g_max"]
    if "b_min" in color:
        mask &= b >= color["b_min"]
    if "b_max" in color:
        mask &= b <= color["b_max"]
    if color.get("r_gt_g"):
        mask &= r > g
    return mask


def _count_matches(region, color: dict) -> tuple[dict[int, int], dict[int, int], int]:
    """统计区域内匹配颜色的像素，返回 (每列计数, 每行计数, 总数)。

    优先 NumPy 向量化，其次 Pillow load() 像素访问，仅在两者都不可用时
    退回逐像素 getpixel 循环。
    """
    w, h = region.size
    if _np is not None:
        try:
            arr = _np.asarray(region)
            mask = _match_mask_numpy(arr, color)
            cols = {x: int(v) for x, v in enumerate(mask.sum(axis=0)) if v}
            rows = {y: int(v) for y, v in enumerate(mask.sum(axis=1)) if v}
            return cols, rows, int(mask.sum())
        except Exception:  # noqa: BLE001 - 回退到 load() 路径
            pass
    cols: dict[int, int] = {}
    rows: dict[int, int] = {}
    matched = 0
    try:
        px = region.load()
        accessor = lambda x, y: px[x, y]  # noqa: E731
    except Exception:  # noqa: BLE001 - 最后退回 getpixel
        accessor = lambda x, y: region.getpixel((x, y))  # noqa: E731
    for y in range(h):
        for x in range(w):
            if _match(accessor(x, y), color):
                cols[x] = cols.get(x, 0) + 1
                rows[y] = rows.get(y, 0) + 1
                matched += 1
    return cols, rows, matched


def color_segments(image, box, color: dict = WECHAT_GREEN,
                   threshold: int = 15, gap: int = 4) -> dict:
    """在区域内按颜色统计像素，返回行/列方向的连续段与中心（解决 E4、E5）。

    box 越界时抛 ValueError。每段附带 pixels（该段内匹配像素总数）。
    threshold 为单行/单列最少匹配像素数（行列方向的连续段判定用）。
    """
    _require_pil()
    x0, y0, x1, y1 = parse_box(box, image.size)
    img = image.convert("RGB")
    region = img.crop((x0, y0, x1, y1))
    cols, rows, matched = _count_matches(region, color)
    # 计数以区域左上角为原点，段坐标需平移回原图坐标。
    cols = {x + x0: v for x, v in cols.items()}
    rows = {y + y0: v for y, v in rows.items()}

    def segments(d: dict[int, int]) -> list[dict]:
        ks = sorted(k for k, v in d.items() if v > threshold)
        out: list[dict] = []
        if not ks:
            return out
        s = p = ks[0]
        for k in ks[1:]:
            if k - p > gap:
                out.append({"start": s, "end": p, "center": (s + p) // 2,
                            "pixels": sum(d[i] for i in range(s, p + 1))})
                s = k
            p = k
        out.append({"start": s, "end": p, "center": (s + p) // 2,
                    "pixels": sum(d[i] for i in range(s, p + 1))})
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
                  threshold: int = 15, min_height: int | None = None) -> dict:
    """检测列表当前选中（高亮）行的中心与行高（解决 E5）。

    实测微信会话列表：高亮段 (180,244)，中心 212，行高 65 px；
    相邻行中心 = center ± row_height。列表重排后必须重新检测。

    多个候选段时取匹配像素最多的段——高亮行是列表里最完整的色块；
    min_height 未指定时由实测行距（行中心间距中位数）的一半推导，
    不再硬编码 40。
    """
    data = color_segments(image, box, color, threshold)
    segs = data["row_segments"]
    if not segs:
        return {"found": False, "hint": "未检测到高亮行；不要据此判定点击失败（可能渲染滞后）"}
    centers = [s["center"] for s in segs]
    pitch = None
    if len(centers) >= 2:
        diffs = [b - a for a, b in zip(centers, centers[1:]) if b > a]
        pitch = statistics.median(diffs) if diffs else None
    if min_height is None:
        min_height = max(MIN_ROW_HEIGHT_PX, int(round(pitch * ROW_HEIGHT_FROM_PITCH))) \
            if pitch else MIN_ROW_HEIGHT_PX
    main = [s for s in segs if s["end"] - s["start"] + 1 >= min_height]
    if not main:
        return {"found": False, "min_height_used": min_height, "row_pitch": pitch,
                "hint": "未检测到高亮行；不要据此判定点击失败（可能渲染滞后）"}
    s = max(main, key=lambda seg: seg["pixels"])  # 匹配像素最多的行段
    return {
        "found": True,
        "center": s["center"],
        "top": s["start"],
        "bottom": s["end"],
        "row_height": s["end"] - s["start"] + 1,
        "row_pitch": pitch,
        "matched_pixels": s["pixels"],
        "min_height_used": min_height,
        "hint": "相邻行 = center ± row_height；列表重排时重新检测",
    }


def _regular_centers(centers: list[int]) -> tuple[list[int], list[int], float | None]:
    """按中位间距校验一维中心序列，剔除间距异常的离群点。

    少于 2 个中心时无法建立间距基准，原样返回（中位间距为 None）。
    以相邻间距的中位数为基准间距，保留与上一个保留点的间距在
    [0.75×, 1.25×] 中位间距内的点（即偏离中位数 >25% 的判为离群，
    本地版容差为 0.5x~1.5x，现按任务要求收紧到 25%），其余记为
    rejected。返回 (kept, rejected, median_gap)。
    """
    if len(centers) < 2:
        return list(centers), [], None
    gaps = [b - a for a, b in zip(centers, centers[1:]) if b > a]
    if not gaps:
        return list(centers), [], None
    median_gap = statistics.median(gaps)
    if median_gap <= 0:
        return list(centers), [], None
    kept = [centers[0]]
    rejected = []
    for c in centers[1:]:
        gap = c - kept[-1]
        if abs(gap - median_gap) <= GRID_OUTLIER_TOLERANCE * median_gap:
            kept.append(c)
        else:
            rejected.append(c)
    return kept, rejected, median_gap


def grid_centers(image, box, color: dict = EMOJI_YELLOW,
                 threshold: int = 15, gap: int = 4,
                 expected_pitch: float | None = None) -> dict:
    """检测规则网格（如表情面板）的行列中心（解决 E4）。

    按各轴中位间距剔除偏离 >25% 的离群中心，过滤后要求至少 2 行 2 列，
    否则 valid=False。默认不强绑固定像素间距（以兼容 150%/200% DPI 屏幕
    及其他应用）；传入 expected_pitch（如 44）时额外校验中位间距在其
    ±25% 以内。

    实测微信表情面板（96 DPI）：10 列中心 696..1092、5 行中心 226..402，
    间距 44 px；第一行第一列即黄脸「微笑」。行列中心先经 _regular_centers
    按中位间距校验，间距异常的离群点会被剔除并报告在 rejected_* 中。
    """
    data = color_segments(image, box, color, threshold, gap)
    cols, rejected_cols, col_pitch = _regular_centers(data["cols"])
    rows, rejected_rows, row_pitch = _regular_centers(data["rows"])
    pitch_ok = True
    if expected_pitch is not None:
        for pitch in (col_pitch, row_pitch):
            if pitch is not None and abs(pitch - expected_pitch) > \
                    GRID_OUTLIER_TOLERANCE * expected_pitch:
                pitch_ok = False
    valid = (len(cols) >= GRID_MIN_COLS and len(rows) >= GRID_MIN_ROWS and pitch_ok)
    first = [cols[0], rows[0]] if cols and rows else None
    hint = ""
    if not valid:
        if expected_pitch is not None and not pitch_ok:
            hint = f"网格校验失败：间距偏离期望 {expected_pitch}px 超过 25%，不要据此点击"
        else:
            hint = "网格校验失败：规则行列不足 2 个，不要据此点击"
    return {
        "cols": cols,
        "rows": rows,
        "first": first,
        "matched_pixels": data["matched_pixels"],
        "col_pitch": col_pitch,
        "row_pitch": row_pitch,
        "expected_pitch": expected_pitch,
        "valid": valid,
        "rejected_cols": rejected_cols,
        "rejected_rows": rejected_rows,
        "hint": hint,
    }


def _region_pixels(region):
    """返回区域像素的可迭代序列（NumPy 数组优先，否则 getdata 列表）。"""
    if _np is not None:
        try:
            return _np.asarray(region)
        except Exception:  # noqa: BLE001
            pass
    return list(region.getdata())


def verify_region(image, box, color: dict | None = None,
                  threshold: float | None = None, mode: str = "content") -> dict:
    """校验目标区域是否出现预期内容（解决 E7：发送前确认输入框非空）。

    默认 mode="content"：统计与众数背景色明显不同（任一通道差 >30）的
    像素占比，>= 0.5% 面积即通过；同时单独统计深色像素数。黄色检查只
    保留为 emoji 模式（mode="emoji"，或传入 color 字典时自动切换），
    用于表情面板等黄色目标。threshold 一律按面积占比计（默认 0.005）；
    传入 >=1 的旧式绝对像素数时按 area 换算并注明。
    兼容旧调用：verify_region(img, box, EMOJI_YELLOW, 15) 仍按 emoji
    模式 + 15 像素换算后的占比判定。
    """
    _require_pil()
    x0, y0, x1, y1 = parse_box(box, image.size)
    img = image.convert("RGB")
    region = img.crop((x0, y0, x1, y1))
    total = (x1 - x0) * (y1 - y0)
    if color is not None:
        mode = "emoji"
    if threshold is None:
        fraction = VERIFY_CONTENT_FRACTION
        legacy_note = None
    elif threshold >= 1:
        fraction = threshold / total
        legacy_note = f"旧式绝对阈值 {threshold} 已按面积换算为占比 {fraction:.5f}"
    else:
        fraction = float(threshold)
        legacy_note = None

    if mode == "emoji":
        spec = color if isinstance(color, dict) else EMOJI_YELLOW
        _cols, _rows, matched = _count_matches(region, spec)
        dark = None
        background = None
    else:
        pixels = _region_pixels(region)
        if _np is not None and isinstance(pixels, _np.ndarray):
            flat = pixels.reshape(-1, 3)
            uniq, counts = _np.unique(flat, axis=0, return_counts=True)
            background = tuple(int(v) for v in uniq[int(counts.argmax())])
            bg = _np.array(background, dtype=int)
            diff = _np.abs(flat.astype(int) - bg).max(axis=1)
            matched = int((diff > BACKGROUND_DELTA).sum())
            dark = int(((flat[:, 0] < DARK_PIXEL_MAX) & (flat[:, 1] < DARK_PIXEL_MAX)
                        & (flat[:, 2] < DARK_PIXEL_MAX)).sum())
        else:
            from collections import Counter
            background = Counter(pixels).most_common(1)[0][0][:3]
            matched = 0
            dark = 0
            for r, g, b in (p[:3] for p in pixels):
                if max(abs(r - background[0]), abs(g - background[1]),
                       abs(b - background[2])) > BACKGROUND_DELTA:
                    matched += 1
                if r < DARK_PIXEL_MAX and g < DARK_PIXEL_MAX and b < DARK_PIXEL_MAX:
                    dark += 1
    proportion = matched / total if total else 0.0
    out = {
        "matched_pixels": matched,
        "total_pixels": total,
        "proportion": round(proportion, 5),
        "threshold": fraction,
        "threshold_fraction": fraction,
        "passed": proportion >= fraction,
        "mode": mode,
        "dark_pixels": dark,
        "background": list(background) if background is not None else None,
        "hint": "发送前校验：passed=False 时拒绝点击发送",
    }
    if legacy_note:
        out["note"] = legacy_note
    return out


def _count_changed_pixels(base, cur) -> int:
    """统计两帧间灰度差分超过 DIFF_PIXEL_THRESHOLD 的像素数。"""
    diff = ImageChops.difference(base, cur).convert("L")
    if _np is not None:
        try:
            return int((_np.asarray(diff) > DIFF_PIXEL_THRESHOLD).sum())
        except Exception:  # noqa: BLE001
            pass
    hist = diff.histogram()
    return sum(hist[DIFF_PIXEL_THRESHOLD + 1:])


def wait_for_change(box, timeout: float = 6.0, interval: float = 0.2,
                    baseline=None, min_changed: int | None = None,
                    persistence_s: float = PERSISTENCE_DELAY_S) -> dict:
    """等待画面变化，避免把渲染滞后误判为点击失败（解决 E3）。

    变化像素须 > max(50, 0.1% 面积)，且 persistence_s 秒后的二次采样仍超阈值才算
    真变化（防单帧抖动/闪烁）。Samples every *interval* (default
    0.2 s, was 0.5 s) and returns as soon as a persistent change is
    seen; *timeout* is only a ceiling.返回 changed_pixels（最后一次采样值）。
    """
    _require_pil()
    try:
        import pyautogui
    except Exception as exc:  # noqa: BLE001
        return {"changed": False, "changed_pixels": 0,
                "error": f"pyautogui 不可用：{exc!r}"}

    box_t = parse_box(box)
    area = (box_t[2] - box_t[0]) * (box_t[3] - box_t[1])
    if min_changed is None:
        min_changed = max(WAIT_MIN_CHANGED_PIXELS, int(WAIT_CHANGED_FRACTION * area))
    base = (baseline or pyautogui.screenshot()).crop(box_t).convert("RGB")
    start = time.time()
    last_changed = 0
    while time.time() - start < timeout:
        time.sleep(interval)
        cur = pyautogui.screenshot().crop(box_t).convert("RGB")
        last_changed = _count_changed_pixels(base, cur)
        if last_changed > min_changed:
            # 持久性确认：persistence_s 后二次采样仍超阈值才算真变化。
            time.sleep(persistence_s)
            cur2 = pyautogui.screenshot().crop(box_t).convert("RGB")
            confirmed = _count_changed_pixels(base, cur2)
            if confirmed > min_changed:
                return {"changed": True, "changed_pixels": confirmed,
                        "min_changed_pixels": min_changed,
                        "waited_s": round(time.time() - start, 2)}
            last_changed = confirmed
    return {
        "changed": False,
        "changed_pixels": last_changed,
        "min_changed_pixels": min_changed,
        "waited_s": round(time.time() - start, 2),
        "warning": "超时未观察到变化：渲染可能滞后，不得判定点击失败",
    }


def atomic_flow(steps: list, step_timeout: float | None = None) -> dict:
    """在同一进程内顺序执行一组 UI 步骤（解决 E6：弹出层跨调用会失焦关闭）。

    steps: [(步骤名, 无参可调用)]，或 [(步骤名, 无参可调用, 超时秒数)]。
    每步必须返回 {"ok": bool}——返回 None、非 dict、或缺失 ok（且无 passed
    可折算）即失败；step_timeout（或每步自带超时）超时也算失败。
    任一步失败即中止并返回 {"ok": False, "failed_step": ...}。

    注意：这只是“失败即中止”，不是事务——已完成的步骤不会回滚，
    调用方须自行处理已执行步骤的副作用（如已输入未发送的文本）。
    """
    results: list[dict] = []
    for item in steps:
        if len(item) == 3:
            name, fn, timeout = item
        else:
            name, fn = item[0], item[1]
            timeout = step_timeout
        pool = ThreadPoolExecutor(max_workers=1)
        timed_out = False
        try:
            future = pool.submit(fn)
            try:
                result = future.result(timeout=timeout)
            except FutureTimeoutError:
                timed_out = True
                pool.shutdown(wait=False, cancel_futures=True)
                return {"ok": False, "failed_step": name,
                        "error": f"步骤超时（>{timeout}s）", "results": results}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "failed_step": name, "error": repr(exc),
                    "results": results}
        finally:
            if not timed_out:
                pool.shutdown(wait=True)
        results.append({"step": name, "result": result})
        if result is None:
            return {"ok": False, "failed_step": name,
                    "error": "步骤返回 None，未返回 {'ok': bool}", "results": results}
        if not isinstance(result, dict):
            return {"ok": False, "failed_step": name,
                    "error": f"步骤返回非 dict（{type(result).__name__}），未返回 {{'ok': bool}}",
                    "results": results}
        if "ok" in result:
            ok = result["ok"]
            if not isinstance(ok, bool):
                return {"ok": False, "failed_step": name,
                        "error": "步骤返回的 'ok' 不是 bool", "results": results}
        elif "passed" in result:
            # 兼容仅返回 passed 的旧式校验结果（如 verify_region）。
            ok = bool(result["passed"])
        else:
            return {"ok": False, "failed_step": name,
                    "error": "步骤未返回 {'ok': bool}", "results": results}
        if not ok:
            return {"ok": False, "failed_step": name, "results": results}
    return {"ok": True, "results": results}


def _load_image(path: str):
    _require_pil()
    return Image.open(path)


def _resolve_color(positional: str | None, flag: str | None,
                   mode_flag: str) -> tuple[dict | None, str]:
    """解析 check/grid/highlight 的颜色参数。

    位置颜色（向后兼容）与 --color 二选一；"content" 表示内容模式；
    其余为 COLORS 中的颜色名，对应 emoji/颜色模式。
    返回 (color 字典或 None, mode)。
    """
    name = flag or positional
    if name is None:
        return None, mode_flag
    if name == "content":
        return None, "content"
    if name not in COLORS:
        raise ValueError(f"未知颜色：{name}，可选 {sorted(COLORS) + ['content']}")
    return COLORS[name], "emoji"


def main() -> None:
    ensure_dpi_awareness()
    parser = argparse.ArgumentParser(description="界面状态识别（程序化，不依赖视觉估算）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_win = sub.add_parser("window", help="枚举窗口及可见性/矩形")
    p_win.add_argument("keyword", nargs="?")

    p_act = sub.add_parser("activate", help="恢复并置前目标窗口，同时校验前台归属")
    p_act.add_argument("keyword", help="目标窗口标题关键字")
    p_act.add_argument("--timeout", type=float, default=ACTIVATE_TIMEOUT_S)
    p_act.add_argument("--poll-interval", type=float,
                       default=ACTIVATE_POLL_INTERVAL_S,
                       help="seconds between foreground checks (default 0.1)")
    p_act.add_argument("--settle", type=float, default=ACTIVATE_SETTLE_S,
                       help="seconds to wait after foreground ownership holds")

    p_hl = sub.add_parser("highlight", help="检测列表高亮行")
    p_hl.add_argument("image")
    p_hl.add_argument("box")
    p_hl.add_argument("color", nargs="?", default=None, help="位置颜色（兼容旧用法）")
    p_hl.add_argument("--color", dest="color_flag", choices=list(COLORS), default=None)
    p_hl.add_argument("--threshold", type=int, default=15)

    p_grid = sub.add_parser("grid", help="检测规则网格行列中心")
    p_grid.add_argument("image")
    p_grid.add_argument("box")
    p_grid.add_argument("color", nargs="?", default=None, help="位置颜色（兼容旧用法）")
    p_grid.add_argument("--color", dest="color_flag", choices=list(COLORS), default=None)
    p_grid.add_argument("--threshold", type=int, default=15)
    p_grid.add_argument("--expected-pitch", type=float, default=None,
                        help="可选期望行列间距（px），指定时校验中位间距在其 ±25% 内")

    p_check = sub.add_parser("check", help="校验区域是否出现预期内容")
    p_check.add_argument("image")
    p_check.add_argument("box")
    p_check.add_argument("color", nargs="?", default=None, help="位置颜色（兼容旧用法）")
    p_check.add_argument("--color", dest="color_flag",
                         choices=list(COLORS) + ["content"], default=None)
    p_check.add_argument("--mode", choices=["content", "emoji"], default="content")
    p_check.add_argument("--threshold", type=float, default=None,
                         help="面积占比阈值（默认 0.005）；>=1 按旧式绝对像素数换算")

    p_wait = sub.add_parser("wait", help="等待画面变化")
    p_wait.add_argument("box")
    p_wait.add_argument("--timeout", type=float, default=6.0)
    p_wait.add_argument("--interval", type=float, default=0.2)
    p_wait.add_argument("--min-changed", type=int, default=None,
                        help="变化像素下限（默认 max(50, 0.1% 面积)）")

    args = parser.parse_args()
    if args.command == "window":
        out = windows(args.keyword)
    elif args.command == "activate":
        import keyboard_input as ki
        hwnd, err = ki.resolve_window(args.keyword)
        if err is not None or hwnd is None:
            out = {"ok": False, **(err or {"error": f"window not found: {args.keyword}"})}
        else:
            out = activate(hwnd, timeout=args.timeout,
                           settle=args.settle,
                           poll_interval=args.poll_interval)
    elif args.command == "highlight":
        color, _mode = _resolve_color(args.color, args.color_flag, "emoji")
        out = highlight_row(_load_image(args.image), args.box,
                            color or WECHAT_GREEN, args.threshold)
    elif args.command == "grid":
        color, _mode = _resolve_color(args.color, args.color_flag, "emoji")
        out = grid_centers(_load_image(args.image), args.box,
                           color or EMOJI_YELLOW, args.threshold,
                           expected_pitch=args.expected_pitch)
    elif args.command == "check":
        color, mode = _resolve_color(args.color, args.color_flag, args.mode)
        out = verify_region(_load_image(args.image), args.box, color,
                            args.threshold, mode)
    else:
        out = wait_for_change(args.box, args.timeout, args.interval,
                              min_changed=args.min_changed)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
