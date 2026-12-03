"""Configuration loading for desktop-automation.

Loads ``config.json`` next to this file when present, otherwise uses
built-in defaults. Loading never raises for a missing or malformed
file: it returns a copy of the defaults plus a ``warning`` field
describing the problem (``None`` when a config file loaded cleanly).

Pure standard library, importable on Linux, macOS and Windows.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

__all__ = [
    "DEFAULT_CONFIG",
    "DEFAULT_CONFIG_PATH",
    "clear_config_cache",
    "get_config",
    "load_config",
]

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.json"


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
        # DPI defaults (Windows only; ignored elsewhere).
        "dpi": {"default_scale": 1.0, "aware": True},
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
    if "dpi" in config and not isinstance(config["dpi"], dict):
        config["dpi"] = defaults["dpi"]
        problems.append("'dpi' must be an object; using default")
    return "; ".join(problems) if problems else None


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
