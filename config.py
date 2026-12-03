"""Configuration loading for desktop-automation.

Loads ``config.json`` next to this file when present, otherwise uses
built-in defaults. Loading never raises for a missing or malformed
file: it returns a copy of the defaults plus a ``warning`` field
describing the problem (``None`` when a config file loaded cleanly).

Pure standard library, importable on Linux, macOS and Windows.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path

__all__ = [
    "DEFAULT_AUDIT_PATH",
    "DEFAULT_CONFIG",
    "DEFAULT_CONFIG_PATH",
    "check_allowed_app",
    "clear_config_cache",
    "get_config",
    "load_config",
    "record_audit_event",
    "resolve_profile",
]

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.json"
DEFAULT_AUDIT_PATH = Path.home() / ".desktop-automation" / "audit.jsonl"


def _default_protected_dirs() -> list[str]:
    home = Path.home()
    return [
        str(home / "Desktop"),
        str(home / "Downloads"),
        str(home / "Documents"),
        str(home),
    ]


def _defaults() -> dict:
    """Build the default config (home-dependent entries are computed)."""
    return {
        # Directories that trash refuses to delete outright, and whose
        # files need --allow-protected. See config.example.json.
        "protected_dirs": _default_protected_dirs(),
        # Actions that require an explicit confirmation flag (e.g. --yes).
        "require_confirm_actions": ["trash", "delete"],
        # Colour thresholds for ui_detect.py (WeChat green / emoji yellow).
        "colour_thresholds": {
            "wechat_green": {"r_max": 100, "g_min": 150, "b_max": 170},
            "emoji_yellow": {
                "r_min": 190,
                "g_min": 120,
                "g_max": 235,
                "b_max": 140,
                "r_gt_g": True,
            },
        },
        # verify_region: minimum proportion of non-background pixels
        # (fraction of the region area) that counts as content present.
        "verify_region": {"min_proportion": 0.005},
        # Trash safety limits.
        "trash": {"batch_limit": 10},
        # Allowlist of applications this tooling is intended to drive.
        # Empty means no allowlist is enforced.
        "allowed_apps": [],
        # Optional JSONL audit log for desktop actions (disabled by default).
        "audit": {"enabled": False, "path": None},
        # DPI defaults (Windows only; ignored elsewhere).
        "dpi": {"default_scale": 1.0, "aware": True},
        # Speed profiles for the composite send (send_message.py) and
        # other timed waits. "balanced" is the previous behaviour and
        # the default; "fast" shortens timeouts and polling intervals;
        # "safe" is balanced plus screenshot verification where a
        # verify_box is supplied. Profiles never change global
        # defaults: they are a per-call parameter, with
        # "default_profile" only selecting which one a bare call uses.
        "default_profile": "balanced",
        "profiles": {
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
        },
        # Resident in-process cache (MCP server only; each CLI run is a
        # fresh process, so caching is a no-op there). TTL in seconds.
        "cache": {"enabled": True, "ttl_s": 30.0},
        # No problem loading a config file.
        "warning": None,
    }


# A snapshot for callers that only need the (home-dependent) defaults
# without calling load_config(). Rebuilt per access via _defaults().
DEFAULT_CONFIG: dict = _defaults()


def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge *override* into a copy of *base*.

    Nested dicts are merged key by key; any other value replaces the
    default. Unknown top-level keys from the file are kept.
    """
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, dict)
        ):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _validate(config: dict) -> str | None:
    """Fix up (in place) any wrongly typed values; return a warning or None."""
    problems: list[str] = []
    defaults = _defaults()
    for key in ("protected_dirs", "require_confirm_actions", "allowed_apps"):
        if key in config and not isinstance(config[key], list):
            config[key] = defaults[key]
            problems.append(f"'{key}' must be a list; using default")
    if "colour_thresholds" in config and not isinstance(
        config["colour_thresholds"], dict
    ):
        config["colour_thresholds"] = defaults["colour_thresholds"]
        problems.append("'colour_thresholds' must be an object; using default")
    if "verify_region" in config:
        vr = config["verify_region"]
        if not isinstance(vr, dict) or not isinstance(
            vr.get("min_proportion"), (int, float)
        ):
            config["verify_region"] = defaults["verify_region"]
            problems.append(
                "'verify_region.min_proportion' must be a number; using default"
            )
    if "trash" in config:
        trash = config["trash"]
        if not isinstance(trash, dict) or not isinstance(
            trash.get("batch_limit"), int
        ):
            config["trash"] = defaults["trash"]
            problems.append("'trash.batch_limit' must be an integer; using default")
    if "audit" in config:
        audit = config["audit"]
        if (
            not isinstance(audit, dict)
            or not isinstance(audit.get("enabled", False), bool)
            or (audit.get("path") is not None and not isinstance(audit.get("path"), str))
        ):
            config["audit"] = defaults["audit"]
            problems.append("'audit' must be {enabled: bool, path: string|null}; using default")
    if "dpi" in config and not isinstance(config["dpi"], dict):
        config["dpi"] = defaults["dpi"]
        problems.append("'dpi' must be an object; using default")
    if "default_profile" in config:
        if config["default_profile"] not in ("fast", "balanced", "safe"):
            config["default_profile"] = defaults["default_profile"]
            problems.append(
                "'default_profile' must be fast|balanced|safe; using default"
            )
    if "profiles" in config:
        profiles = config["profiles"]
        if not isinstance(profiles, dict):
            config["profiles"] = defaults["profiles"]
            problems.append("'profiles' must be an object; using default")
        else:
            for name, prof in list(profiles.items()):
                if name not in defaults["profiles"] or not isinstance(prof, dict):
                    del profiles[name]
                    problems.append(f"unknown profile {name!r}; ignoring it")
                    continue
                base = defaults["profiles"][name]
                for key, value in list(prof.items()):
                    if key not in base:
                        del prof[key]
                        problems.append(
                            f"unknown key 'profiles.{name}.{key}'; ignoring it"
                        )
                    elif key == "verify_screenshot":
                        if not isinstance(value, bool):
                            prof[key] = base[key]
                            problems.append(
                                f"'profiles.{name}.verify_screenshot' must be a boolean; using default"
                            )
                    elif not isinstance(value, (int, float)) \
                            or isinstance(value, bool) or value < 0:
                        prof[key] = base[key]
                        problems.append(
                            f"'profiles.{name}.{key}' must be a non-negative number; using default"
                        )
    if "cache" in config:
        cache = config["cache"]
        if (
            not isinstance(cache, dict)
            or not isinstance(cache.get("enabled", True), bool)
            or not isinstance(cache.get("ttl_s", 30.0), (int, float))
            or cache.get("ttl_s", 30.0) < 0
        ):
            config["cache"] = defaults["cache"]
            problems.append("'cache' must be {enabled: bool, ttl_s: number>=0}; using default")
    return "; ".join(problems) if problems else None


def resolve_profile(name: str | None, config: dict | None = None) -> dict:
    """Return the merged timing profile for *name*.

    Starts from the built-in ``balanced`` values, overlays the named
    profile's defaults, then overlays any matching keys from
    ``config["profiles"][name]``. Raises ``ValueError`` for an unknown
    profile name. ``name=None`` (or empty) means the configured
    ``default_profile`` (``"balanced"`` when unset).
    """
    cfg = config if isinstance(config, dict) else get_config()
    if not name:
        name = str(cfg.get("default_profile") or "balanced")
    name = str(name).strip().lower()
    defaults = _defaults()["profiles"]
    if name not in defaults:
        raise ValueError(
            f"unknown profile: {name!r}, expected one of {sorted(defaults)}"
        )
    merged = dict(defaults["balanced"])
    merged.update(defaults[name])
    override = (cfg.get("profiles") or {}).get(name)
    if isinstance(override, dict):
        for key, value in override.items():
            if key in merged:
                merged[key] = value
    return merged


def load_config(path: str | Path | None = None) -> dict:
    """Load config from *path* (default: config.json next to this file).

    Returns a dict: defaults merged with the file's values when the
    file exists and parses, otherwise a copy of the defaults. The
    returned dict always carries a ``warning`` key: ``None`` on a
    clean load, otherwise a human-readable explanation.
    """
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    defaults = _defaults()
    if not config_path.exists():
        defaults["warning"] = f"config file not found: {config_path}; using defaults"
        return defaults
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        defaults["warning"] = (
            f"config file {config_path} could not be loaded ({exc}); using defaults"
        )
        return defaults
    if not isinstance(raw, dict):
        defaults["warning"] = (
            f"config file {config_path} must contain a JSON object; using defaults"
        )
        return defaults
    merged = _deep_merge(defaults, raw)
    validation_warning = _validate(merged)
    merged["warning"] = validation_warning
    return merged


_CACHED_CONFIG: dict | None = None


def get_config(path: str | Path | None = None) -> dict:
    """Return the cached config, loading it on first call.

    Passing *path* forces a (re)load from that path and refreshes the
    cache. Call :func:`clear_config_cache` to drop the cache.
    """
    global _CACHED_CONFIG
    if _CACHED_CONFIG is None or path is not None:
        _CACHED_CONFIG = load_config(path)
    return _CACHED_CONFIG


def clear_config_cache() -> None:
    """Drop the cached config so the next get_config() reloads it."""
    global _CACHED_CONFIG
    _CACHED_CONFIG = None


def check_allowed_app(
    window_title: str | None,
    config: dict | None = None,
) -> tuple[bool, str | None]:
    """Enforce ``allowed_apps`` allowlist when configured and non-empty.

    Returns ``(True, None)`` when no allowlist is configured or *window_title*
    matches at least one allowlisted substring (case-insensitive). Otherwise
    returns ``(False, reason)``.
    """
    cfg = config if isinstance(config, dict) else get_config()
    allowed = cfg.get("allowed_apps") or []
    if not isinstance(allowed, list) or not allowed:
        return True, None
    title = (window_title or "").strip()
    title_low = title.lower()
    for entry in allowed:
        token = str(entry).strip().lower()
        if token and token in title_low:
            return True, None
    return (
        False,
        f"window {title!r} is not in configured allowed_apps {allowed}",
    )


def _sanitise_audit_params(params: dict) -> dict:
    """Redact long text payloads before writing an audit record."""
    clean: dict = {}
    for k, v in (params or {}).items():
        if k in ("text", "password", "token") and isinstance(v, str):
            clean[k] = f"<redacted len={len(v)}>"
        else:
            clean[k] = v
    return clean


def record_audit_event(
    action: str,
    params: dict | None = None,
    result: dict | None = None,
    config: dict | None = None,
    duration_ms: float | None = None,
) -> bool:
    """Append one JSONL audit event when ``audit.enabled`` is True.

    Never raises: I/O errors return False so auditing cannot break
    desktop operations. When *duration_ms* is given (the MCP server
    passes the handler's wall time), it is recorded as
    ``duration_ms`` so slow calls are visible in the log.
    """
    cfg = config if isinstance(config, dict) else get_config()
    audit_cfg = cfg.get("audit") or {}
    if not isinstance(audit_cfg, dict) or not audit_cfg.get("enabled"):
        return False
    raw_path = audit_cfg.get("path")
    target = Path(raw_path).expanduser() if raw_path else DEFAULT_AUDIT_PATH
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "action": str(action),
        "params": _sanitise_audit_params(params or {}),
        "ok": bool((result or {}).get("ok", False)),
        "error": (result or {}).get("error"),
    }
    if duration_ms is not None:
        entry["duration_ms"] = round(float(duration_ms), 1)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False
