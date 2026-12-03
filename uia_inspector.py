"""Windows UI Automation (UIA) inspector & Set-of-Mark annotator.

Provides OS-level semantic UI grounding without injecting scripts into
browsers or relying on hard-coded per-app RGB thresholds:
- ``snapshot``: enumerates visible interactive UIA elements for the
  foreground or a named window, with optional ``browser_dom=True`` mode
  that scopes into a browser's ``RootWebArea`` / ``DocumentControl`` so
  web page controls are returned cleanly without browser chrome.
- ``annotate_elements``: draws numbered Set-of-Mark bounding boxes
  (``[1]``, ``[2]``, ...) onto a screenshot using Pillow so an agent can
  verify targets visually and reference them by ID.
- ``click_element``: discover-then-act click with a Pre-Action Perception
  Guard — re-verifies foreground ownership, element enabled state, and
  optional ``expected_rect`` drift tolerance before clicking.

Optional dependency: ``uiautomation`` (Apache-2.0, Windows only). When
missing or on Linux/macOS, pure helpers (``annotate_elements``,
``find_elements``, ``rect_drift_px``) still work and UIA entry points
return structured ``{"ok": False, "error": ...}`` dicts instead of
crashing on import.

Usage:
    python uia_inspector.py snapshot [--window KEYWORD] [--browser-dom] [--annotate out.png]
    python uia_inspector.py click [--window KEYWORD] (--id N | --name TEXT) [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageFont = None  # type: ignore[assignment]

try:
    from dpi_utils import ensure_dpi_awareness
except ImportError:
    def ensure_dpi_awareness() -> bool:
        return False

try:
    import uiautomation as auto  # type: ignore[import-not-found]
    HAS_UIA = True
except Exception:  # noqa: BLE001 - optional Windows-only dependency
    auto = None  # type: ignore[assignment]
    HAS_UIA = False

try:
    from config import check_allowed_app, record_audit_event
except ImportError:
    def check_allowed_app(title: str | None) -> tuple[bool, str | None]:
        return True, None

    def record_audit_event(*_args, **_kwargs) -> None:
        return None


try:
    ensure_dpi_awareness()
except Exception:  # noqa: BLE001
    pass

DEFAULT_MAX_DEPTH = 12
DEFAULT_MAX_ELEMENTS = 150
DEFAULT_MAX_DRIFT_PX = 20
ANNOTATE_SUFFIXES = {".png", ".jpg", ".bmp"}

# Standard Windows UIA control types that are typically user-interactive.
INTERACTIVE_CONTROL_TYPES = frozenset({
    "ButtonControl",
    "CheckBoxControl",
    "ComboBoxControl",
    "DataItemControl",
    "EditControl",
    "HyperlinkControl",
    "ListItemControl",
    "MenuItemControl",
    "RadioButtonControl",
    "SliderControl",
    "SpinnerControl",
    "SplitButtonControl",
    "TabItemControl",
    "TreeItemControl",
})

# High-contrast outline colours by broad control category.
_CATEGORY_COLORS = {
    "EditControl": (0, 122, 204),       # blue for inputs
    "ButtonControl": (220, 38, 38),     # red for buttons
    "HyperlinkControl": (147, 51, 234), # purple for links
    "TabItemControl": (217, 119, 6),    # amber for tabs
}
_DEFAULT_BOX_COLOR = (16, 150, 72)      # green for other interactive items


def rect_center(rect: list[int] | tuple[int, int, int, int]) -> list[int]:
    """Return integer [cx, cy] centre of an [x0, y0, x1, y1] rectangle."""
    x0, y0, x1, y1 = rect
    return [int((x0 + x1) // 2), int((y0 + y1) // 2)]


def rect_drift_px(
    expected_rect: list[int] | tuple[int, int, int, int],
    actual_rect: list[int] | tuple[int, int, int, int],
) -> float:
    """Euclidean distance in pixels between the centres of two rects."""
    ec = rect_center(expected_rect)
    ac = rect_center(actual_rect)
    return round(math.hypot(ec[0] - ac[0], ec[1] - ac[1]), 2)


def parse_rect(raw) -> list[int]:
    """Parse 'x0,y0,x1,y1' or a 4-item sequence into [x0, y0, x1, y1]."""
    if isinstance(raw, str):
        parts = [v.strip() for v in raw.split(",")]
    else:
        parts = list(raw)
    try:
        vals = [int(v) for v in parts]
    except (TypeError, ValueError):
        raise ValueError("rect must be 4 integers: x0,y0,x1,y1") from None
    if len(vals) != 4:
        raise ValueError("rect must be 4 integers: x0,y0,x1,y1")
    x0, y0, x1, y1 = vals
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"invalid rect (x1<=x0 or y1<=y0): {vals}")
    return vals


def find_elements(
    elements: list[dict],
    *,
    element_id: int | None = None,
    name: str | None = None,
    control_type: str | None = None,
    exact: bool = False,
) -> list[dict]:
    """Filter snapshot elements by ID, name, and/or control_type."""
    if element_id is not None:
        return [e for e in elements if e.get("id") == int(element_id)]
    out: list[dict] = []
    target_name = name.lower() if isinstance(name, str) else None
    target_type = control_type.lower() if isinstance(control_type, str) else None
    for elem in elements:
        if target_type:
            ct = str(elem.get("control_type") or "").lower()
            if ct != target_type and not ct.startswith(target_type):
                continue
        if target_name is not None:
            ename = str(elem.get("name") or "")
            if exact:
                if ename.lower() != target_name:
                    continue
            else:
                if target_name not in ename.lower():
                    continue
        out.append(elem)
    return out


def annotate_elements(
    image,
    elements: list[dict],
    output_path: str | Path,
) -> str:
    """Draw numbered Set-of-Mark bounding boxes onto *image* and save it.

    Returns the resolved output path. Raises ValueError for unsupported
    image suffixes or RuntimeError if Pillow is missing.
    """
    if Image is None or ImageDraw is None:
        raise RuntimeError("Pillow is not installed; cannot annotate screenshot")
    out = Path(output_path).expanduser().resolve()
    if out.suffix.lower() not in ANNOTATE_SUFFIXES:
        raise ValueError(
            f"unsupported annotation output suffix: {out.suffix or '(none)'}; "
            f"expected one of {', '.join(sorted(ANNOTATE_SUFFIXES))}"
        )
    canvas = image.convert("RGB").copy()
    w, h = canvas.size
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default() if ImageFont is not None else None

    for elem in elements:
        rect = elem.get("rect")
        eid = elem.get("id")
        if not rect or len(rect) != 4 or eid is None:
            continue
        x0 = max(0, min(w - 1, int(rect[0])))
        y0 = max(0, min(h - 1, int(rect[1])))
        x1 = max(0, min(w - 1, int(rect[2])))
        y1 = max(0, min(h - 1, int(rect[3])))
        if x1 <= x0 or y1 <= y0:
            continue
        color = _CATEGORY_COLORS.get(
            str(elem.get("control_type") or ""), _DEFAULT_BOX_COLOR
        )
        draw.rectangle([x0, y0, x1, y1], outline=color, width=2)
        label = str(eid)
        pad = 2
        tw = max(10, len(label) * 7)
        th = 12
        lx0 = x0
        ly0 = max(0, y0 - th - pad * 2)
        lx1 = min(w - 1, lx0 + tw + pad * 2)
        ly1 = min(h - 1, ly0 + th + pad * 2)
        draw.rectangle([lx0, ly0, lx1, ly1], fill=color)
        draw.text((lx0 + pad, ly0 + pad), label, fill=(255, 255, 255), font=font)

    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out))
    return str(out)


def _control_rect(ctrl) -> list[int] | None:
    """Safely read [left, top, right, bottom] from a UIA control."""
    try:
        r = ctrl.BoundingRectangle
        if r is None:
            return None
        left, top, right, bottom = int(r.left), int(r.top), int(r.right), int(r.bottom)
        if right <= left or bottom <= top:
            return None
        return [left, top, right, bottom]
    except Exception:  # noqa: BLE001
        return None


def _is_control_visible(ctrl, win_rect: list[int] | None) -> bool:
    try:
        if getattr(ctrl, "IsOffscreen", False):
            return False
    except Exception:  # noqa: BLE001
        pass
    rect = _control_rect(ctrl)
    if rect is None:
        return False
    if win_rect is not None:
        # Reject controls completely outside the target window rectangle.
        if rect[2] <= win_rect[0] or rect[0] >= win_rect[2]:
            return False
        if rect[3] <= win_rect[1] or rect[1] >= win_rect[3]:
            return False
    return True


def _find_browser_dom_root(root_ctrl, max_depth: int = 8):
    """Locate a browser's web-content DocumentControl (RootWebArea)."""
    queue: list[tuple[object, int]] = [(root_ctrl, 0)]
    fallback_doc = None
    while queue:
        ctrl, depth = queue.pop(0)
        if depth > max_depth:
            continue
        try:
            ctype = str(getattr(ctrl, "ControlTypeName", "") or "")
            aid = str(getattr(ctrl, "AutomationId", "") or "")
            cls = str(getattr(ctrl, "ClassName", "") or "")
        except Exception:  # noqa: BLE001
            continue
        if ctype == "DocumentControl":
            if aid == "RootWebArea" or "Chrome_RenderWidgetHostHWND" in cls:
                return ctrl
            if fallback_doc is None:
                fallback_doc = ctrl
        try:
            children = ctrl.GetChildren()
        except Exception:  # noqa: BLE001
            children = []
        for child in children:
            queue.append((child, depth + 1))
    return fallback_doc


def _collect_uia_elements(
    start_ctrl,
    win_rect: list[int] | None,
    max_depth: int,
    max_elements: int,
) -> tuple[list[dict], bool]:
    """Breadth-first walk of *start_ctrl*, returning (elements, truncated)."""
    elements: list[dict] = []
    truncated = False
    queue: list[tuple[object, int]] = [(start_ctrl, 0)]
    seen_keys: set[tuple[str, str, tuple[int, ...]]] = set()

    while queue:
        ctrl, depth = queue.pop(0)
        if depth > max_depth:
            continue
        try:
            ctype = str(getattr(ctrl, "ControlTypeName", "") or "")
            name = str(getattr(ctrl, "Name", "") or "").strip()
            aid = str(getattr(ctrl, "AutomationId", "") or "").strip()
            enabled = bool(getattr(ctrl, "IsEnabled", True))
            focused = bool(getattr(ctrl, "HasKeyboardFocus", False))
        except Exception:  # noqa: BLE001
            continue

        rect = _control_rect(ctrl)
        if (
            depth > 0
            and ctype in INTERACTIVE_CONTROL_TYPES
            and rect is not None
            and _is_control_visible(ctrl, win_rect)
        ):
            dedup_key = (ctype, name, tuple(rect))
            if dedup_key not in seen_keys:
                seen_keys.add(dedup_key)
                if len(elements) >= max_elements:
                    truncated = True
                    break
                elements.append({
                    "id": len(elements) + 1,
                    "name": name,
                    "control_type": ctype,
                    "automation_id": aid,
                    "rect": rect,
                    "center": rect_center(rect),
                    "enabled": enabled,
                    "focused": focused,
                })

        if depth < max_depth:
            try:
                children = ctrl.GetChildren()
            except Exception:  # noqa: BLE001
                children = []
            for child in children:
                queue.append((child, depth + 1))

    return elements, truncated


def _resolve_target_window(keyword: str | None):
    """Return (hwnd, win_info_dict, error_dict) using Win32 window helpers."""
    if sys.platform != "win32":
        return None, None, {"ok": False, "error": "Windows only: UIA is unavailable on this platform"}
    import keyboard_input as ki

    if keyword:
        hwnd, err = ki.resolve_window(keyword)
        if err is not None or hwnd is None:
            return None, None, {"ok": False, **(err or {"error": f"window not found: {keyword}"})}
        cands = [c for c in ki.list_window_candidates(keyword) if c["hwnd"] == hwnd]
        win_info = cands[0] if cands else {"hwnd": int(hwnd), "title": keyword, "class": "", "rect": None}
        return int(hwnd), win_info, None

    user32 = ki._require_user32()
    fg = int(user32.GetForegroundWindow() or 0)
    if not fg:
        return None, None, {"ok": False, "error": "no foreground window"}
    import ctypes
    from ctypes import wintypes

    n = user32.GetWindowTextLengthW(fg)
    buf = ctypes.create_unicode_buffer(n + 1)
    if n:
        user32.GetWindowTextW(fg, buf, n + 1)
    cls = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(fg, cls, 256)
    r = wintypes.RECT()
    user32.GetWindowRect(fg, ctypes.byref(r))
    win_info = {
        "hwnd": fg,
        "title": buf.value,
        "class": cls.value,
        "rect": [r.left, r.top, r.right, r.bottom],
    }
    return fg, win_info, None


def snapshot(
    keyword: str | None = None,
    *,
    browser_dom: bool = False,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_elements: int = DEFAULT_MAX_ELEMENTS,
    annotate: str | None = None,
) -> dict:
    """Capture a structured UIA element snapshot of a window (read-only).

    When *browser_dom* is True, narrows the walk to the browser's
    ``DocumentControl`` / ``RootWebArea`` so web page interactive controls
    are extracted cleanly without injecting any browser scripts.
    When *annotate* is given, saves a numbered Set-of-Mark screenshot.
    """
    if not HAS_UIA or auto is None:
        return {
            "ok": False,
            "error": "uiautomation is not installed (run: pip install uiautomation)",
        }
    hwnd, win_info, err = _resolve_target_window(keyword)
    if err is not None or hwnd is None:
        return err or {"ok": False, "error": "unable to resolve target window"}

    allowed, reason = check_allowed_app(win_info.get("title") if win_info else None)
    if not allowed:
        out = {"ok": False, "error": reason, "window": win_info}
        record_audit_event("ui_snapshot", {"keyword": keyword, "browser_dom": browser_dom}, out)
        return out

    try:
        ctrl = auto.ControlFromHandle(hwnd)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"UIA ControlFromHandle failed: {exc}", "window": win_info}
    if ctrl is None:
        return {"ok": False, "error": f"UIA returned no control for hwnd {hwnd}", "window": win_info}

    dom_found = False
    walk_root = ctrl
    if browser_dom:
        dom_ctrl = _find_browser_dom_root(ctrl)
        if dom_ctrl is not None:
            walk_root = dom_ctrl
            dom_found = True

    win_rect = win_info.get("rect") if isinstance(win_info, dict) else None
    elements, truncated = _collect_uia_elements(
        walk_root, win_rect, int(max_depth), int(max_elements)
    )

    annotated_path = None
    if annotate:
        try:
            import pyautogui
            shot = pyautogui.screenshot()
            annotated_path = annotate_elements(shot, elements, annotate)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": f"failed to annotate screenshot: {exc}",
                "window": win_info,
                "count": len(elements),
                "elements": elements,
            }

    out = {
        "ok": True,
        "window": win_info,
        "browser_dom": bool(browser_dom),
        "browser_dom_found": dom_found if browser_dom else None,
        "count": len(elements),
        "truncated": truncated,
        "elements": elements,
        "annotated_image": annotated_path,
    }
    record_audit_event(
        "ui_snapshot",
        {"keyword": keyword, "browser_dom": browser_dom, "annotate": annotate},
        {"ok": True, "count": len(elements), "window": (win_info or {}).get("title")},
    )
    return out


def click_element(
    keyword: str | None = None,
    *,
    element_id: int | None = None,
    name: str | None = None,
    control_type: str | None = None,
    exact: bool = False,
    browser_dom: bool = False,
    expected_rect: list[int] | tuple[int, int, int, int] | None = None,
    max_drift_px: float = DEFAULT_MAX_DRIFT_PX,
    dry_run: bool = False,
) -> dict:
    """Discover-then-act UIA click with a Pre-Action Perception Guard.

    1. Activates and verifies foreground ownership of the target window.
    2. Captures a fresh UIA snapshot to re-locate the target element.
    3. Refuses ambiguous matches, disabled controls, or elements whose
       centre drifted by more than *max_drift_px* from *expected_rect*.
    4. Clicks the live element centre via mouse_controller (with landing
       verification and optional dry_run preview).
    """
    if element_id is None and not name:
        return {"ok": False, "error": "click_element requires element_id or name"}

    if expected_rect is not None:
        expected_rect = parse_rect(expected_rect)

    hwnd, win_info, err = _resolve_target_window(keyword)
    if err is not None or hwnd is None:
        return err or {"ok": False, "error": "unable to resolve target window"}

    allowed, reason = check_allowed_app(win_info.get("title") if win_info else None)
    if not allowed:
        out = {"ok": False, "error": reason, "window": win_info}
        record_audit_event("ui_click_element", {"keyword": keyword, "name": name, "id": element_id}, out)
        return out

    if not dry_run:
        import ui_detect as ud
        act = ud.activate(hwnd)
        if not act.get("ok"):
            out = {
                "ok": False,
                "error": "failed to activate target window before clicking",
                "activate": act,
                "window": win_info,
            }
            record_audit_event("ui_click_element", {"keyword": keyword, "name": name, "id": element_id}, out)
            return out

    snap = snapshot(keyword, browser_dom=browser_dom)
    if not snap.get("ok"):
        return snap

    matches = find_elements(
        snap["elements"],
        element_id=element_id,
        name=name,
        control_type=control_type,
        exact=exact,
    )
    if not matches:
        out = {
            "ok": False,
            "error": "target element not found in live UIA snapshot",
            "window": snap.get("window"),
        }
        record_audit_event("ui_click_element", {"keyword": keyword, "name": name, "id": element_id}, out)
        return out
    if len(matches) > 1:
        out = {
            "ok": False,
            "error": "multiple elements matched; specify element_id, control_type, or exact=True",
            "candidates": matches[:10],
            "window": snap.get("window"),
        }
        record_audit_event("ui_click_element", {"keyword": keyword, "name": name, "id": element_id}, out)
        return out

    target = matches[0]
    if not target.get("enabled", True):
        out = {
            "ok": False,
            "error": "target element is disabled; refusing to click",
            "element": target,
            "window": snap.get("window"),
        }
        record_audit_event("ui_click_element", {"keyword": keyword, "name": name, "id": element_id}, out)
        return out

    drift = None
    if expected_rect is not None:
        drift = rect_drift_px(expected_rect, target["rect"])
        if drift > float(max_drift_px):
            out = {
                "ok": False,
                "error": (
                    f"perception guard aborted click: element centre drifted by "
                    f"{drift}px (limit {max_drift_px}px)"
                ),
                "drift_detected": True,
                "drift_px": drift,
                "expected_rect": list(expected_rect),
                "actual_rect": target["rect"],
                "element": target,
            }
            record_audit_event("ui_click_element", {"keyword": keyword, "name": name, "id": element_id}, out)
            return out

    import mouse_controller as mc

    cx, cy = target["center"]
    click_res = mc.click(cx, cy, dry_run=dry_run)
    ok = True if dry_run else bool(click_res.get("landed", False))
    out = {
        "ok": ok,
        "action": "ui_click_element",
        "dry_run": dry_run,
        "window": snap.get("window"),
        "element": target,
        "drift_px": drift,
        "click": click_res,
    }
    if not ok:
        out["error"] = f"click did not land within tolerance (error_px={click_res.get('error_px')})"
    record_audit_event(
        "ui_click_element",
        {"keyword": keyword, "name": name, "id": element_id, "dry_run": dry_run},
        {"ok": ok, "element": target.get("name"), "center": target.get("center")},
    )
    return out


def main() -> None:
    ensure_dpi_awareness()
    parser = argparse.ArgumentParser(
        description="Windows UIA inspector and Set-of-Mark annotator"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_snap = sub.add_parser("snapshot", help="Capture UIA element snapshot of a window")
    p_snap.add_argument("--window", default=None, help="Target window title keyword (default: foreground)")
    p_snap.add_argument("--browser-dom", action="store_true", help="Scope into browser RootWebArea web content")
    p_snap.add_argument("--max-depth", type=int, default=DEFAULT_MAX_DEPTH)
    p_snap.add_argument("--max-elements", type=int, default=DEFAULT_MAX_ELEMENTS)
    p_snap.add_argument("--annotate", default=None, help="Save numbered Set-of-Mark screenshot to this path")

    p_click = sub.add_parser("click", help="Click a UIA element with Pre-Action Perception Guard")
    p_click.add_argument("--window", default=None, help="Target window title keyword (default: foreground)")
    p_click.add_argument("--id", dest="element_id", type=int, default=None, help="Element ID from snapshot")
    p_click.add_argument("--name", default=None, help="Element name to match")
    p_click.add_argument("--control-type", default=None, help="Optional UIA control type filter")
    p_click.add_argument("--exact", action="store_true", help="Require exact element name match")
    p_click.add_argument("--browser-dom", action="store_true", help="Search inside browser RootWebArea")
    p_click.add_argument("--expected-rect", default=None, help='Expected rect "x0,y0,x1,y1" for drift guard')
    p_click.add_argument("--max-drift", type=float, default=DEFAULT_MAX_DRIFT_PX)
    p_click.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()
    if args.command == "snapshot":
        out = snapshot(
            args.window,
            browser_dom=args.browser_dom,
            max_depth=args.max_depth,
            max_elements=args.max_elements,
            annotate=args.annotate,
        )
    else:
        try:
            exp_rect = parse_rect(args.expected_rect) if args.expected_rect else None
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            sys.exit(2)
        out = click_element(
            args.window,
            element_id=args.element_id,
            name=args.name,
            control_type=args.control_type,
            exact=args.exact,
            browser_dom=args.browser_dom,
            expected_rect=exp_rect,
            max_drift_px=args.max_drift,
            dry_run=args.dry_run,
        )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if not out.get("ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
