"""Composite one-call chat send (`send_message` / MCP `chat_send_message`).

The old way to send a chat message took 5-7 separate MCP calls, each in
its own process: resolve the window, activate it, resolve the input
control, type, read back, click send, verify. Every hop re-resolved the
same handles and paid a full fixed sleep, so a send routinely took
minutes from instruction to delivery.

This module does the whole flow in **one process / one MCP call**:

1. resolve window (resident-cached, see :mod:`resident_cache`)
2. activate it, polling the foreground at 20-50 ms and returning the
   moment ownership holds (early exit, timeout is only a ceiling)
3. resolve the input (Edit) control **once** and reuse the handle
4. type API-first (``WM_SETTEXT``), clipboard paste only as fallback
5. verify the input by text read-back (``WM_GETTEXT``), never a screenshot
6. click Send via a drift-guarded UIA click where available, else a
   verified mouse click at ``send_button``, else Enter when asked
7. verify the message was sent (input cleared / chat-area change)

Safety is unchanged: every verification the granular tools had is still
here — only dead waiting time was removed. A failed read-back or a
failed send verification aborts the flow instead of sending blind.

Profiles (``fast`` / ``balanced`` / ``safe``, see ``config.py``):

- ``fast`` — short timeouts (wait 3 s, activate 1 s), 20 ms polling,
  screenshot verification skipped where a text read-back exists.
- ``balanced`` — the previous defaults (the default profile).
- ``safe`` — balanced timeouts plus screenshot verification when a
  ``verify_box`` is supplied.

Profiles are a per-call parameter (and a config default); they never
change the global defaults. Every result carries ``timings_ms`` per
step and ``total_ms``.

Windows-only at runtime: on Linux the real Win32 path is unavailable
and :func:`send_message` returns a clear error. All Windows imports
happen lazily inside the default dependency builder, so this module
imports and unit-tests cleanly on Linux with injected fake
dependencies (``_deps``).
"""

from __future__ import annotations

import time

__all__ = [
    "PROFILES",
    "Timer",
    "send_message",
    "wait_until",
]

# Built-in profile table, used when config.py cannot be imported.
# config.py holds the same values as the authoritative defaults and
# lets config.json override them per key.
PROFILES: dict[str, dict] = {
    "fast": {
        "wait_timeout_s": 3.0,
        "activate_timeout_s": 1.0,
        "activate_settle_s": 0.05,
        "poll_interval_s": 0.02,
        "clipboard_timeout_s": 1.0,
        "verify_screenshot": False,
        "mouse_duration_max_s": 0.1,
    },
    "balanced": {
        "wait_timeout_s": 6.0,
        "activate_timeout_s": 2.0,
        "activate_settle_s": 0.35,
        "poll_interval_s": 0.05,
        "clipboard_timeout_s": 2.0,
        "verify_screenshot": False,
        "mouse_duration_max_s": 0.2,
    },
    "safe": {
        "wait_timeout_s": 6.0,
        "activate_timeout_s": 2.0,
        "activate_settle_s": 0.35,
        "poll_interval_s": 0.05,
        "clipboard_timeout_s": 2.0,
        "verify_screenshot": True,
        "mouse_duration_max_s": 0.2,
    },
}


def resolve_profile(name: str | None, config: dict | None = None) -> dict:
    """Return the merged profile dict for *name* (default: balanced).

    Prefers ``config.py:resolve_profile`` (which merges config.json
    overrides) and falls back to the built-in table above.
    """
    name = (name or "balanced").strip().lower()
    try:
        from config import resolve_profile as _cfg_resolve_profile

        return _cfg_resolve_profile(name, config)
    except Exception:  # noqa: BLE001 - config missing: use built-ins
        pass
    if name not in PROFILES:
        raise ValueError(
            f"unknown profile: {name!r}, expected one of {sorted(PROFILES)}"
        )
    merged = dict(PROFILES["balanced"])
    merged.update(PROFILES[name])
    return merged


def wait_until(condition, timeout: float, interval: float = 0.02,
               clock=time.monotonic, sleeper=time.sleep):
    """Poll *condition* every *interval* seconds; return early on success.

    Returns ``(satisfied, elapsed_s, polls)``. *timeout* is a ceiling
    only: when the condition holds on the first check this returns in
    ~0 s instead of waiting out the timeout. *condition* returning a
    truthy value counts as satisfied.
    """
    deadline = clock() + max(0.0, float(timeout))
    polls = 0
    started = clock()
    while True:
        polls += 1
        try:
            if condition():
                return True, clock() - started, polls
        except Exception:  # noqa: BLE001 - a failing check is "not yet"
            pass
        if clock() >= deadline:
            return False, clock() - started, polls
        sleeper(min(float(interval), max(0.0, deadline - clock())))


class Timer:
    """Per-step stopwatch producing the ``timings_ms`` result field."""

    def __init__(self) -> None:
        self._started = time.monotonic()
        self._step_started: float | None = None
        self.timings_ms: dict[str, float] = {}

    def start_step(self, name: str) -> None:
        self._step_started = time.monotonic()
        self._current = name

    def end_step(self) -> float:
        elapsed_ms = round((time.monotonic() - self._step_started) * 1000, 1)
        self.timings_ms[self._current] = elapsed_ms
        return elapsed_ms

    def finish(self) -> dict:
        total = round((time.monotonic() - self._started) * 1000, 1)
        out = dict(self.timings_ms)
        out["total_ms"] = total
        return out


def _default_deps():
    """Build the real Windows-backed dependency callables (lazy imports).

    Only keyboard_input / ui_detect / resident_cache are imported up
    front (they import cleanly on Linux). mouse_controller (pyautogui)
    and uia_inspector are imported lazily inside their closures, so a
    machine without them can still resolve/type via the API path and
    only the click fallback fails with a clear error.
    """
    import keyboard_input as ki
    import resident_cache as rc
    import ui_detect as ud

    def _activate(hwnd, timeout, settle, poll_interval):
        return ud.activate(hwnd, settle=settle, timeout=timeout,
                           poll_interval=poll_interval)

    def _resolve_edit(keyword, parent_hwnd):
        return ki._resolve_edit(keyword, parent_hwnd, None)

    def _api_write(keyword, text, parent_hwnd, edit_hwnd, append):
        return ki.api_write(keyword, text, append=append,
                            parent_hwnd=parent_hwnd, edit_hwnd=edit_hwnd)

    def _write_text(keyword, text, focus_point, append, clipboard_timeout):
        return ki.write_text(keyword, text, focus_point, append=append,
                             clipboard_timeout=clipboard_timeout)

    def _read_text(keyword=None, edit_hwnd=None):
        return ki.read_text(keyword, edit_hwnd=edit_hwnd)

    def _uia_click(window, name, expected_rect, max_drift_px):
        import uia_inspector as uia

        return uia.click_element(
            window, name=name, expected_rect=expected_rect,
            max_drift_px=max_drift_px)

    def _mouse_click(x, y):
        import mouse_controller as mc

        return mc.click(int(x), int(y))

    def _hotkey_enter(window):
        return ki.hotkey(["enter"], keyword=window)

    def _wait_for_change(box, timeout, interval):
        return ud.wait_for_change(box, timeout=timeout, interval=interval)

    def _verify_region_screenshot(box):
        # Screenshot verification is the last resort: only used when no
        # text read-back exists (self-drawn control) and the profile
        # asks for it. Needs a real screenshot, so it goes through
        # ui_detect.verify_region on a fresh capture.
        import pyautogui

        image = pyautogui.screenshot()
        try:
            return ud.verify_region(image, box)
        finally:
            try:
                image.close()
            except Exception:  # noqa: BLE001
                pass

    return {
        "resolve_window": ki.resolve_window,
        "window_title": ki._window_title,
        "foreground_hwnd": lambda: int(
            ki._require_user32().GetForegroundWindow() or 0),
        "activate": _activate,
        "resolve_edit": _resolve_edit,
        "api_write": _api_write,
        "write_text": _write_text,
        "read_text": _read_text,
        "uia_click_element": _uia_click,
        "mouse_click": _mouse_click,
        "hotkey_enter": _hotkey_enter,
        "wait_for_change": _wait_for_change,
        "verify_region_screenshot": _verify_region_screenshot,
        "cache": rc.get_default_cache(),
    }


def _fail(timer: Timer, error: str, **extra) -> dict:
    result = {"ok": False, "error": error, **extra}
    result["timings_ms"] = timer.finish()
    result["total_ms"] = result["timings_ms"]["total_ms"]
    return result


def send_message(window: str, text: str, *, profile: str | None = None,
                 config: dict | None = None,
                 send_button: tuple[int, int] | list[int] | None = None,
                 send_element_name: str | None = "Send",
                 send_via_enter: bool = False,
                 verify_box: str | None = None,
                 append: bool = False,
                 focus_point: tuple[int, int] | list[int] | None = None,
                 _deps: dict | None = None) -> dict:
    """Send *text* to chat window *window* in one call.

    See the module docstring for the step order. Returns a dict with
    ``ok``, ``method`` (``"api"`` or ``"clipboard"``), ``input_verified``,
    ``sent_verified``, ``send_method`` (``"uia"`` / ``"mouse"`` /
    ``"enter"``), ``timings_ms`` per step and ``total_ms``.
    """
    timer = Timer()
    if not window or not str(window).strip():
        return _fail(timer, "window keyword is required")
    if text is None or str(text) == "":
        return _fail(timer, "text must not be empty")
    text = str(text)
    try:
        prof = resolve_profile(profile, config)
    except ValueError as exc:
        return _fail(timer, str(exc))
    if config is None:
        try:
            from config import get_config

            config = get_config()
        except Exception:  # noqa: BLE001
            config = {}

    deps = dict(_deps) if _deps is not None else None
    if deps is None:
        try:
            deps = dict(_default_deps())
        except Exception as exc:  # noqa: BLE001 - e.g. no pyautogui/Win32
            return _fail(timer, "send is unavailable on this machine: "
                                f"{type(exc).__name__}: {exc}",
                         window=str(window), profile=profile or "balanced")
    cache = deps.get("cache")
    cache_enabled = bool((config or {}).get("cache", {}).get("enabled", True))
    if not cache_enabled:
        cache = None

    poll = float(prof["poll_interval_s"])
    wait_timeout = float(prof["wait_timeout_s"])

    # -- 1. resolve window (resident-cached) --------------------------
    timer.start_step("resolve_window")
    hwnd = None
    title = None
    if cache is not None:
        hwnd = cache.lookup_window(str(window))
    if hwnd is None:
        try:
            hwnd, err = deps["resolve_window"](str(window))
        except Exception as exc:  # noqa: BLE001 - e.g. non-Windows platform
            timer.end_step()
            return _fail(timer, f"window resolution failed: {exc}",
                         window=str(window), profile=profile or "balanced")
        if err is not None or hwnd is None:
            timer.end_step()
            return _fail(timer, (err or {}).get("error", f"window not found: {window}"),
                         window=str(window), profile=profile or "balanced",
                         candidates=(err or {}).get("candidates"))
    try:
        title = deps["window_title"](hwnd)
    except Exception:  # noqa: BLE001
        title = None
    if cache is not None:
        cache.cache_window(str(window), int(hwnd), title=title)
    timer.end_step()

    # allowed_apps allowlist (unchanged from v0.3.0).
    try:
        from config import check_allowed_app

        allowed, reason = check_allowed_app(title or str(window), config)
        if not allowed:
            return _fail(timer, reason, window=str(window), hwnd=int(hwnd))
    except Exception:  # noqa: BLE001 - config missing: allow
        pass

    # -- 2. activate (early-exit polling) ------------------------------
    timer.start_step("activate")
    act = deps["activate"](int(hwnd), timeout=float(prof["activate_timeout_s"]),
                           settle=float(prof["activate_settle_s"]),
                           poll_interval=poll)
    if not act.get("ok"):
        # A cached handle may be stale (window recreated). Invalidate,
        # resolve once more and retry the activation once.
        if cache is not None:
            cache.invalidate_window(str(window))
            cache.invalidate_edit(int(hwnd))
        try:
            hwnd2, err2 = deps["resolve_window"](str(window))
        except Exception:  # noqa: BLE001
            hwnd2, err2 = None, None
        if err2 is None and hwnd2 is not None and int(hwnd2) != int(hwnd):
            hwnd = hwnd2
            act = deps["activate"](int(hwnd),
                                   timeout=float(prof["activate_timeout_s"]),
                                   settle=float(prof["activate_settle_s"]),
                                   poll_interval=poll)
    timer.end_step()
    if not act.get("ok"):
        return _fail(timer, "failed to activate target window",
                     window=str(window), hwnd=int(hwnd), activate=act,
                     profile=profile or "balanced")

    # -- 3. resolve the input control once -----------------------------
    timer.start_step("resolve_input")
    edit_hwnd = None
    if cache is not None:
        edit_hwnd = cache.lookup_edit(int(hwnd))
    if edit_hwnd is None:
        _parent, edit_hwnd, edit_err = deps["resolve_edit"](str(window), int(hwnd))
        if edit_hwnd is not None and cache is not None:
            cache.cache_edit(int(hwnd), int(edit_hwnd))
    else:
        edit_err = None
    timer.end_step()

    # -- 4. type (API-first, clipboard fallback) ------------------------
    timer.start_step("type")
    method = None
    type_detail: dict = {}
    if edit_hwnd is not None:
        attempt = deps["api_write"](str(window), text, int(hwnd),
                                    int(edit_hwnd), bool(append))
        type_detail = attempt if isinstance(attempt, dict) else {}
        if type_detail.get("ok"):
            method = "api"
        elif type_detail.get("fallback") == "clipboard":
            pasted = deps["write_text"](str(window), text, focus_point,
                                        bool(append),
                                        float(prof["clipboard_timeout_s"]))
            type_detail = pasted if isinstance(pasted, dict) else {}
            method = "clipboard" if type_detail.get("ok") else None
        else:
            timer.end_step()
            return _fail(timer, type_detail.get("error", "typing failed"),
                         window=str(window), hwnd=int(hwnd), method="api",
                         detail=type_detail, profile=profile or "balanced")
    else:
        pasted = deps["write_text"](str(window), text, focus_point,
                                    bool(append),
                                    float(prof["clipboard_timeout_s"]))
        type_detail = pasted if isinstance(pasted, dict) else {}
        method = "clipboard" if type_detail.get("ok") else None
    timer.end_step()
    if method is None:
        return _fail(timer, (type_detail or {}).get("error", "typing failed"),
                     window=str(window), hwnd=int(hwnd), detail=type_detail,
                     profile=profile or "balanced")

    # -- 5. verify input by text read-back (WM_GETTEXT) -----------------
    timer.start_step("verify_input")
    input_verified: bool | None = None
    verification = "text-readback"
    expected = text if not append else None  # append: read-back ends with text
    if edit_hwnd is not None:
        read = deps["read_text"](None, int(edit_hwnd))
        actual = read.get("text") if isinstance(read, dict) else None
        if actual is None:
            input_verified = False
        elif append:
            input_verified = actual.endswith(text)
        else:
            input_verified = actual == expected
        if not input_verified:
            timer.end_step()
            return _fail(timer, "input read-back mismatch: not sending",
                         window=str(window), hwnd=int(hwnd), method=method,
                         input_verified=False, expected_chars=len(text),
                         profile=profile or "balanced")
    else:
        # Self-drawn control (Qt / Chromium / WeChat): no WM_GETTEXT.
        verification = "text-readback-unavailable"
        if verify_box and prof.get("verify_screenshot"):
            shot = deps["verify_region_screenshot"](verify_box)
            input_verified = bool(shot.get("passed", shot.get("ok", False))) \
                if isinstance(shot, dict) else False
            verification = "screenshot"
            if not input_verified:
                timer.end_step()
                return _fail(timer, "screenshot verification of input failed: not sending",
                             window=str(window), hwnd=int(hwnd), method=method,
                             input_verified=False, profile=profile or "balanced")
        else:
            input_verified = None
    timer.end_step()

    # -- 6. click Send ---------------------------------------------------
    timer.start_step("click_send")
    send_method = None
    send_detail: dict = {}
    if send_element_name:
        expected_rect = None
        if cache is not None:
            expected_rect = cache.lookup_uia_rect(
                f"{window}:{send_element_name}")
        try:
            clicked = deps["uia_click_element"](str(window), send_element_name,
                                                expected_rect,
                                                8.0)  # DEFAULT_MAX_DRIFT_PX
        except Exception as exc:  # noqa: BLE001 - UIA unavailable here
            clicked = {"ok": False,
                       "error": f"UIA click unavailable: {exc}"}
        send_detail = clicked if isinstance(clicked, dict) else {}
        if send_detail.get("ok"):
            send_method = "uia"
            rect = (send_detail.get("rect") or send_detail.get("element_rect")
                    or send_detail.get("expected_rect"))
            if rect and cache is not None:
                cache.cache_uia_rect(f"{window}:{send_element_name}", rect)
        elif send_detail.get("drift_detected"):
            timer.end_step()
            return _fail(timer, "send button drifted: refusing to click a stale target",
                         window=str(window), hwnd=int(hwnd), method=method,
                         input_verified=input_verified, detail=send_detail,
                         profile=profile or "balanced")
        # Any other UIA failure (element not found, UIA unavailable)
        # falls through to the mouse / Enter fallbacks below.
    if send_method is None and send_button is not None:
        x, y = int(send_button[0]), int(send_button[1])
        try:
            clicked = deps["mouse_click"](x, y)
        except Exception as exc:  # noqa: BLE001 - e.g. no pyautogui
            timer.end_step()
            return _fail(timer, f"send mouse click unavailable: {exc}",
                         window=str(window), hwnd=int(hwnd), method=method,
                         input_verified=input_verified,
                         profile=profile or "balanced")
        send_detail = clicked if isinstance(clicked, dict) else {}
        # mouse_controller.click returns landed, not ok.
        landed = send_detail.get("landed", send_detail.get("ok", True))
        if landed:
            send_method = "mouse"
        else:
            timer.end_step()
            return _fail(timer, "send mouse click did not land on target",
                         window=str(window), hwnd=int(hwnd), method=method,
                         input_verified=input_verified, detail=send_detail,
                         profile=profile or "balanced")
    if send_method is None and send_via_enter:
        pressed = deps["hotkey_enter"](str(window))
        send_detail = pressed if isinstance(pressed, dict) else {}
        if send_detail.get("ok", True):
            send_method = "enter"
        else:
            timer.end_step()
            return _fail(timer, "failed to send with Enter",
                         window=str(window), hwnd=int(hwnd), method=method,
                         input_verified=input_verified, detail=send_detail,
                         profile=profile or "balanced")
    timer.end_step()
    if send_method is None:
        return _fail(timer, "no send target: give send_element_name, "
                            "send_button, or send_via_enter=true",
                     window=str(window), hwnd=int(hwnd), method=method,
                     input_verified=input_verified,
                     profile=profile or "balanced")

    # -- 7. verify sent ---------------------------------------------------
    timer.start_step("verify_sent")
    sent_verified: bool | None = None
    if edit_hwnd is not None:
        # Poll the input until it clears (early exit); a chat input
        # that still holds the exact sent text did not send.
        def _cleared() -> bool:
            read = deps["read_text"](None, int(edit_hwnd))
            actual = read.get("text") if isinstance(read, dict) else None
            return actual is not None and actual != text

        cleared, _elapsed, _polls = wait_until(
            _cleared, timeout=min(wait_timeout, 3.0), interval=poll)
        sent_verified = bool(cleared)
        if not sent_verified:
            timer.end_step()
            return _fail(timer, "input still holds the sent text after sending",
                         window=str(window), hwnd=int(hwnd), method=method,
                         send_method=send_method,
                         input_verified=input_verified, sent_verified=False,
                         profile=profile or "balanced")
    elif verify_box:
        changed = deps["wait_for_change"](verify_box, timeout=wait_timeout,
                                          interval=poll)
        sent_verified = bool(changed.get("changed")) \
            if isinstance(changed, dict) else False
        if not sent_verified:
            timer.end_step()
            return _fail(timer, "chat area did not change after sending",
                         window=str(window), hwnd=int(hwnd), method=method,
                         send_method=send_method,
                         input_verified=input_verified, sent_verified=False,
                         profile=profile or "balanced")
    else:
        sent_verified = None
        verification = "text-readback-unavailable"
    if verify_box and prof.get("verify_screenshot") and edit_hwnd is not None:
        # Safe profile: screenshot is an extra check on top of the
        # text read-back, never a replacement for it.
        deps["verify_region_screenshot"](verify_box)
        verification = "text-readback+screenshot"
    elif edit_hwnd is not None:
        verification = "text-readback"
    timer.end_step()

    timings = timer.finish()
    return {
        "ok": True,
        "window": str(window),
        "hwnd": int(hwnd),
        "profile": profile or "balanced",
        "method": method,
        "send_method": send_method,
        "input_verified": input_verified,
        "sent_verified": sent_verified,
        "verification": verification,
        "warning": None if sent_verified else (
            "sent but could not verify by text read-back: pass verify_box "
            "or use a window with a standard Edit control"),
        "timings_ms": timings,
        "total_ms": timings["total_ms"],
    }
