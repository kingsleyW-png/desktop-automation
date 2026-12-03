"""MCP stdio server for desktop-automation (pure Python standard library).

Speaks the MCP JSON-RPC 2.0 surface over stdio (one JSON message per line):
initialize, ping, tools/list and tools/call. No third-party dependency is
needed, and no Windows-only module is imported at start-up: the underlying
mouse / keyboard / UI / desktop / launcher modules are imported lazily
inside the tool handlers, so tools/list works on Linux without pyautogui,
ctypes user32 or any other Windows dependency.

Tool handlers always return a dict with an "ok" boolean (or a structured
error dict); they never let a traceback escape. Tool results are delivered
as a single text content block holding the JSON-encoded result, with
"isError" set when "ok" is false. Nothing is ever written to stdout except
JSON-RPC responses.

Usage (Claude Desktop / Cursor MCP config, see mcp.example.json):
    python mcp_server.py

Smoke test (no Windows needed):
    printf '%s\\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}' \
      '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
      '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"sysinfo","arguments":{}}}' \
      | python mcp_server.py
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import time

SERVER_NAME = "desktop-automation"
SERVER_VERSION = "0.4.0"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

_TOOLS_CACHE: list[dict] | None = None


def _repo_root() -> str:
    """Directory containing this file (== the repository root)."""
    return os.path.dirname(os.path.abspath(__file__))


def _ensure_repo_on_path() -> None:
    """Make the sibling modules importable regardless of the cwd."""
    root = _repo_root()
    if root not in sys.path:
        sys.path.insert(0, root)


def _type_to_json_schema(param_type: str) -> dict:
    """Map a tools.json parameter type to a JSON Schema fragment."""
    if param_type == "integer":
        return {"type": "integer"}
    if param_type == "number":
        return {"type": "number"}
    if param_type == "boolean":
        return {"type": "boolean"}
    if param_type == "string[]":
        return {"type": "array", "items": {"type": "string"}}
    if param_type == "integer[]":
        return {"type": "array", "items": {"type": "integer"}}
    if param_type == "array":
        return {"type": "array"}
    if param_type == "object":
        return {"type": "object"}
    return {"type": "string"}


def _tool_to_mcp_schema(entry: dict) -> dict:
    """Convert one tools.json entry to an MCP tool definition."""
    properties: dict = {}
    required: list[str] = []
    for param in entry.get("parameters", []):
        schema = _type_to_json_schema(param.get("type", "string"))
        if param.get("description"):
            schema["description"] = param["description"]
        if "default" in param and param["default"] is not None:
            schema["default"] = param["default"]
        properties[param["name"]] = schema
        if param.get("required"):
            required.append(param["name"])
    return {
        "name": entry["name"],
        "description": entry.get("description", ""),
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": required,
        },
    }


def _fallback_tools() -> list[dict]:
    """Minimal built-in tool list, used only when tools.json is missing.

    Kept deliberately small: name, description and the required arguments
    of each of the 24 tools this server can dispatch.
    """
    def tool(name: str, description: str,
             props: dict | None = None, required: list | None = None) -> dict:
        return {
            "name": name,
            "description": description,
            "inputSchema": {
                "type": "object",
                "properties": props or {},
                "required": required or [],
            },
        }

    integer = {"type": "integer"}
    string = {"type": "string"}
    boolean = {"type": "boolean", "default": False}
    number = {"type": "number"}
    return [
        tool("mouse_move", "Move the mouse to absolute virtual-screen coordinates.",
             {"x": integer, "y": integer, "dry_run": boolean}, ["x", "y"]),
        tool("mouse_click", "Left-click, optionally at given coordinates.",
             {"x": integer, "y": integer, "dry_run": boolean}),
        tool("mouse_doubleclick", "Double left-click, optionally at given coordinates.",
             {"x": integer, "y": integer, "interval": number, "dry_run": boolean}),
        tool("mouse_rightclick", "Right-click, optionally at given coordinates.",
             {"x": integer, "y": integer, "dry_run": boolean}),
        tool("mouse_drag", "Drag from (x1, y1) to (x2, y2).",
             {"x1": integer, "y1": integer, "x2": integer, "y2": integer,
              "dry_run": boolean}, ["x1", "y1", "x2", "y2"]),
        tool("mouse_scroll", "Scroll the wheel; positive clicks scroll up.",
             {"clicks": integer, "x": integer, "y": integer, "dry_run": boolean},
             ["clicks"]),
        tool("mouse_position", "Read the current mouse coordinates."),
        tool("keyboard_api_write", "Write text directly into a window's Edit control (WM_SETTEXT).",
             {"keyword": string, "text": string,
              "append": boolean}, ["keyword", "text"]),
        tool("keyboard_write", "Write text with automatic clipboard fallback.",
             {"keyword": string, "text": string,
              "focus": {"type": "array", "items": {"type": "integer"}},
              "append": boolean}, ["keyword", "text"]),
        tool("keyboard_read", "Read the text of a window's Edit control.",
             {"keyword": string}, ["keyword"]),
        tool("chat_send_message", "Send a chat message in one call: resolve + activate + type + read-back verify + click Send + verify sent. Returns per-step timings_ms and total_ms.",
             {"window": string, "text": string,
              "profile": string, "send_button": {"type": "array", "items": {"type": "integer"}},
              "send_element_name": string, "send_via_enter": boolean,
              "verify_box": string, "append": boolean},
             ["window", "text"]),
        tool("keyboard_hotkey", "Send a keyboard shortcut or special key (e.g. ['ctrl', 'l'] or ['enter']).",
             {"keys": {"type": "array", "items": {"type": "string"}},
              "window": string, "dry_run": boolean}, ["keys"]),
        tool("ui_window", "Enumerate top-level windows with visibility and rectangles.",
             {"keyword": string}),
        tool("ui_activate", "Restore and bring a target window to the front, verifying foreground ownership.",
             {"keyword": string, "timeout": number}, ["keyword"]),
        tool("ui_highlight", "Detect the highlighted row of a list in a screenshot.",
             {"image": string, "box": string, "color": string,
              "threshold": integer}, ["image", "box"]),
        tool("ui_check", "Verify that expected content has appeared in a screenshot region before sending.",
             {"image": string, "box": string, "mode": string, "color": string,
              "threshold": number}, ["image", "box"]),
        tool("ui_wait", "Wait until a screen region changes persistently (anti-flicker).",
             {"box": string, "timeout": number, "interval": number,
              "min_changed": integer}, ["box"]),
        tool("ui_snapshot", "Capture a Windows UIA element snapshot (with optional browser_dom filter and numbered Set-of-Mark screenshot).",
             {"window": string, "browser_dom": boolean,
              "max_depth": integer, "max_elements": integer,
              "annotate": string}),
        tool("ui_click_element", "Discover-then-act UIA click with Pre-Action Perception Guard (foreground, enabled, drift check).",
             {"window": string, "element_id": integer, "name": string,
              "control_type": string, "exact": boolean, "browser_dom": boolean,
              "expected_rect": string, "max_drift_px": number,
              "dry_run": boolean}),
        tool("desktop_scan", "Read-only scan of a directory (top-level files only).",
             {"target": string,
              "ext": {"type": "array", "items": {"type": "string"}},
              "limit": integer}, ["target"]),
        tool("desktop_screenshot", "Take a screenshot and save it to a file.",
             {"output": string, "region": string, "monitor": integer},
             ["output"]),
        tool("clipboard_get", "Read the clipboard text."),
        tool("clipboard_set", "Write text to the clipboard.",
             {"text": string}, ["text"]),
        tool("sysinfo", "Show a system resource overview."),
        tool("launcher_check", "Check whether a process is alive, by name or pid.",
             {"name": string, "pid": integer}),
    ]


def load_tools() -> list[dict]:
    """Load the MCP tool list from tools.json (lazy, cached).

    Only entries flagged "mcp_exposed" are listed, because those are the
    tools this server can actually dispatch. Falls back to the built-in
    list when tools.json is missing or unreadable.
    """
    global _TOOLS_CACHE
    if _TOOLS_CACHE is not None:
        return _TOOLS_CACHE
    try:
        path = os.path.join(_repo_root(), "tools.json")
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        tools = [
            _tool_to_mcp_schema(entry)
            for entry in data.get("tools", [])
            if entry.get("mcp_exposed")
        ]
        if not tools:
            raise ValueError("tools.json contains no mcp_exposed tools")
        _TOOLS_CACHE = tools
    except Exception:
        _TOOLS_CACHE = _fallback_tools()
    return _TOOLS_CACHE


# Alias for callers / tests expecting list_tools().
list_tools = load_tools


def _import(module_name: str):
    """Import a sibling module lazily (inside a handler only)."""
    _ensure_repo_on_path()
    return importlib.import_module(module_name)


def _error(message: str) -> dict:
    return {"ok": False, "error": message}


def _require(args: dict, name: str):
    """Fetch a required argument or raise a clear ValueError."""
    if name not in args or args[name] is None:
        raise ValueError(f"missing required argument: {name}")
    return args[name]


def _as_bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    return bool(value)


# ---------------------------------------------------------------------------
# Tool handlers. Each takes the arguments dict and returns a result dict
# with an "ok" boolean. Imports happen here, never at module level.
# ---------------------------------------------------------------------------
def _mouse_result(result: dict) -> dict:
    """Wrap a mouse_controller result (which has no 'ok') in {ok, ...}.

    'landed' is the success signal for real moves: when the mouse did
    not end up within 2px of the target, the call ran but did not
    achieve its goal. Under dry_run no movement happens, so a preview
    always succeeds (ok=True) even when the current cursor is elsewhere.
    """
    dry_run = bool(result.get("dry_run", False))
    landed = result.get("landed", True)
    ok = True if dry_run else bool(landed)
    wrapped = {"ok": ok}
    wrapped.update(result)
    if not ok:
        wrapped["error"] = (
            "mouse did not land within 2px of the target "
            f"(error_px={result.get('error_px')})"
        )
    return wrapped


def handle_mouse_move(args: dict) -> dict:
    x = int(_require(args, "x"))
    y = int(_require(args, "y"))
    dry_run = _as_bool(args.get("dry_run"))
    mc = _import("mouse_controller")
    return _mouse_result(mc.move(x, y, dry_run))


def handle_mouse_click(args: dict) -> dict:
    mc = _import("mouse_controller")
    x = args.get("x")
    y = args.get("y")
    return _mouse_result(mc.click(
        None if x is None else int(x), None if y is None else int(y),
        _as_bool(args.get("dry_run"))))


def handle_mouse_doubleclick(args: dict) -> dict:
    mc = _import("mouse_controller")
    x = args.get("x")
    y = args.get("y")
    interval = args.get("interval")
    kwargs = {"dry_run": _as_bool(args.get("dry_run"))}
    if interval is not None:
        kwargs["interval"] = float(interval)
    return _mouse_result(mc.doubleclick(
        None if x is None else int(x), None if y is None else int(y),
        **kwargs))


def handle_mouse_rightclick(args: dict) -> dict:
    mc = _import("mouse_controller")
    x = args.get("x")
    y = args.get("y")
    return _mouse_result(mc.rightclick(
        None if x is None else int(x), None if y is None else int(y),
        _as_bool(args.get("dry_run"))))


def handle_mouse_drag(args: dict) -> dict:
    x1 = int(_require(args, "x1"))
    y1 = int(_require(args, "y1"))
    x2 = int(_require(args, "x2"))
    y2 = int(_require(args, "y2"))
    dry_run = _as_bool(args.get("dry_run"))
    mc = _import("mouse_controller")
    return _mouse_result(mc.drag(x1, y1, x2, y2, dry_run))


def handle_mouse_scroll(args: dict) -> dict:
    clicks = int(_require(args, "clicks"))
    x = args.get("x")
    y = args.get("y")
    dry_run = _as_bool(args.get("dry_run"))
    mc = _import("mouse_controller")
    return _mouse_result(mc.scroll(
        clicks,
        None if x is None else int(x), None if y is None else int(y),
        dry_run))


def handle_mouse_position(args: dict) -> dict:
    mc = _import("mouse_controller")
    result = mc.position()
    return {"ok": True, "x": result["x"], "y": result["y"]}


def handle_keyboard_api_write(args: dict) -> dict:
    keyword = str(_require(args, "keyword"))
    text = str(_require(args, "text"))
    append = _as_bool(args.get("append"))
    ki = _import("keyboard_input")
    result = ki.api_write(keyword, text, append=append)
    if not isinstance(result, dict):
        return _error(f"api_write returned an unexpected value: {result!r}")
    return result


def handle_keyboard_write(args: dict) -> dict:
    keyword = str(_require(args, "keyword"))
    text = str(_require(args, "text"))
    append = _as_bool(args.get("append"))
    focus = args.get("focus", args.get("focus_point"))
    focus_point = None
    if focus is not None:
        if not isinstance(focus, (list, tuple)) or len(focus) != 2:
            raise ValueError("focus must be a [x, y] pair of integers")
        focus_point = (int(focus[0]), int(focus[1]))
    ki = _import("keyboard_input")
    result = ki.write_text(keyword, text, focus_point, append=append)
    if not isinstance(result, dict):
        return _error(f"write_text returned an unexpected value: {result!r}")
    return result


def handle_keyboard_read(args: dict) -> dict:
    keyword = str(_require(args, "keyword"))
    ki = _import("keyboard_input")
    result = ki.read_text(keyword)
    if result is None:
        return _error(f"window or Edit control not found: {keyword}")
    if not isinstance(result, dict):
        return _error(f"read_text returned an unexpected value: {result!r}")
    return {"ok": True, **result}


def handle_keyboard_hotkey(args: dict) -> dict:
    keys = _require(args, "keys")
    if isinstance(keys, str):
        keys = [k.strip() for k in keys.replace("+", " ").split() if k.strip()]
    if not isinstance(keys, list) or not keys:
        raise ValueError("keys must be a non-empty array of key names")
    window = args.get("window")
    dry_run = _as_bool(args.get("dry_run"))
    ki = _import("keyboard_input")
    result = ki.hotkey(
        [str(k) for k in keys],
        keyword=str(window) if window is not None else None,
        dry_run=dry_run,
    )
    if not isinstance(result, dict):
        return _error(f"hotkey returned an unexpected value: {result!r}")
    return result


def _cached_resolve_window(keyword: str):
    """Resolve *keyword* to (hwnd, error), via the resident cache.

    The cache (resident_cache.py, TTL 30 s by default) only lives in
    this long-lived server process. A cached handle is returned as-is;
    the caller still verifies it (foreground ownership on activate).
    A failed lookup invalidates the cached entry so the next call
    re-resolves instead of retrying a dead handle.
    """
    try:
        rc = _import("resident_cache")
        cfg = _import("config")
        ttl = float((cfg.get_config().get("cache") or {}).get("ttl_s", 30.0))
        cache = rc.get_default_cache(ttl_s=ttl)
    except Exception:  # noqa: BLE001 - no cache: resolve directly
        cache = None
    ki = _import("keyboard_input")
    if cache is not None:
        hwnd = cache.lookup_window(keyword)
        if hwnd is not None:
            return int(hwnd), None
    hwnd, err = ki.resolve_window(keyword)
    if err is not None or hwnd is None:
        if cache is not None:
            cache.invalidate_window(keyword)
        return None, err
    if cache is not None:
        try:
            title = ki._window_title(hwnd)
        except Exception:  # noqa: BLE001
            title = None
        cache.cache_window(keyword, int(hwnd), title=title)
    return int(hwnd), None


def handle_ui_window(args: dict) -> dict:
    ud = _import("ui_detect")
    keyword = args.get("keyword")
    found = ud.windows(keyword if keyword is None else str(keyword))
    return {"ok": True, "windows": found, "count": len(found)}


def handle_ui_activate(args: dict) -> dict:
    keyword = str(_require(args, "keyword"))
    timeout = args.get("timeout")
    poll_interval = args.get("poll_interval")
    ki = _import("keyboard_input")
    ud = _import("ui_detect")
    hwnd, err = _cached_resolve_window(keyword)
    if err is not None or hwnd is None:
        return {"ok": False, **(err or {"error": f"window not found: {keyword}"})}
    try:
        cfg = _import("config")
        title = ki._window_title(hwnd) or keyword
        allowed, reason = cfg.check_allowed_app(title)
        if not allowed:
            return {"ok": False, "error": reason}
    except Exception:  # noqa: BLE001
        pass
    kwargs = {}
    if timeout is not None:
        kwargs["timeout"] = float(timeout)
    if poll_interval is not None:
        kwargs["poll_interval"] = float(poll_interval)
    result = ud.activate(hwnd, **kwargs)
    if not isinstance(result, dict):
        return _error(f"activate returned an unexpected value: {result!r}")
    return result


def handle_ui_highlight(args: dict) -> dict:
    image_path = str(_require(args, "image"))
    box = str(_require(args, "box"))
    color_name = args.get("color")
    threshold = args.get("threshold")
    if threshold is not None:
        threshold = int(threshold)
    ud = _import("ui_detect")
    color = None
    if color_name is not None:
        colors = getattr(ud, "COLORS", {})
        if str(color_name) not in colors:
            raise ValueError(
                f"unknown color: {color_name}, expected one of "
                f"{sorted(colors)}")
        color = colors[str(color_name)]
    kwargs: dict = {}
    if color is not None:
        kwargs["color"] = color
    if threshold is not None:
        kwargs["threshold"] = threshold
    try:
        from PIL import Image
    except ImportError:
        return _error("Pillow is not installed, cannot load the image")
    try:
        image = Image.open(image_path)
    except (OSError, ValueError) as exc:
        return _error(f"cannot open image {image_path!r}: {exc}")
    try:
        result = ud.highlight_row(image, box, **kwargs)
    finally:
        try:
            image.close()
        except Exception:
            pass
    if not isinstance(result, dict):
        return _error(f"highlight_row returned an unexpected value: {result!r}")
    return {"ok": True, **result}


def handle_ui_check(args: dict) -> dict:
    image_path = str(_require(args, "image"))
    box = str(_require(args, "box"))
    mode = str(args.get("mode") or "content")
    color_name = args.get("color")
    threshold = args.get("threshold")
    if threshold is not None:
        threshold = float(threshold)
    ud = _import("ui_detect")
    color = None
    if color_name is not None:
        cname = str(color_name)
        if cname == "content":
            mode = "content"
            color = None
        else:
            colors = getattr(ud, "COLORS", {})
            if cname not in colors:
                raise ValueError(
                    f"unknown color: {color_name}, expected one of "
                    f"{sorted(colors) + ['content']}")
            color = colors[cname]
            mode = "emoji"
    elif mode not in ("content", "emoji"):
        raise ValueError(f"unknown mode: {mode}, expected 'content' or 'emoji'")
    try:
        from PIL import Image
    except ImportError:
        return _error("Pillow is not installed, cannot load the image")
    try:
        image = Image.open(image_path)
    except (OSError, ValueError) as exc:
        return _error(f"cannot open image {image_path!r}: {exc}")
    try:
        result = ud.verify_region(
            image, box, color=color, threshold=threshold, mode=mode)
    finally:
        try:
            image.close()
        except Exception:
            pass
    if not isinstance(result, dict):
        return _error(f"verify_region returned an unexpected value: {result!r}")
    return {"ok": True, **result}


def handle_ui_wait(args: dict) -> dict:
    box = str(_require(args, "box"))
    timeout = float(args.get("timeout", 6.0))
    interval = float(args.get("interval", 0.5))
    min_changed = args.get("min_changed")
    if min_changed is not None:
        min_changed = int(min_changed)
    ud = _import("ui_detect")
    result = ud.wait_for_change(
        box, timeout=timeout, interval=interval, min_changed=min_changed
    )
    if not isinstance(result, dict):
        return _error(f"wait_for_change returned an unexpected value: {result!r}")
    if "error" in result:
        return {"ok": False, **result}
    return {"ok": True, **result}


def handle_ui_snapshot(args: dict) -> dict:
    uia = _import("uia_inspector")
    window = args.get("window")
    annotate = args.get("annotate")
    return uia.snapshot(
        str(window) if window is not None else None,
        browser_dom=_as_bool(args.get("browser_dom")),
        max_depth=int(args.get("max_depth", uia.DEFAULT_MAX_DEPTH)),
        max_elements=int(args.get("max_elements", uia.DEFAULT_MAX_ELEMENTS)),
        annotate=str(annotate) if annotate is not None else None,
    )


def handle_ui_click_element(args: dict) -> dict:
    uia = _import("uia_inspector")
    window = args.get("window")
    eid = args.get("element_id")
    name = args.get("name")
    ctype = args.get("control_type")
    exp_rect = args.get("expected_rect")
    return uia.click_element(
        str(window) if window is not None else None,
        element_id=int(eid) if eid is not None else None,
        name=str(name) if name is not None else None,
        control_type=str(ctype) if ctype is not None else None,
        exact=_as_bool(args.get("exact")),
        browser_dom=_as_bool(args.get("browser_dom")),
        expected_rect=exp_rect,
        max_drift_px=float(args.get("max_drift_px", uia.DEFAULT_MAX_DRIFT_PX)),
        dry_run=_as_bool(args.get("dry_run")),
    )


def handle_desktop_scan(args: dict) -> dict:
    target = str(_require(args, "target"))
    exts = args.get("ext", args.get("exts"))
    limit = args.get("limit")
    if limit is not None:
        limit = int(limit)
    da = _import("desktop_automation")
    result = da.scan_directory(
        target,
        list(exts) if exts is not None else None,
        limit if limit is not None else 500)
    if not isinstance(result, dict):
        return _error(f"scan_directory returned an unexpected value: {result!r}")
    if "error" in result:
        return {"ok": False, "error": result["error"]}
    return {"ok": True, **result}


def handle_desktop_screenshot(args: dict) -> dict:
    output = str(_require(args, "output"))
    monitor = args.get("monitor")
    if monitor is not None:
        monitor = int(monitor)
    da = _import("desktop_automation")
    path = da.take_screenshot(output, args.get("region"), monitor)
    return {"ok": True, "path": path, "output": path}


def handle_clipboard_get(args: dict) -> dict:
    da = _import("desktop_automation")
    result = da.clip_get()
    if not isinstance(result, dict):
        return _error(f"clip_get returned an unexpected value: {result!r}")
    return result


def handle_clipboard_set(args: dict) -> dict:
    text = str(_require(args, "text"))
    da = _import("desktop_automation")
    result = da.clip_set(text)
    if not isinstance(result, dict):
        return _error(f"clip_set returned an unexpected value: {result!r}")
    return result


def handle_sysinfo(args: dict) -> dict:
    da = _import("desktop_automation")
    result = da.system_info()
    if not isinstance(result, dict):
        return _error(f"system_info returned an unexpected value: {result!r}")
    return {"ok": True, **result}


def handle_chat_send_message(args: dict) -> dict:
    """One-call composite chat send (see send_message.py)."""
    window = str(_require(args, "window"))
    text = str(_require(args, "text"))
    send_button = args.get("send_button")
    if send_button is not None:
        if not isinstance(send_button, (list, tuple)) or len(send_button) != 2:
            raise ValueError("send_button must be an [x, y] pair of integers")
        send_button = (int(send_button[0]), int(send_button[1]))
    sm = _import("send_message")
    result = sm.send_message(
        window, text,
        profile=args.get("profile"),
        send_button=send_button,
        send_element_name=args.get("send_element_name", "Send"),
        send_via_enter=_as_bool(args.get("send_via_enter")),
        verify_box=args.get("verify_box"),
        append=_as_bool(args.get("append")),
    )
    if not isinstance(result, dict):
        return _error(f"send_message returned an unexpected value: {result!r}")
    return result


def handle_wechat_send(args: dict) -> dict:
    """One-call WeChat PC contact search + send (see wechat_send.py)."""
    contact = str(_require(args, "contact"))
    text = str(_require(args, "text"))
    ws = _import("wechat_send")
    result = ws.wechat_send(
        contact, text,
        window=str(args.get("window") or "微信"),
        profile=args.get("profile"),
        send_via_enter=_as_bool(args.get("send_via_enter")),
        clear_existing_input=True if "clear_existing_input" not in args else _as_bool(args.get("clear_existing_input")),
        dry_run=_as_bool(args.get("dry_run")),
    )
    if not isinstance(result, dict):
        return _error(f"wechat_send returned an unexpected value: {result!r}")
    return result


def handle_launcher_check(args: dict) -> dict:
    dl = _import("detached_launcher")
    name = args.get("name")
    pid = args.get("pid")
    result = dl.check(
        str(name) if name is not None else None,
        int(pid) if pid is not None else None)
    if not isinstance(result, dict):
        return _error(f"check returned an unexpected value: {result!r}")
    return result


_HANDLERS = {
    "mouse_move": handle_mouse_move,
    "mouse_click": handle_mouse_click,
    "mouse_doubleclick": handle_mouse_doubleclick,
    "mouse_rightclick": handle_mouse_rightclick,
    "mouse_drag": handle_mouse_drag,
    "mouse_scroll": handle_mouse_scroll,
    "mouse_position": handle_mouse_position,
    "keyboard_api_write": handle_keyboard_api_write,
    "keyboard_write": handle_keyboard_write,
    "keyboard_read": handle_keyboard_read,
    "keyboard_hotkey": handle_keyboard_hotkey,
    "chat_send_message": handle_chat_send_message,
    "wechat_send": handle_wechat_send,
    "ui_window": handle_ui_window,
    "ui_activate": handle_ui_activate,
    "ui_highlight": handle_ui_highlight,
    "ui_check": handle_ui_check,
    "ui_wait": handle_ui_wait,
    "ui_snapshot": handle_ui_snapshot,
    "ui_click_element": handle_ui_click_element,
    "desktop_scan": handle_desktop_scan,
    "desktop_screenshot": handle_desktop_screenshot,
    "clipboard_get": handle_clipboard_get,
    "clipboard_set": handle_clipboard_set,
    "sysinfo": handle_sysinfo,
    "launcher_check": handle_launcher_check,
}


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 plumbing
# ---------------------------------------------------------------------------
def _send(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _handle_request(request: dict) -> dict | None:
    """Handle one parsed JSON-RPC request. Returns the response, or None
    for notifications (requests without an 'id')."""
    request_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}
    if not isinstance(params, dict):
        params = {}

    if request_id is None:
        # Notification (e.g. notifications/initialized): no response.
        return None

    def result(payload: dict) -> dict:
        return {"jsonrpc": "2.0", "id": request_id, "result": payload}

    def error(code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": code, "message": message}}

    if method == "initialize":
        return result({
            "protocolVersion": params.get("protocolVersion")
            or DEFAULT_PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
    if method == "ping":
        return result({})
    if method == "tools/list":
        return result({"tools": load_tools()})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return error(-32602, "tools/call arguments must be an object")
        handler = _HANDLERS.get(name) if isinstance(name, str) else None
        if handler is None:
            return error(-32602, f"unknown tool: {name!r}")
        started = time.monotonic()
        try:
            outcome = handler(arguments)
        except Exception as exc:  # noqa: BLE001 - never leak a traceback
            outcome = _error(f"{type(exc).__name__}: {exc}")
        duration_ms = (time.monotonic() - started) * 1000.0
        if not isinstance(outcome, dict):
            outcome = _error(f"handler returned an unexpected value: {outcome!r}")
        # Timing instrumentation: every MCP result carries how long the
        # handler took. Composite results already carry per-step
        # timings_ms; for the rest, total_ms is the handler wall time.
        if "timings_ms" not in outcome:
            outcome["timings_ms"] = {"total_ms": round(duration_ms, 1)}
        if "total_ms" not in outcome:
            outcome["total_ms"] = round(duration_ms, 1)
        try:
            cfg = _import("config")
            cfg.record_audit_event(name, arguments, outcome,
                                   duration_ms=duration_ms)
        except Exception:  # noqa: BLE001 - audit failure must never break tool call
            pass
        return result({
            "content": [{
                "type": "text",
                "text": json.dumps(outcome, ensure_ascii=False),
            }],
            "isError": not outcome.get("ok", False),
        })
    return error(-32601, f"method not found: {method}")


def main() -> None:
    """Read line-delimited JSON-RPC from stdin, write responses to stdout."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            _send({"jsonrpc": "2.0", "id": None,
                   "error": {"code": -32700, "message": "Parse error"}})
            continue
        if not isinstance(request, dict):
            _send({"jsonrpc": "2.0", "id": None,
                   "error": {"code": -32600,
                             "message": "Invalid Request: expected a JSON object"}})
            continue
        try:
            response = _handle_request(request)
        except Exception as exc:  # noqa: BLE001 - last-resort guard
            response = {"jsonrpc": "2.0", "id": request.get("id"),
                        "error": {"code": -32603,
                                  "message": f"Internal error: {type(exc).__name__}: {exc}"}}
        if response is not None:
            _send(response)


if __name__ == "__main__":
    main()
