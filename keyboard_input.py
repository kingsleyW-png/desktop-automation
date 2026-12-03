"""键盘文字输入模块 —— 提供三种打字方式，按可靠性排序。

实测结论（2026-12-03，Windows 桌面环境）：
1. 模拟按键（pyautogui.write）：当前环境焦点竞争激烈，键盘事件可能发给错误窗口，
   实测写入目标记事本失败（文本为空）。仅在确认目标窗口持有焦点时可用。
2. 剪贴板粘贴（clipboard）：成功，支持中文，依赖目标窗口焦点。
3. API 直接写入（SendMessage WM_SETTEXT）：成功，支持中文，不依赖焦点，最可靠。
   注意：WM_SETTEXT 会整体替换控件文本，而非追加（追加请用 api-append / --append）。

2026-12-03 补充（E1 控件识别）：
- Qt / Chromium 等自绘窗口没有标准 Win32 Edit 子控件，api_write 会返回
  「未找到 Edit 控件」。此后不应由人工猜测，改用 write_text() 自动降级，
  或按返回值中的 fallback 字段走剪贴板流程。

2026-12-03 补丁说明：
- DPI：优先导入 dpi_utils.ensure_dpi_awareness，不存在时用本文件内置的
  Windows 后备实现（SetProcessDpiAwareness / SetProcessDPIAware），非 Windows
  平台直接返回 False，绝不崩溃；模块加载与 main() 入口都会调用一次。
- api_write 改用 SendMessageTimeoutW（2s 超时），检查返回值，写后重读并逐字
  比对，返回 {"ok": bool, ...}；新增追加模式（EM_SETSEL(-1,-1) +
  EM_REPLACESEL），见 api-append 子命令 / --append。
- read_text 先用 WM_GETTEXTLENGTH 取长度再分配 length+1 的缓冲区，返回
  {"text", "length", "reported_length", "truncated"}，可发现截断。
  注意：返回值由原来的 str 改为 dict，旧调用方请改用 read_text_value()。
- 窗口/控件句柄只解析一次：api_write 解析 (parent_hwnd, edit_hwnd) 后
  传给 read_text，read_text 收到句柄时不再重新搜索。
- find_window 不再静默取第一个匹配：list_window_candidates() 返回全部候选
  （精确标题 > 可见 > 前台 > 最近），多义且无精确匹配时返回错误/候选列表；
  find_window() 保留作兼容包装，多义时返回 None。
- find_edit 递归枚举子控件的子控件，只保留可见+可用项，按“获得焦点 >
  面积最大”排序；find_edit_candidates() 返回候选列表，find_edit() 保留包装。
- paste_text 先保存用户剪贴板，写入后轮询校验（~2s），Ctrl+V 后在 finally
  中恢复原剪贴板，绝不静默丢失用户剪贴板内容。
- write_text 只有在窗口存在且 fallback=="clipboard" 时才降级剪贴板，否则
  返回 {"ok": False, "error": ...}；粘贴前必须激活并校验前台窗口是目标，
  focus_point 点击只在激活成功后执行。
- keys_text：非 ASCII 字符改用 SendInput KEYEVENTF_UNICODE 逐字发送
  （仅 Windows，失败时走剪贴板并明确注明）；任何输入前都先校验焦点，
  指定目标时前台不是目标窗口则拒绝输入，绝不发给错误窗口。

用法：
    python keyboard_input.py list                          # 列出窗口标题
    python keyboard_input.py window <关键字>                # 窗口可见性与矩形
    python keyboard_input.py api <窗口关键字> <文本>          # API 直接写入（推荐）
    python keyboard_input.py api-append <窗口关键字> <文本>   # API 追加写入
    python keyboard_input.py api <窗口关键字> <文本> --append # 同上
    python keyboard_input.py write <窗口关键字> <文本> [--focus X Y]  # 自动降级
    python keyboard_input.py read <窗口关键字>              # 读取控件文本（只读验证）
    python keyboard_input.py paste <文本>                  # 剪贴板粘贴
    python keyboard_input.py keys <文本> [--window <关键字>] # 模拟按键
"""

from __future__ import annotations

import argparse
import ctypes
import sys
import time
from ctypes import wintypes

# ---------------------------------------------------------------------------
# 可选依赖：pyautogui / pyperclip 缺失时模块仍可导入，使用时再报明确错误。
# ---------------------------------------------------------------------------
try:
    import pyautogui
except Exception:  # noqa: BLE001 - 无显示器/未安装时都允许导入
    pyautogui = None  # type: ignore[assignment]

try:
    import pyperclip
except Exception:  # noqa: BLE001
    pyperclip = None  # type: ignore[assignment]

try:
    from config import check_allowed_app as _check_allowed_app
except ImportError:
    def _check_allowed_app(title: str | None) -> tuple[bool, str | None]:
        return True, None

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
# Win32 常量与句柄（非 Windows 平台 user32 为 None，相关函数返回明确错误）。
# ---------------------------------------------------------------------------
try:
    u = ctypes.windll.user32  # type: ignore[attr-defined]
except AttributeError:
    u = None  # type: ignore[assignment]

WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
EM_SETSEL = 0x00B1
EM_REPLACESEL = 0x00C2

# SendMessageTimeoutW 超时（毫秒）与标志：挂起的窗口 2s 后放弃，避免无限卡死。
SEND_MESSAGE_TIMEOUT_MS = 2000
SMTO_ABORTIFHUNG = 0x0002

# 剪贴板：写入后轮询校验的超时与间隔。
CLIPBOARD_POLL_TIMEOUT_S = 2.0
CLIPBOARD_POLL_INTERVAL_S = 0.05
# 粘贴 / 点击后的等待时间（秒）。
PASTE_SETTLE_S = 0.3
FOCUS_SETTLE_S = 0.3
# 激活窗口：轮询前台归属的超时与间隔。
ACTIVATE_TIMEOUT_S = 2.0
ACTIVATE_POLL_INTERVAL_S = 0.1

SW_RESTORE = 9

# SendInput（Unicode 逐字输入）相关常量。
INPUT_KEYBOARD = 1
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002
CF_UNICODETEXT = 13

if u is not None:
    u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowTextW.restype = ctypes.c_int
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.GetWindowRect.restype = wintypes.BOOL
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.IsWindowVisible.restype = wintypes.BOOL
    u.IsWindowEnabled.argtypes = [wintypes.HWND]
    u.IsWindowEnabled.restype = wintypes.BOOL
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetFocus.restype = wintypes.HWND
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.SetForegroundWindow.restype = wintypes.BOOL
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.BringWindowToTop.argtypes = [wintypes.HWND]
    u.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(wintypes.LPARAM),
    ]
    u.SendMessageTimeoutW.restype = wintypes.LPARAM


def _require_user32():
    """取 user32 句柄；非 Windows 平台抛错，由调用方转为错误 dict。"""
    if u is None:
        raise RuntimeError("仅支持 Windows：当前平台无 user32")
    return u


def _send_message_timeout(hwnd: int, msg: int, wparam: int, lparam: int) -> tuple[int, int]:
    """SendMessageTimeoutW 包装，返回 (调用返回值, 消息结果值)。

    调用返回 0 表示超时/失败（此时结果值不可信）。
    """
    user32 = _require_user32()
    result = wintypes.LPARAM(0)
    ret = user32.SendMessageTimeoutW(
        hwnd, msg, wparam, lparam, SMTO_ABORTIFHUNG,
        SEND_MESSAGE_TIMEOUT_MS, ctypes.byref(result),
    )
    return int(ret), int(result.value)


# _text_lparam 必须让宽字符缓冲区在 SendMessageTimeoutW 调用期间保持存活。
# 旧实现返回 ctypes.c_wchar_p(text) 的地址，但该临时对象在函数返回时即被
# 释放，指针随即悬空（Windows 上多数时候“碰巧能用”，因为内存尚未被复用，
# 一旦复用就会写错文本甚至崩溃）。这里用 create_unicode_buffer 分配并放进
# 有界保留队列，调用方拿到地址后缓冲区至少在最近 32 次调用内不会被回收。
from collections import deque as _deque

_TEXT_BUFFERS: "_deque[ctypes.Array]" = _deque(maxlen=32)


def _text_lparam(text: str) -> int:
    """把 Python 字符串转为可作为 LPARAM 传递的宽字符指针地址。

    缓冲区由 _TEXT_BUFFERS 持有，SendMessageTimeoutW 同步调用完成前不会释放。
    """
    buf = ctypes.create_unicode_buffer(text)
    _TEXT_BUFFERS.append(buf)
    return ctypes.cast(buf, ctypes.c_void_p).value  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# SendInput Unicode 输入所需的结构体（仅 Windows 下实际调用）。
# ---------------------------------------------------------------------------
class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),  # ULONG_PTR（32/64 位自适应）
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


if u is not None:
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO)]
    u.GetGUIThreadInfo.restype = wintypes.BOOL


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


def _send_unicode_text(text: str) -> bool:
    """用 SendInput + KEYEVENTF_UNICODE 逐码元发送（支持中文与 Emoji）。

    先编码为 UTF-16LE，对每个 16 位码元（含补充平面 Emoji 的代理对）
    发送按下/抬起两个 INPUT；返回 True 当且仅当全部事件都被接受。
    非 Windows 或调用失败返回 False，由调用方决定是否走剪贴板后备。
    """
    if u is None or not text:
        return False
    try:
        utf16 = text.encode("utf-16-le")
        code_units = [
            int.from_bytes(utf16[i:i + 2], "little")
            for i in range(0, len(utf16), 2)
        ]
        inputs = []
        for unit in code_units:
            for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
                ki = _KEYBDINPUT(wVk=0, wScan=unit, dwFlags=flags, time=0, dwExtraInfo=0)
                inputs.append(_INPUT(type=INPUT_KEYBOARD, u=_INPUT_UNION(ki=ki)))
        arr = (_INPUT * len(inputs))(*inputs)
        u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
        u.SendInput.restype = wintypes.UINT
        sent = u.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))
        return int(sent) == len(inputs)
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# 窗口枚举与解析
# ---------------------------------------------------------------------------
def _windows() -> list[tuple[int, str]]:
    try:
        user32 = _require_user32()
    except RuntimeError:
        return []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found = []

    def cb(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            found.append((hwnd, buf.value))
        return True

    user32.EnumWindows(proc(cb), 0)
    return found


def list_window_candidates(keyword: str) -> list[dict]:
    """返回全部标题包含 keyword 的顶层窗口候选，按以下优先级排序：

    精确标题 > 可见 > 当前前台 > 枚举顺序（EnumWindows 顺序约等于 Z 序，
    即最近使用的窗口在前）。调用方不得静默取第一个，须处理多义。
    """
    try:
        user32 = _require_user32()
        fg = int(user32.GetForegroundWindow() or 0)
    except RuntimeError:
        return []
    cands: list[dict] = []
    for hwnd, title in _windows():
        if keyword.lower() not in title.lower():
            continue
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        cands.append({
            "hwnd": int(hwnd),
            "title": title,
            "class": cls.value,
            "visible": bool(user32.IsWindowVisible(hwnd)),
            "foreground": int(hwnd) == int(fg),
            "rect": [r.left, r.top, r.right, r.bottom],
        })
    cands.sort(key=lambda c: (
        0 if c["title"] == keyword else 1,
        0 if c["visible"] else 1,
        0 if c["foreground"] else 1,
    ))
    return cands


def resolve_window(keyword: str) -> tuple[int | None, dict | None]:
    """解析窗口关键字，返回 (hwnd, error)。

    精确标题优先；无精确匹配且候选多于一个时返回 error（含 candidates 列表），
    拒绝静默挑第一个；无候选时返回「未找到窗口」错误。
    """
    cands = list_window_candidates(keyword)
    if not cands:
        return None, {"error": f"未找到窗口：{keyword}"}
    exact = [c for c in cands if c["title"] == keyword]
    if exact:
        return exact[0]["hwnd"], None
    if len(cands) == 1:
        return cands[0]["hwnd"], None
    return None, {
        "error": "多个窗口匹配，需指定更精确的标题",
        "candidates": [
            {"hwnd": c["hwnd"], "title": c["title"], "visible": c["visible"]}
            for c in cands
        ],
    }


def find_window(keyword: str) -> int | None:
    """兼容包装：返回最佳匹配窗口句柄，未找到或多义时返回 None。

    多义时请改用 list_window_candidates() / resolve_window() 取得候选列表，
    不要依赖本函数静默挑一个。
    """
    hwnd, _err = resolve_window(keyword)
    return hwnd


def _get_window_focus_hwnd(hwnd: int) -> int:
    """查询目标窗口所属 GUI 线程的焦点控件句柄（支持跨进程）。

    Win32 GetFocus() 仅返回当前调用线程的焦点，对外部应用恒为 0；
    这里改用 GetWindowThreadProcessId + GetGUIThreadInfo 跨进程获取。
    """
    if u is None:
        return 0
    try:
        tid = u.GetWindowThreadProcessId(hwnd, None)
        if not tid:
            return 0
        info = _GUITHREADINFO()
        info.cbSize = ctypes.sizeof(_GUITHREADINFO)
        if u.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return int(info.hwndFocus or 0)
    except Exception:  # noqa: BLE001
        pass
    return 0


def find_edit_candidates(hwnd: int) -> list[dict]:
    """枚举 hwnd 的全部后代子控件，返回可见+可用的 Edit 类控件候选。

    Win32 EnumChildWindows 本身即递归枚举全部后代子控件，无需再手动递归，
    同时按 hwnd 去重；排序：目标线程内获得焦点的优先，其次按面积从大到小。
    """
    try:
        user32 = _require_user32()
    except RuntimeError:
        return []
    focus_hwnd = _get_window_focus_hwnd(hwnd)
    found: list[dict] = []
    seen: set[int] = set()
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        ih = int(h)
        if ih in seen:
            return True
        seen.add(ih)
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(h, buf, 256)
        if "Edit" in buf.value:
            if bool(user32.IsWindowVisible(h)) and bool(user32.IsWindowEnabled(h)):
                r = wintypes.RECT()
                user32.GetWindowRect(h, ctypes.byref(r))
                area = max(0, r.right - r.left) * max(0, r.bottom - r.top)
                found.append({
                    "hwnd": ih,
                    "class": buf.value,
                    "visible": True,
                    "enabled": True,
                    "focused": focus_hwnd != 0 and focus_hwnd == ih,
                    "rect": [r.left, r.top, r.right, r.bottom],
                    "area": area,
                })
        return True

    user32.EnumChildWindows(hwnd, proc(cb), 0)
    found.sort(key=lambda d: (not d["focused"], -d["area"]))
    return found


def find_edit(hwnd: int) -> int | None:
    """兼容包装：返回最佳 Edit 控件句柄，无候选时返回 None。"""
    cands = find_edit_candidates(hwnd)
    return cands[0]["hwnd"] if cands else None


def probe_window(keyword: str) -> list[dict]:
    """返回匹配窗口的可见性与矩形（E2：标题存在不代表窗口可见）。"""
    return list_window_candidates(keyword)


def _activate_window(hwnd: int, timeout: float = ACTIVATE_TIMEOUT_S,
                     poll_interval: float = ACTIVATE_POLL_INTERVAL_S,
                     settle: float = FOCUS_SETTLE_S) -> dict:
    """恢复窗口并置前，轮询校验前台归属，超时未成功返回 ok=False。

    若被 Windows 前台锁拦截，自动重试 AttachThreadInput 与 Alt 解锁。
    Polls the foreground every *poll_interval* (default 0.1 s; the
    composite send uses 0.02 s) and returns as soon as ownership
    holds — *timeout* is a ceiling, not a fixed wait. Only the short
    *settle* pause after success is unconditional.
    """
    try:
        user32 = _require_user32()
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        from ui_detect import _force_foreground_attempt as _ud_force
    except Exception:  # noqa: BLE001
        _ud_force = None

    target = int(hwnd)
    deadline = time.time() + max(0.0, float(timeout))
    poll = max(0.005, float(poll_interval))
    set_ok = False
    fg = int(user32.GetForegroundWindow() or 0)
    if fg == target:
        set_ok = True
    attempt = 0
    while fg != target:
        if _ud_force is not None:
            if _ud_force(user32, target, attempt):
                set_ok = True
        else:
            user32.ShowWindow(target, SW_RESTORE)
            user32.BringWindowToTop(target)
            if user32.SetForegroundWindow(target):
                set_ok = True
        attempt += 1
        step_deadline = min(deadline, time.time() + 0.2)
        while True:
            fg = int(user32.GetForegroundWindow() or 0)
            if fg == target:
                break
            now = time.time()
            if now >= step_deadline:
                break
            time.sleep(min(poll, max(0.0, step_deadline - now)))
        if fg == target or time.time() >= deadline:
            break
    if fg == target:
        if settle > 0:
            time.sleep(settle)
        return {
            "ok": True, "hwnd": target, "foreground": fg,
            "active": True, "set_foreground_returned": set_ok,
        }
    return {
        "ok": False, "hwnd": target, "foreground": fg, "active": False,
        "set_foreground_returned": set_ok,
        "error": "激活超时：前台窗口不是目标窗口",
    }


def _resolve_edit(keyword: str | None, parent_hwnd: int | None,
                  edit_hwnd: int | None) -> tuple[int | None, int | None, dict | None]:
    """解析一次 (parent_hwnd, edit_hwnd)，返回 (parent, edit, error)。

    调用方传入句柄时不再重新搜索；只给 keyword 时才枚举窗口。
    """
    if edit_hwnd is not None:
        return parent_hwnd, edit_hwnd, None
    if parent_hwnd is None:
        if not keyword:
            return None, None, {"error": "未指定窗口关键字或句柄"}
        parent_hwnd, err = resolve_window(keyword)
        if err is not None:
            return None, None, err
    edit = find_edit(parent_hwnd)
    if not edit:
        return parent_hwnd, None, {
            "error": "未找到 Edit 控件",
            "fallback": "clipboard",
            "hint": "自绘控件（Qt / Chromium / 微信）不支持 WM_SETTEXT；"
                    "先点击输入框取得焦点，再用 paste 或 write 命令",
        }
    return parent_hwnd, edit, None


# ---------------------------------------------------------------------------
# 读写
# ---------------------------------------------------------------------------
def api_write(keyword: str | None = None, text: str = "", append: bool = False,
              parent_hwnd: int | None = None, edit_hwnd: int | None = None) -> dict:
    """通过 WM_SETTEXT 直接写入，不依赖焦点；append=True 时追加而非替换。

    用 SendMessageTimeoutW（2s 超时）代替 SendMessageW，检查返回值，写后
    重读并逐字比对，返回 {"ok", "method", "result", "expected"}。
    找不到 Edit 控件时返回明确的 fallback，供 write_text() 或调用方自动降级。
    """
    if u is None:
        return {"ok": False, "method": "api", "error": "仅支持 Windows：当前平台无 user32"}
    _parent, edit, err = _resolve_edit(keyword, parent_hwnd, edit_hwnd)
    if _parent is not None or keyword:
        title_check = _window_title(_parent) if _parent is not None else (keyword or "")
        allowed, reason = _check_allowed_app(title_check or keyword)
        if not allowed:
            return {"ok": False, "method": "api", "error": reason}
    if err is not None:
        return {"ok": False, "method": "api", **err}

    expected = text
    if append:
        before = read_text(edit_hwnd=edit)
        base = before.get("text") if isinstance(before, dict) else None
        expected = (base or "") + text
        ret, _ = _send_message_timeout(edit, EM_SETSEL, -1, -1)
        if ret == 0:
            return {"ok": False, "method": "api", "append": True,
                    "error": "EM_SETSEL 超时/失败（目标窗口无响应）"}
        ret, _ = _send_message_timeout(edit, EM_REPLACESEL, 1, _text_lparam(text))
        if ret == 0:
            return {"ok": False, "method": "api", "append": True,
                    "error": "EM_REPLACESEL 超时/失败（目标窗口无响应）"}
    else:
        ret, _ = _send_message_timeout(edit, WM_SETTEXT, 0, _text_lparam(text))
        if ret == 0:
            return {"ok": False, "method": "api", "append": False,
                    "error": "WM_SETTEXT 超时/失败（目标窗口无响应）"}

    result = read_text(edit_hwnd=edit)
    actual = result.get("text") if isinstance(result, dict) else None
    ok = actual == expected
    return {
        "ok": ok,
        "method": "api",
        "append": append,
        "window": keyword,
        "expected": expected,
        "result": result,
        "error": None if ok else "写后重读不一致：控件文本与期望不符",
    }


def read_text(keyword: str | None = None, edit_hwnd: int | None = None,
              parent_hwnd: int | None = None) -> dict | None:
    """通过 WM_GETTEXT 读取控件文本，只读且不受截图焦点干扰。

    先用 WM_GETTEXTLENGTH 取长度，再分配 length+1 的缓冲区；返回
    {"text", "length", "reported_length", "truncated"}，truncated=True
    表示实际读到的比控件报告的短（疑似截断）。传入 edit_hwnd 时直接用
    该句柄，不再重新搜索窗口/控件。找不到窗口或控件时返回 None。
    """
    if u is None:
        return None
    if edit_hwnd is None:
        _parent, edit, err = _resolve_edit(keyword, parent_hwnd, None)
        if err is not None or edit is None:
            return None
        edit_hwnd = edit
    ret, reported = _send_message_timeout(edit_hwnd, WM_GETTEXTLENGTH, 0, 0)
    if ret == 0:
        return {"text": None, "length": None, "reported_length": None,
                "truncated": True, "error": "WM_GETTEXTLENGTH 超时/失败"}
    buf = ctypes.create_unicode_buffer(reported + 1)
    ret, _ = _send_message_timeout(edit_hwnd, WM_GETTEXT, reported + 1,
                                   ctypes.addressof(buf))
    if ret == 0:
        return {"text": None, "length": None, "reported_length": reported,
                "truncated": True, "error": "WM_GETTEXT 超时/失败"}
    text = buf.value
    return {
        "text": text,
        "length": len(text),
        "reported_length": reported,
        "truncated": len(text) < reported,
    }


def read_text_value(keyword: str | None = None, edit_hwnd: int | None = None,
                    parent_hwnd: int | None = None) -> str | None:
    """兼容旧版 read_text 的纯文本返回值：只返回文本，找不到时返回 None。"""
    result = read_text(keyword, edit_hwnd=edit_hwnd, parent_hwnd=parent_hwnd)
    return result.get("text") if isinstance(result, dict) else None


# ---------------------------------------------------------------------------
# 剪贴板
# ---------------------------------------------------------------------------
def _save_clipboard() -> dict:
    """保存当前剪贴板文本：优先 pyperclip，失败时尝试 OpenClipboard 直读。"""
    if pyperclip is not None:
        try:
            text = pyperclip.paste()
            if isinstance(text, str) and text != "":
                return {"text": text, "had_text": True}
        except Exception:  # noqa: BLE001
            pass
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            if user32.OpenClipboard(None):
                try:
                    if user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                        handle = user32.GetClipboardData(CF_UNICODETEXT)
                        if handle:
                            ptr = kernel32.GlobalLock(handle)
                            if ptr:
                                try:
                                    return {"text": ctypes.wstring_at(ptr), "had_text": True}
                                finally:
                                    kernel32.GlobalUnlock(handle)
                finally:
                    user32.CloseClipboard()
        except Exception:  # noqa: BLE001
            pass
    return {"text": None, "had_text": False}


def _restore_clipboard(saved: dict) -> tuple[bool, str | None]:
    """恢复 _save_clipboard() 保存的内容；返回 (是否成功, 错误信息)。

    原剪贴板没有文本（如原本是图片或文件）时，不再用空字符串覆盖，
    避免意外清空用户的非文本剪贴板。
    """
    if not saved.get("had_text"):
        return False, "原剪贴板无文本内容（可能为图片/文件或为空），未覆盖"
    if pyperclip is None:
        return False, "pyperclip 不可用，无法恢复剪贴板"
    try:
        pyperclip.copy(saved.get("text") or "")
        return True, None
    except Exception as exc:  # noqa: BLE001
        return False, repr(exc)


def paste_text(text: str, restore: bool = True,
               timeout: float = CLIPBOARD_POLL_TIMEOUT_S,
               poll_interval: float = CLIPBOARD_POLL_INTERVAL_S) -> dict:
    """写入剪贴板并 Ctrl+V 粘贴，支持中文，依赖目标窗口焦点。

    先保存用户剪贴板，写入后轮询校验剪贴板 == 目标文本（~2s），
    Ctrl+V 后在 finally 中恢复原剪贴板——即使中途失败也不静默丢失
    用户原剪贴板内容。校验失败时不发送 Ctrl+V。The clipboard check
    polls every *poll_interval* (default 0.05 s) and returns as soon
    as the clipboard holds the text; *timeout* is only a ceiling.
    """
    if pyperclip is None or pyautogui is None:
        return {"ok": False, "method": "clipboard", "chars": len(text),
                "error": "pyperclip/pyautogui 不可用，无法粘贴"}
    saved = _save_clipboard()
    result: dict = {"ok": False, "method": "clipboard", "chars": len(text),
                    "clipboard_verified": False}
    try:
        pyperclip.copy(text)
        deadline = time.time() + timeout
        verified = False
        while time.time() < deadline:
            try:
                if pyperclip.paste() == text:
                    verified = True
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(poll_interval)
        result["clipboard_verified"] = verified
        if not verified:
            result["error"] = (
                "剪贴板写入后校验失败（"
                f"{timeout:g}s 内未读到目标文本），未发送 Ctrl+V"
            )
            return result
        pyautogui.hotkey("ctrl", "v")
        time.sleep(PASTE_SETTLE_S)
        result["ok"] = True
        return result
    except Exception as exc:  # noqa: BLE001
        result["error"] = repr(exc)
        return result
    finally:
        if restore:
            restored, restore_error = _restore_clipboard(saved)
            result["restored"] = restored
            if restore_error:
                result["restore_error"] = restore_error


def write_text(keyword: str, text: str, focus_point: tuple[int, int] | None = None,
               append: bool = False,
               activate_timeout: float | None = None,
               poll_interval: float | None = None,
               clipboard_timeout: float | None = None) -> dict:
    """优先 API 直写；自绘控件无 Edit 时自动降级为剪贴板粘贴（解决 E1）。

    降级条件严格：只有窗口存在且 api_write 明确返回 fallback=="clipboard"
    时才走剪贴板，否则返回 {"ok": False, "error": ...}。粘贴前先激活目标
    窗口并校验前台归属，focus_point 点击只在激活成功后执行。
    发送前请用 ui_detect.verify_region 校验输入框内容，避免误发。
    The optional timeouts let the composite send run the fast profile:
    *activate_timeout* / *poll_interval* go to the activation poll and
    *clipboard_timeout* to the paste verification poll.
    """
    attempt = api_write(keyword, text, append=append)
    if attempt.get("ok"):
        return {"ok": True, "method": "api", "detail": attempt}
    if attempt.get("fallback") != "clipboard":
        return {"ok": False, "method": "api", "error": attempt.get("error"),
                "detail": attempt}
    hwnd, err = resolve_window(keyword)
    if err is not None or hwnd is None:
        return {"ok": False, "method": "clipboard",
                "error": (err or {}).get("error", "未找到窗口"),
                "candidates": (err or {}).get("candidates"),
                "detail": attempt}
    act_kwargs: dict = {}
    if activate_timeout is not None:
        act_kwargs["timeout"] = float(activate_timeout)
    if poll_interval is not None:
        act_kwargs["poll_interval"] = float(poll_interval)
    activated = _activate_window(hwnd, **act_kwargs)
    if not activated.get("ok"):
        return {"ok": False, "method": "clipboard",
                "error": "无法激活目标窗口，未粘贴", "activate": activated,
                "detail": attempt}
    if focus_point:
        if pyautogui is None:
            return {"ok": False, "method": "clipboard",
                    "error": "pyautogui 不可用，无法点击 focus_point"}
        pyautogui.click(focus_point[0], focus_point[1])
        time.sleep(FOCUS_SETTLE_S)
        try:
            fg = int(_require_user32().GetForegroundWindow() or 0)
        except RuntimeError:
            fg = 0
        if fg != int(hwnd):
            return {"ok": False, "method": "clipboard",
                    "error": "点击 focus_point 后前台窗口已变化，未粘贴",
                    "foreground": fg, "detail": attempt}
    paste_kwargs: dict = {}
    if clipboard_timeout is not None:
        paste_kwargs["timeout"] = float(clipboard_timeout)
    if poll_interval is not None:
        paste_kwargs["poll_interval"] = float(poll_interval)
    pasted = paste_text(text, **paste_kwargs)
    return {
        "ok": bool(pasted.get("ok")),
        "method": "clipboard",
        "fallback_reason": attempt,
        "detail": pasted,
        "hint": "剪贴板路径依赖控件焦点；发送前须校验输入框内容",
    }


def keys_text(text: str, keyword: str | None = None, hwnd: int | None = None) -> dict:
    """模拟键盘逐键输入。输入前必先校验焦点，绝不发给错误窗口。

    指定 keyword/hw​nd 时：前台不是目标窗口则拒绝输入（ok=False）。
    未指定目标时：仅确认存在前台窗口并记录其句柄/标题，调用方须自行
    确认焦点正确。非 ASCII 字符用 SendInput KEYEVENTF_UNICODE 逐字发送
    （仅 Windows）；SendInput 不可用时改走剪贴板粘贴并明确注明。
    """
    target = hwnd
    if keyword and target is None:
        target, err = resolve_window(keyword)
        if err is not None or target is None:
            return {"ok": False, "method": "keys",
                    "error": (err or {}).get("error", "未找到窗口"),
                    "candidates": (err or {}).get("candidates")}
    if u is not None:
        fg = int(u.GetForegroundWindow() or 0)
        if target is not None:
            if fg != int(target):
                activated = _activate_window(target)
                if not activated.get("ok"):
                    return {"ok": False, "method": "keys",
                            "error": "目标窗口未取得前台焦点，拒绝输入",
                            "foreground": fg, "activate": activated}
                fg = int(target)
        elif not fg:
            return {"ok": False, "method": "keys", "error": "无前台窗口，拒绝输入"}
    else:
        fg = 0
    info: dict = {"ok": True, "method": "keys", "chars": len(text), "foreground": fg}
    if keyword is None and hwnd is None:
        info["warning"] = "未指定目标窗口，已确认存在前台窗口；调用方须自行确认焦点正确"
    if any(ord(ch) > 127 for ch in text):
        if _send_unicode_text(text):
            info["unicode"] = True
            return info
        pasted = paste_text(text)
        return {"ok": bool(pasted.get("ok")), "method": "keys",
                "fallback": "clipboard",
                "note": "SendInput KEYEVENTF_UNICODE 不可用，已改走剪贴板粘贴",
                "detail": pasted, "foreground": fg}
    if pyautogui is None:
        return {"ok": False, "method": "keys", "error": "pyautogui 不可用"}
    pyautogui.write(text, interval=0.01)
    info["warning"] = "依赖目标窗口焦点，实测可能失败"
    return info


_BLOCKED_HOTKEYS = frozenset({
    frozenset({"ctrl", "alt", "delete"}),
    frozenset({"ctrl", "alt", "del"}),
    frozenset({"win", "l"}),
    frozenset({"winleft", "l"}),
    frozenset({"winright", "l"}),
})


def _window_title(hwnd: int) -> str:
    if u is None or not hwnd:
        return ""
    try:
        n = u.GetWindowTextLengthW(hwnd)
        if not n:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value
    except Exception:  # noqa: BLE001
        return ""


def hotkey(
    keys: list[str] | tuple[str, ...],
    keyword: str | None = None,
    hwnd: int | None = None,
    dry_run: bool = False,
) -> dict:
    """Send a keyboard shortcut or special key (e.g. ['ctrl', 'l'] or ['enter']).

    - Rejects empty key lists and blocked OS-level combos (Ctrl+Alt+Del, Win+L).
    - Enforces configured ``allowed_apps`` when a target or foreground window
      is resolved.
    - When *keyword* or *hwnd* is given, activates and verifies foreground
      ownership before pressing keys (unless dry_run=True).
    """
    if not isinstance(keys, (list, tuple)) or not keys:
        return {"ok": False, "method": "hotkey", "error": "keys must be a non-empty list of key names"}
    norm = [str(k).strip().lower() for k in keys if str(k).strip()]
    if not norm:
        return {"ok": False, "method": "hotkey", "error": "keys must contain at least one non-empty key"}
    if frozenset(norm) in _BLOCKED_HOTKEYS:
        return {
            "ok": False,
            "method": "hotkey",
            "keys": norm,
            "error": f"blocked dangerous OS hotkey: {'+'.join(norm)}",
        }

    target = hwnd
    target_title = keyword or ""
    if keyword and target is None:
        target, err = resolve_window(keyword)
        if err is not None or target is None:
            return {
                "ok": False,
                "method": "hotkey",
                "keys": norm,
                "error": (err or {}).get("error", "未找到窗口"),
                "candidates": (err or {}).get("candidates"),
            }
        target_title = _window_title(target) or keyword
    elif target is not None:
        target_title = _window_title(target) or target_title
    elif u is not None:
        fg_now = int(u.GetForegroundWindow() or 0)
        target_title = _window_title(fg_now)

    allowed, reason = _check_allowed_app(target_title)
    if not allowed:
        return {"ok": False, "method": "hotkey", "keys": norm, "error": reason}

    if dry_run:
        return {
            "ok": True,
            "method": "hotkey",
            "keys": norm,
            "window": target_title or None,
            "dry_run": True,
        }

    fg = 0
    if u is not None:
        fg = int(u.GetForegroundWindow() or 0)
        if target is not None:
            if fg != int(target):
                activated = _activate_window(target)
                if not activated.get("ok"):
                    return {
                        "ok": False,
                        "method": "hotkey",
                        "keys": norm,
                        "error": "目标窗口未取得前台焦点，拒绝发送快捷键",
                        "foreground": fg,
                        "activate": activated,
                    }
                fg = int(target)
        elif not fg:
            return {"ok": False, "method": "hotkey", "keys": norm, "error": "无前台窗口，拒绝发送快捷键"}

    if pyautogui is None:
        return {"ok": False, "method": "hotkey", "keys": norm, "error": "pyautogui 不可用"}

    try:
        if len(norm) == 1:
            pyautogui.press(norm[0])
        else:
            pyautogui.hotkey(*norm)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "method": "hotkey", "keys": norm, "error": repr(exc)}

    return {
        "ok": True,
        "method": "hotkey",
        "keys": norm,
        "foreground": fg,
        "window": target_title or None,
        "dry_run": False,
    }


def main() -> None:
    import json

    ensure_dpi_awareness()
    parser = argparse.ArgumentParser(description="键盘文字输入模块")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="列出所有窗口标题")

    p_window = sub.add_parser("window", help="窗口可见性与矩形")
    p_window.add_argument("keyword", nargs="?")

    p_api = sub.add_parser("api", help="API 直接写入（推荐，不依赖焦点）")
    p_api.add_argument("keyword")
    p_api.add_argument("text")
    p_api.add_argument("--append", action="store_true", help="追加而非替换原有文本")

    p_api_append = sub.add_parser("api-append", help="API 追加写入（不替换原有文本）")
    p_api_append.add_argument("keyword")
    p_api_append.add_argument("text")

    p_write = sub.add_parser("write", help="自动降级写入（API 失败转剪贴板）")
    p_write.add_argument("keyword")
    p_write.add_argument("text")
    p_write.add_argument("--focus", nargs=2, type=int, metavar=("X", "Y"))
    p_write.add_argument("--append", action="store_true", help="追加而非替换原有文本")

    p_read = sub.add_parser("read", help="读取控件文本（只读）")
    p_read.add_argument("keyword")

    p_paste = sub.add_parser("paste", help="剪贴板粘贴")
    p_paste.add_argument("text")

    p_keys = sub.add_parser("keys", help="模拟按键")
    p_keys.add_argument("text")
    p_keys.add_argument("--window", dest="window", default=None,
                        help="目标窗口关键字；指定后先校验前台归属再输入")

    p_hotkey = sub.add_parser("hotkey", help="发送快捷键或功能键（如 ctrl l 或 enter）")
    p_hotkey.add_argument("keys", nargs="+", help="按键序列（如 ctrl l、enter、esc）")
    p_hotkey.add_argument("--window", dest="window", default=None,
                          help="目标窗口关键字；指定后先激活并校验前台归属")
    p_hotkey.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()
    if args.command == "list":
        print(json.dumps([t for _, t in _windows()], ensure_ascii=False, indent=2))
    elif args.command == "window":
        print(json.dumps(probe_window(args.keyword or ""), ensure_ascii=False, indent=2))
    elif args.command == "api":
        print(json.dumps(api_write(args.keyword, args.text, append=args.append),
                         ensure_ascii=False))
    elif args.command == "api-append":
        print(json.dumps(api_write(args.keyword, args.text, append=True),
                         ensure_ascii=False))
    elif args.command == "write":
        print(json.dumps(write_text(args.keyword, args.text,
                                    tuple(args.focus) if args.focus else None,
                                    append=args.append), ensure_ascii=False))
    elif args.command == "read":
        print(json.dumps(read_text(args.keyword), ensure_ascii=False))
    elif args.command == "paste":
        print(json.dumps(paste_text(args.text), ensure_ascii=False))
    elif args.command == "keys":
        print(json.dumps(keys_text(args.text, keyword=args.window), ensure_ascii=False))
    elif args.command == "hotkey":
        print(json.dumps(hotkey(args.keys, keyword=args.window, dry_run=args.dry_run),
                         ensure_ascii=False))


if __name__ == "__main__":
    main()
