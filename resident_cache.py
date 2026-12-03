"""Resident (in-process) cache for desktop-automation.

The long-lived MCP server resolves the same window, Edit control, DPI
scale and UIA element rectangle on almost every call. Re-resolving them
through Win32 enumeration on every call is the slowest part of a
multi-step flow, so this module caches those lookups in-process with a
short TTL (default 30 s, see ``cache.ttl_s`` in config.json).

Scope rules (important):

- The cache only helps a **long-lived process** — the MCP server. Each
  CLI invocation is a fresh process, so a CLI run never sees entries
  left by an earlier run; nothing is persisted to disk.
- An entry is invalidated when a lookup that used it fails, when the
  cached window title no longer matches the live title, or when the
  foreground window changes away from the cached window. Callers that
  detect any of those conditions must call :meth:`ResidentCache.invalidate`.
- The cache never changes *what* is done, only *how often* an expensive
  lookup repeats. Every cached handle is still verified by the action
  that uses it (foreground ownership on activate, read-back after a
  write, landing check after a mouse move).

Pure standard library, importable on Linux, macOS and Windows.
"""

from __future__ import annotations

import threading
import time

__all__ = [
    "DEFAULT_TTL_S",
    "ResidentCache",
    "clear_default_cache",
    "get_default_cache",
]

DEFAULT_TTL_S = 30.0


class ResidentCache:
    """Small TTL cache with explicit invalidation.

    Keys are plain strings (``"window:<keyword>"``,
    ``"edit:<hwnd>"``, ``"dpi:<hwnd>"``, ``"uia_rect:<key>"``). Values
    are stored with the monotonic time they were cached at plus an
    optional title used to detect that the window behind a handle has
    changed. All methods are thread-safe.
    """

    def __init__(self, ttl_s: float = DEFAULT_TTL_S,
                 time_fn=time.monotonic) -> None:
        self.ttl_s = float(ttl_s)
        self._time_fn = time_fn
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[object, float, str | None]] = {}

    # -- generic ------------------------------------------------------
    def get(self, key: str, title: str | None = None):
        """Return the cached value, or ``None`` on a miss / expiry.

        When *title* is given, a cached entry whose stored title
        differs is treated as stale (the window behind the handle
        changed) and dropped.
        """
        now = self._time_fn()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            value, cached_at, stored_title = entry
            if now - cached_at > self.ttl_s:
                del self._entries[key]
                return None
            if title is not None and stored_title is not None \
                    and stored_title != title:
                del self._entries[key]
                return None
            return value

    def set(self, key: str, value, title: str | None = None) -> None:
        """Cache *value* under *key*, optionally tagged with *title*."""
        with self._lock:
            self._entries[key] = (value, self._time_fn(), title)

    def invalidate(self, key: str | None = None) -> None:
        """Drop one entry, or the whole cache when *key* is None."""
        with self._lock:
            if key is None:
                self._entries.clear()
            else:
                self._entries.pop(key, None)

    def __len__(self) -> int:  # pragma: no cover - trivial
        with self._lock:
            return len(self._entries)

    # -- typed helpers --------------------------------------------------
    def lookup_window(self, keyword: str, title: str | None = None):
        """Cached window handle for *keyword*, or ``None``."""
        return self.get(f"window:{keyword}", title=title)

    def cache_window(self, keyword: str, hwnd: int,
                     title: str | None = None) -> None:
        self.set(f"window:{keyword}", int(hwnd), title=title)

    def invalidate_window(self, keyword: str) -> None:
        self.invalidate(f"window:{keyword}")

    def lookup_edit(self, hwnd: int):
        """Cached Edit-control handle for a parent window, or ``None``."""
        return self.get(f"edit:{int(hwnd)}")

    def cache_edit(self, hwnd: int, edit_hwnd: int) -> None:
        self.set(f"edit:{int(hwnd)}", int(edit_hwnd))

    def invalidate_edit(self, hwnd: int) -> None:
        self.invalidate(f"edit:{int(hwnd)}")

    def lookup_dpi(self, hwnd: int | None):
        return self.get(f"dpi:{hwnd}")

    def cache_dpi(self, hwnd: int | None, scale: float) -> None:
        self.set(f"dpi:{hwnd}", float(scale))

    def lookup_uia_rect(self, key: str):
        return self.get(f"uia_rect:{key}")

    def cache_uia_rect(self, key: str, rect) -> None:
        self.set(f"uia_rect:{key}", list(rect))


_DEFAULT_CACHE: ResidentCache | None = None
_DEFAULT_LOCK = threading.Lock()


def get_default_cache(ttl_s: float = DEFAULT_TTL_S) -> ResidentCache:
    """Return the process-wide cache (created on first use).

    The MCP server calls this once and reuses the result for the life
    of the process. CLI runs get a fresh empty cache per process, so
    caching is effectively a no-op there.
    """
    global _DEFAULT_CACHE
    if _DEFAULT_CACHE is None:
        with _DEFAULT_LOCK:
            if _DEFAULT_CACHE is None:
                _DEFAULT_CACHE = ResidentCache(ttl_s=ttl_s)
    return _DEFAULT_CACHE


def clear_default_cache() -> None:
    """Drop the process-wide cache (tests / process shutdown)."""
    global _DEFAULT_CACHE
    with _DEFAULT_LOCK:
        _DEFAULT_CACHE = None
