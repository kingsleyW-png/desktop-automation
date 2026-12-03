"""One-call WeChat PC contact-search + message send (`wechat_send`).

Solves the multi-hop permission & latency problem for self-drawn WeChat 4.x
(Qt5) windows: instead of 10+ separate screenshot / coordinate / click / type
MCP calls, this module performs the full workflow in **one process / one MCP
call**:

1. Resolve & activate the WeChat window (resident-cached, with Win32
   foreground-lock recovery via ``ui_detect.activate``).
2. Ensure WeChat is on the Chat tab (detects the green Chat icon in the
   left navigation rail; clicks it programmatically only when needed).
3. Press ``Ctrl+F``, paste the target ``contact`` name (preserving and
   restoring the user's clipboard), wait with early-exit polling for the
   search dropdown to update, and press ``Enter`` to open the conversation.
4. Click the message input area (computed programmatically from
   ``client_rect``), optionally clear any stale draft, paste ``text``,
   and verify non-background content appeared in the input box.
5. Capture a pre-send baseline of the chat history area, click the
   programmatically detected ``发送`` (Send) button (or press ``Enter``
   when ``send_via_enter=True``), and poll the chat area against the
   pre-send baseline to verify the message rendered.
6. Restore the user's original mouse position in ``finally``.

Safety rules preserved:
- Enforces ``allowed_apps`` from ``config.json``.
- Re-verifies foreground ownership before every keyboard/click action.
- Aborts before sending if the input box appears empty after pasting.
- Supports ``dry_run=True`` (opens the contact and types the text without
  clicking Send).
- Pure dependency injection via ``_deps`` so unit tests run cleanly on
  Linux and Windows without real GUI side effects.
"""

from __future__ import annotations

import time

from send_message import Timer, resolve_profile, wait_until

__all__ = [
    "DEFAULT_WINDOW_KEYWORDS",
    "compute_wechat_layout",
    "detect_chat_icon_state",
    "detect_send_button_center",
    "wechat_send",
]

DEFAULT_WINDOW_KEYWORDS = ("微信", "WeChat")

# Minimum non-background pixel count inside the input box to confirm text
# was pasted (even a 1-character message renders >15 dark pixels).
MIN_INPUT_CONTENT_PIXELS = 15
# Minimum added non-background pixels inside the chat input box during contact
# search to detect an accidental leak of the contact name into the chat input
# (larger than a 2x18 blinking caret so focus-out never false-positives).
MIN_SEARCH_LEAK_PIXELS = 45
# Minimum changed pixels in the search dropdown box to confirm it opened/closed.
MIN_DROPDOWN_CHANGED_PIXELS = 60
# Minimum green pixels in the sidebar chat-icon box when the Chat tab is active.
MIN_CHAT_TAB_GREEN_PIXELS = 25
# Minimum changed pixels in the chat history area after sending a message.
MIN_SENT_CHANGED_PIXELS = 40
# Pixel grayscale delta to count as changed.
DIFF_PIXEL_THRESHOLD = 10
# Input/button background delta thresholds (WeChat 4.x light theme).
NON_WHITE_MAX_RGB = 242
SEND_BTN_MAX_RGB = 248
CHAT_ICON_DARK_MAX_RGB = 160


def compute_wechat_layout(client_rect: list[int] | tuple[int, int, int, int]) -> dict:
    """Compute programmatic screen-coordinate regions from WeChat's client_rect.

    All boxes are ``(x0, y0, x1, y1)`` in absolute screen pixels.
    Calibrated for WeChat 4.x Windows (Qt5) across arbitrary window positions
    and sizes (>= 400x360).
    """
    cx0, cy0, cx1, cy1 = [int(v) for v in client_rect]
    w = cx1 - cx0
    h = cy1 - cy0
    if w < 360 or h < 320:
        raise ValueError(f"WeChat client_rect too small: {client_rect!r}")

    # Left navigation rail is ~60px wide; chat list is ~250px wide.
    chat_pane_x0 = cx0 + min(330, max(240, int(w * 0.36)))
    input_top_y = cy1 - min(155, max(120, int(h * 0.24)))

    sidebar_chat_box = (cx0 + 8, cy0 + 82, cx0 + 58, cy0 + 145)
    search_box_point = (
        cx0 + max(88, min(160, (chat_pane_x0 - cx0 - 60) // 2 + 50)),
        cy0 + 38,
    )
    search_dropdown_box = (cx0 + 62, cy0 + 62, min(cx1 - 10, cx0 + 315), min(cy1 - 20, cy0 + 320))
    chat_area_box = (chat_pane_x0, cy0 + 68, cx1 - 16, max(cy0 + 140, input_top_y - 12))
    input_text_box = (chat_pane_x0 + 6, input_top_y + 8, cx1 - 20, cy1 - 56)
    input_focus_point = (
        chat_pane_x0 + max(40, (cx1 - chat_pane_x0) // 3),
        min(cy1 - 65, input_top_y + 38),
    )
    send_btn_search_box = (max(chat_pane_x0, cx1 - 98), cy1 - 62, cx1 - 8, cy1 - 10)
    send_btn_fallback = (cx1 - 48, cy1 - 34)

    return {
        "client_rect": [cx0, cy0, cx1, cy1],
        "sidebar_chat_box": sidebar_chat_box,
        "search_box_point": search_box_point,
        "search_dropdown_box": search_dropdown_box,
        "chat_area_box": chat_area_box,
        "input_text_box": input_text_box,
        "input_focus_point": input_focus_point,
        "send_btn_search_box": send_btn_search_box,
        "send_btn_fallback": send_btn_fallback,
    }


def detect_chat_icon_state(image, box: tuple[int, int, int, int],
                           green_spec: dict | None = None) -> dict:
    """Inspect a cropped image of ``sidebar_chat_box`` (origin = box[:2]).

    Returns ``{"is_chat_tab": bool, "green_pixels": int, "click_point": (x, y)}``.
    ``click_point`` is computed programmatically from the dark outline pixels
    of the chat icon (or the box centre if no outline is detected).
    """
    rgb = image.convert("RGB")
    w, h = rgb.size
    pix = rgb.load()
    if green_spec is None:
        green_spec = {"r_max": 100, "g_min": 150, "b_max": 170}
    r_max = green_spec.get("r_max", 100)
    g_min = green_spec.get("g_min", 150)
    b_max = green_spec.get("b_max", 170)

    green_count = 0
    dark_xs: list[int] = []
    dark_ys: list[int] = []
    for y in range(h):
        for x in range(w):
            r, g, b = pix[x, y][:3]
            if r <= r_max and g >= g_min and b <= b_max:
                green_count += 1
            elif r <= CHAT_ICON_DARK_MAX_RGB and g <= CHAT_ICON_DARK_MAX_RGB and b <= CHAT_ICON_DARK_MAX_RGB:
                dark_xs.append(x)
                dark_ys.append(y)

    bx0, by0, bx1, by1 = box
    if dark_xs and dark_ys:
        cx = bx0 + (min(dark_xs) + max(dark_xs)) // 2
        cy = by0 + (min(dark_ys) + max(dark_ys)) // 2
    else:
        cx = (bx0 + bx1) // 2
        cy = (by0 + by1) // 2

    return {
        "is_chat_tab": green_count >= MIN_CHAT_TAB_GREEN_PIXELS,
        "green_pixels": green_count,
        "click_point": (int(cx), int(cy)),
    }


def detect_send_button_center(image, box: tuple[int, int, int, int],
                              fallback: tuple[int, int]) -> tuple[int, int]:
    """Detect the WeChat Send ('发送') button center inside ``box``.

    Expects ``image`` cropped to ``box`` (screen origin ``box[:2]``).
    Finds the bounding box of non-white button pixels (gray pill when idle,
    green pill when active) and returns its screen centre, or ``fallback``
    if the detected box is implausibly small.
    """
    rgb = image.convert("RGB")
    w, h = rgb.size
    pix = rgb.load()
    xs: list[int] = []
    ys: list[int] = []
    # Skip 2px margin so window edges cannot pollute the button bbox.
    for y in range(2, max(2, h - 2)):
        for x in range(2, max(2, w - 2)):
            r, g, b = pix[x, y][:3]
            if r < SEND_BTN_MAX_RGB and g < SEND_BTN_MAX_RGB and b < SEND_BTN_MAX_RGB:
                xs.append(x)
                ys.append(y)
    if len(xs) >= 100:
        bx0, by0, bx1, by1 = min(xs), min(ys), max(xs), max(ys)
        if (bx1 - bx0) >= 24 and (by1 - by0) >= 14:
            return (int(box[0] + (bx0 + bx1) // 2),
                    int(box[1] + (by0 + by1) // 2))
    return (int(fallback[0]), int(fallback[1]))


def _count_non_background_pixels(image) -> int:
    """Count pixels differing clearly from the dominant background colour."""
    rgb = image.convert("RGB")
    w, h = rgb.size
    if w <= 0 or h <= 0:
        return 0
    pix = rgb.load()
    # Sample border pixels to estimate the input box background (works for light & dark themes).
    samples = []
    step_x = max(1, w // 12)
    for x in range(0, w, step_x):
        samples.append(pix[x, 0][:3])
        samples.append(pix[x, h - 1][:3])
    bg = max(set(samples), key=samples.count) if samples else (255, 255, 255)
    br, bg_g, bb = bg
    count = 0
    for y in range(h):
        for x in range(w):
            r, g, b = pix[x, y][:3]
            if abs(r - br) > 25 or abs(g - bg_g) > 25 or abs(b - bb) > 25:
                count += 1
    return count


def _count_changed_pixels(img_a, img_b) -> int:
    """Count grayscale pixels differing by > DIFF_PIXEL_THRESHOLD between two equal-sized crops."""
    from PIL import ImageChops

    ga = img_a.convert("L")
    gb = img_b.convert("L")
    if ga.size != gb.size:
        return 0
    diff = ImageChops.difference(ga, gb)
    hist = diff.histogram()
    return sum(hist[DIFF_PIXEL_THRESHOLD + 1:])


def _default_deps() -> dict:
    """Build real Windows-backed callables lazily (so module imports cleanly on Linux)."""
    import keyboard_input as ki
    import mouse_controller as mc
    import pyautogui
    import resident_cache as rc
    import ui_detect as ud

    def _capture_box(box: tuple[int, int, int, int]):
        x0, y0, x1, y1 = [int(v) for v in box]
        return pyautogui.screenshot(region=(x0, y0, max(1, x1 - x0), max(1, y1 - y0)))

    def _activate(hwnd: int, timeout: float, settle: float, poll_interval: float):
        return ud.activate(hwnd, settle=settle, timeout=timeout,
                           poll_interval=poll_interval)

    def _hotkey(keys: list[str], keyword: str | None = None):
        return ki.hotkey(keys, keyword=keyword)

    def _paste_text(text: str, timeout: float):
        return ki.paste_text(text, timeout=timeout)

    def _mouse_pos():
        pos = mc.position()
        return (int(pos["x"]), int(pos["y"]))

    def _mouse_move(x: int, y: int):
        return mc.move(int(x), int(y))

    def _mouse_click(x: int, y: int):
        return mc.click(int(x), int(y))

    return {
        "resolve_window": ki.resolve_window,
        "window_title": ki._window_title,
        "foreground_hwnd": lambda: int(ki._require_user32().GetForegroundWindow() or 0),
        "activate": _activate,
        "capture_box": _capture_box,
        "hotkey": _hotkey,
        "paste_text": _paste_text,
        "mouse_position": _mouse_pos,
        "mouse_move": _mouse_move,
        "mouse_click": _mouse_click,
        "green_spec": dict(ud.WECHAT_GREEN),
        "cache": rc.get_default_cache(),
        "sleep": time.sleep,
        "clock": time.monotonic,
    }


def _fail(timer: Timer, error: str, **extra) -> dict:
    out = {"ok": False, "error": error, **extra}
    out["timings_ms"] = timer.finish()
    out["total_ms"] = out["timings_ms"]["total_ms"]
    return out


def wechat_send(
    contact: str,
    text: str,
    *,
    window: str = "微信",
    profile: str | None = None,
    config: dict | None = None,
    send_via_enter: bool = False,
    clear_existing_input: bool = True,
    dry_run: bool = False,
    _deps: dict | None = None,
) -> dict:
    """Search *contact* in WeChat PC and send *text* in one in-process call."""
    timer = Timer()
    if not contact or not str(contact).strip():
        return _fail(timer, "contact must not be empty")
    if text is None or str(text) == "":
        return _fail(timer, "text must not be empty")
    contact = str(contact).strip()
    text = str(text)
    window = str(window or "微信").strip() or "微信"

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
        except Exception as exc:  # noqa: BLE001
            return _fail(timer, f"wechat_send is unavailable on this machine: {type(exc).__name__}: {exc}",
                         contact=contact, window=window)

    sleep = deps.get("sleep", time.sleep)
    clock = deps.get("clock", time.monotonic)
    cache = deps.get("cache")
    if not bool((config or {}).get("cache", {}).get("enabled", True)):
        cache = None

    poll = float(prof["poll_interval_s"])
    wait_timeout = float(prof["wait_timeout_s"])
    clip_timeout = float(prof["clipboard_timeout_s"])
    is_fast = (profile or "").strip().lower() == "fast"

    # Save cursor position so we always leave the user's desktop undisturbed.
    orig_mouse = None
    try:
        orig_mouse = deps["mouse_position"]()
    except Exception:  # noqa: BLE001
        orig_mouse = None

    try:
        # -- 1. resolve window ------------------------------------------
        timer.start_step("resolve_window")
        hwnd = None
        resolved_keyword = window
        if cache is not None:
            hwnd = cache.lookup_window(window)
        if hwnd is None:
            keywords_to_try = [window]
            if window == "微信":
                keywords_to_try.append("WeChat")
            last_err = None
            for kw in keywords_to_try:
                try:
                    cand_hwnd, err = deps["resolve_window"](kw)
                except Exception as exc:  # noqa: BLE001
                    timer.end_step()
                    return _fail(timer, f"window resolution failed: {exc}",
                                 contact=contact, window=window)
                if err is None and cand_hwnd is not None:
                    hwnd = int(cand_hwnd)
                    resolved_keyword = kw
                    break
                last_err = err
            if hwnd is None:
                timer.end_step()
                return _fail(timer, (last_err or {}).get("error", f"window not found: {window}"),
                             contact=contact, window=window,
                             candidates=(last_err or {}).get("candidates"))
        try:
            title = deps["window_title"](int(hwnd))
        except Exception:  # noqa: BLE001
            title = None
        if cache is not None:
            cache.cache_window(resolved_keyword, int(hwnd), title=title)
        timer.end_step()

        # allowed_apps check.
        try:
            from config import check_allowed_app

            allowed, reason = check_allowed_app(title or resolved_keyword, config)
            if not allowed:
                return _fail(timer, reason, contact=contact, window=resolved_keyword,
                             hwnd=int(hwnd))
        except Exception:  # noqa: BLE001
            pass

        # -- 2. activate window -----------------------------------------
        timer.start_step("activate")
        act = deps["activate"](int(hwnd), float(prof["activate_timeout_s"]),
                               float(prof["activate_settle_s"]), poll)
        if not act.get("ok") and cache is not None:
            cache.invalidate_window(resolved_keyword)
            hwnd2, err2 = deps["resolve_window"](resolved_keyword)
            if err2 is None and hwnd2 is not None and int(hwnd2) != int(hwnd):
                hwnd = int(hwnd2)
                act = deps["activate"](hwnd, float(prof["activate_timeout_s"]),
                                       float(prof["activate_settle_s"]), poll)
        timer.end_step()
        if not act.get("ok"):
            return _fail(timer, "failed to activate WeChat window",
                         contact=contact, window=resolved_keyword,
                         hwnd=int(hwnd), activate=act)

        client_rect = act.get("client_rect") or act.get("rect")
        if not client_rect or len(client_rect) != 4:
            return _fail(timer, "WeChat window rectangle unavailable",
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd))
        try:
            layout = compute_wechat_layout(client_rect)
        except ValueError as exc:
            return _fail(timer, str(exc), contact=contact, window=resolved_keyword,
                         hwnd=int(hwnd))

        def _ensure_fg() -> bool:
            if int(deps["foreground_hwnd"]() or 0) == int(hwnd):
                return True
            re_act = deps["activate"](int(hwnd), min(1.0, float(prof["activate_timeout_s"])),
                                      0.03, poll)
            return bool(re_act.get("ok"))

        # -- 3. ensure Chat tab is active -------------------------------
        timer.start_step("ensure_chat_tab")
        switched_to_chat_tab = False
        sidebar_box = layout["sidebar_chat_box"]
        green_spec = deps.get("green_spec")
        sidebar_img = deps["capture_box"](sidebar_box)
        tab_state = detect_chat_icon_state(sidebar_img, sidebar_box, green_spec)
        if not tab_state["is_chat_tab"]:
            if not _ensure_fg():
                timer.end_step()
                return _fail(timer, "WeChat lost foreground before switching to Chat tab",
                             contact=contact, window=resolved_keyword, hwnd=int(hwnd))
            cx, cy = tab_state["click_point"]
            deps["mouse_click"](cx, cy)
            switched_to_chat_tab = True

            def _chat_tab_ready() -> bool:
                img = deps["capture_box"](sidebar_box)
                return detect_chat_icon_state(img, sidebar_box, green_spec)["is_chat_tab"]

            wait_until(_chat_tab_ready, timeout=min(wait_timeout, 1.5),
                       interval=max(poll, 0.03), clock=clock, sleeper=sleep)
        timer.end_step()

        # -- 4. search and open contact via search box + Ctrl+F ---------
        timer.start_step("select_contact")
        if not _ensure_fg():
            timer.end_step()
            return _fail(timer, "WeChat lost foreground before searching contact",
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd))

        dropdown_box = layout["search_dropdown_box"]
        input_box = layout["input_text_box"]
        before_search_img = deps["capture_box"](dropdown_box)
        before_input_img = deps["capture_box"](input_box)
        before_input_non_bg = _count_non_background_pixels(before_input_img)

        # Explicitly click the search box first so focus leaves the active chat
        # input even if Ctrl+F is dropped by an IME or busy Qt event loop.
        sbx, sby = layout["search_box_point"]
        deps["mouse_click"](sbx, sby)
        sleep(0.05 if is_fast else 0.08)

        hk = deps["hotkey"](["ctrl", "f"], resolved_keyword)
        if isinstance(hk, dict) and not hk.get("ok", True):
            timer.end_step()
            return _fail(timer, hk.get("error", "Ctrl+F failed"),
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd))
        sleep(0.10 if is_fast else 0.16)

        # Clear any leftover search query and paste the target contact name.
        deps["hotkey"](["ctrl", "a"], resolved_keyword)
        deps["hotkey"](["backspace"], resolved_keyword)
        pasted_contact = deps["paste_text"](contact, clip_timeout)
        if not (isinstance(pasted_contact, dict) and pasted_contact.get("ok")):
            timer.end_step()
            return _fail(timer, (pasted_contact or {}).get("error", "failed to paste contact name"),
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd))

        # Guard against focus leak: verify the search dropdown actually appeared
        # AND the contact name did not leak into the active chat's input box.
        # NEVER press Enter if either check fails — pressing Enter in a chat
        # input box would send the contact name as a message to the wrong chat.
        def _dropdown_updated() -> bool:
            cur = deps["capture_box"](dropdown_box)
            return _count_changed_pixels(before_search_img, cur) >= MIN_DROPDOWN_CHANGED_PIXELS

        dropdown_ready, _el, _pl = wait_until(
            _dropdown_updated, timeout=min(wait_timeout, 2.0),
            interval=max(poll, 0.04), clock=clock, sleeper=sleep)

        after_input_img = deps["capture_box"](input_box)
        after_input_non_bg = _count_non_background_pixels(after_input_img)
        input_leaked = (
            (after_input_non_bg - before_input_non_bg) >= MIN_SEARCH_LEAK_PIXELS
            and _count_changed_pixels(before_input_img, after_input_img) >= MIN_SEARCH_LEAK_PIXELS
        )

        if input_leaked:
            # Best-effort cleanup of the accidentally pasted contact name from
            # the chat input box; do NOT press Enter.
            try:
                fx_clean, fy_clean = layout["input_focus_point"]
                deps["mouse_click"](fx_clean, fy_clean)
                deps["hotkey"](["ctrl", "a"], resolved_keyword)
                deps["hotkey"](["backspace"], resolved_keyword)
            except Exception:  # noqa: BLE001
                pass
            timer.end_step()
            return _fail(
                timer,
                "contact search leaked into chat input box: aborted without pressing Enter",
                contact=contact, window=resolved_keyword, hwnd=int(hwnd),
                switched_to_chat_tab=switched_to_chat_tab,
                search_verified=False,
            )

        if not dropdown_ready:
            try:
                deps["hotkey"](["escape"], resolved_keyword)
            except Exception:  # noqa: BLE001
                pass
            timer.end_step()
            return _fail(
                timer,
                "search dropdown did not appear for contact: aborted without pressing Enter",
                contact=contact, window=resolved_keyword, hwnd=int(hwnd),
                switched_to_chat_tab=switched_to_chat_tab,
                search_verified=False,
            )

        sleep(0.12 if is_fast else 0.20)

        if not _ensure_fg():
            timer.end_step()
            return _fail(timer, "WeChat lost foreground before opening contact",
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd))

        dropdown_open_img = deps["capture_box"](dropdown_box)
        enter_res = deps["hotkey"](["enter"], resolved_keyword)
        if isinstance(enter_res, dict) and not enter_res.get("ok", True):
            timer.end_step()
            return _fail(timer, enter_res.get("error", "Enter to open contact failed"),
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd))

        # Confirm the search dropdown actually dismissed after Enter (meaning a
        # search result was opened rather than staying stuck on no results).
        def _dropdown_closed() -> bool:
            cur = deps["capture_box"](dropdown_box)
            return _count_changed_pixels(dropdown_open_img, cur) >= MIN_DROPDOWN_CHANGED_PIXELS

        dropdown_closed, _el, _pl = wait_until(
            _dropdown_closed, timeout=min(wait_timeout, 1.5),
            interval=max(poll, 0.04), clock=clock, sleeper=sleep)
        if not dropdown_closed:
            try:
                deps["hotkey"](["escape"], resolved_keyword)
            except Exception:  # noqa: BLE001
                pass
            timer.end_step()
            return _fail(
                timer,
                "search dropdown did not close after pressing Enter (contact not opened): aborting send",
                contact=contact, window=resolved_keyword, hwnd=int(hwnd),
                switched_to_chat_tab=switched_to_chat_tab,
                search_verified=False,
            )

        sleep(0.10 if is_fast else 0.18)
        timer.end_step()

        # -- 5. focus input box & paste message -------------------------
        timer.start_step("type_message")
        if not _ensure_fg():
            timer.end_step()
            return _fail(timer, "WeChat lost foreground before typing message",
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd))

        fx, fy = layout["input_focus_point"]
        deps["mouse_click"](fx, fy)
        sleep(0.05 if is_fast else 0.10)

        if clear_existing_input:
            deps["hotkey"](["ctrl", "a"], resolved_keyword)
            deps["hotkey"](["backspace"], resolved_keyword)
            sleep(0.03 if is_fast else 0.06)

        pasted_msg = deps["paste_text"](text, clip_timeout)
        if not (isinstance(pasted_msg, dict) and pasted_msg.get("ok")):
            timer.end_step()
            return _fail(timer, (pasted_msg or {}).get("error", "failed to paste message text"),
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd))
        sleep(0.06 if is_fast else 0.12)
        timer.end_step()

        # -- 6. verify input box has content ----------------------------
        timer.start_step("verify_input")
        input_box = layout["input_text_box"]

        def _input_has_content() -> bool:
            img = deps["capture_box"](input_box)
            return _count_non_background_pixels(img) >= MIN_INPUT_CONTENT_PIXELS

        input_verified, _el, _pl = wait_until(
            _input_has_content, timeout=min(wait_timeout, 1.0),
            interval=max(poll, 0.03), clock=clock, sleeper=sleep)
        timer.end_step()
        if not input_verified:
            return _fail(timer, "input box appears empty after pasting: aborting send",
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd),
                         switched_to_chat_tab=switched_to_chat_tab,
                         input_verified=False)

        if dry_run:
            timings = timer.finish()
            return {
                "ok": True,
                "dry_run": True,
                "contact": contact,
                "window": resolved_keyword,
                "hwnd": int(hwnd),
                "profile": profile or "balanced",
                "switched_to_chat_tab": switched_to_chat_tab,
                "input_verified": True,
                "sent_verified": False,
                "send_method": None,
                "timings_ms": timings,
                "total_ms": timings["total_ms"],
            }

        # -- 7. click Send (or Enter) & capture pre-send chat baseline --
        timer.start_step("click_send")
        chat_area_box = layout["chat_area_box"]
        before_chat_img = deps["capture_box"](chat_area_box)

        if not _ensure_fg():
            timer.end_step()
            return _fail(timer, "WeChat lost foreground before sending",
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd),
                         input_verified=True)

        send_method = None
        if send_via_enter:
            res = deps["hotkey"](["enter"], resolved_keyword)
            if isinstance(res, dict) and not res.get("ok", True):
                timer.end_step()
                return _fail(timer, res.get("error", "Enter send failed"),
                             contact=contact, window=resolved_keyword,
                             hwnd=int(hwnd), input_verified=True)
            send_method = "enter"
        else:
            btn_box = layout["send_btn_search_box"]
            btn_img = deps["capture_box"](btn_box)
            sx, sy = detect_send_button_center(btn_img, btn_box, layout["send_btn_fallback"])
            clicked = deps["mouse_click"](sx, sy)
            if isinstance(clicked, dict) and not clicked.get("landed", clicked.get("ok", True)):
                timer.end_step()
                return _fail(timer, "send button click did not land on target",
                             contact=contact, window=resolved_keyword,
                             hwnd=int(hwnd), input_verified=True, detail=clicked)
            send_method = "mouse"
        timer.end_step()

        # -- 8. verify message rendered in chat area --------------------
        timer.start_step("verify_sent")

        def _chat_changed() -> bool:
            cur = deps["capture_box"](chat_area_box)
            return _count_changed_pixels(before_chat_img, cur) >= MIN_SENT_CHANGED_PIXELS

        sent_verified, _el2, _pl2 = wait_until(
            _chat_changed, timeout=wait_timeout,
            interval=max(poll, 0.04), clock=clock, sleeper=sleep)
        timer.end_step()

        if not sent_verified:
            return _fail(timer, "chat area did not change after sending",
                         contact=contact, window=resolved_keyword, hwnd=int(hwnd),
                         switched_to_chat_tab=switched_to_chat_tab,
                         input_verified=True, sent_verified=False,
                         send_method=send_method)

        timings = timer.finish()
        return {
            "ok": True,
            "dry_run": False,
            "contact": contact,
            "window": resolved_keyword,
            "hwnd": int(hwnd),
            "profile": profile or "balanced",
            "switched_to_chat_tab": switched_to_chat_tab,
            "input_verified": True,
            "sent_verified": True,
            "send_method": send_method,
            "timings_ms": timings,
            "total_ms": timings["total_ms"],
        }
    finally:
        if orig_mouse is not None:
            try:
                deps["mouse_move"](orig_mouse[0], orig_mouse[1])
            except Exception:  # noqa: BLE001
                pass
