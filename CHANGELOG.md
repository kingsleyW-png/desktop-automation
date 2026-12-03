# Changelog

All notable changes to this project are documented here. The format is
based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.4.0] - 2026-12-03

Speed release: the composite send, resident caching, early-exit
polling and per-step timings. No behaviour change to any existing
tool; `balanced` is the previous behaviour.

### Added

- **Composite send (`send_message.py`, MCP `chat_send_message`, CLI
  `desktop_automation.py send <window> <text>`)**: the whole chat-send
  flow in one process / one MCP call — resolve window, activate, resolve
  the input control once, type API-first with clipboard fallback, verify
  the input by `WM_GETTEXT` read-back, click Send via a drift-guarded
  UIA click (else verified mouse click at `--send-button`, else Enter
  with `--send-via-enter`), then verify the message was sent. A failed
  read-back or send verification aborts instead of sending blind.
- **`fast` / `balanced` / `safe` profiles** (per-call `--profile` /
  `profile` parameter, or `default_profile` in `config.json`): fast
  shortens timeouts (wait 3 s, activate 1 s) and polls at 20 ms; safe
  adds screenshot verification when a `verify_box` is supplied.
- **Resident cache (`resident_cache.py`)**: the long-lived MCP server
  caches window handles, Edit handles, DPI scales and UIA element
  rects in-process (TTL 30 s, `cache.ttl_s`), invalidating on lookup
  failure or window title / foreground change. CLI runs are fresh
  processes and do not share the cache.
- **Timing instrumentation**: every MCP result carries `timings_ms`
  per step and `total_ms`; the JSONL audit log records `duration_ms`
  per call.
- **New MCP tool**: `chat_send_message` (25 MCP tools, up from 24);
  `tools.json` also gains the CLI-only `send_message` entry.
- **Tests**: `tests/test_speed.py` covers the composite flow with
  mocked Windows dependencies, early-exit polling, profiles, the
  resident cache, distance-scaled mouse moves, MCP dispatch and the
  CLI on Linux.

### Changed

- **Early-exit polling**: window activation, clipboard verification
  and `wait_for_change` poll at 20–50 ms and return as soon as the
  condition holds (`wait_for_change` now samples every 0.2 s, was
  0.5 s); timeouts remain as ceilings. `ui_activate` gains a
  `poll_interval` parameter.
- **Distance-scaled mouse moves**: transit time scales with distance
  (short hops ≈ 0.05 s, capped at 0.2 s); the 2 px landing check and
  retries are unchanged. `move` results now include `duration`.
- **Verification preference**: the composite verifies input by text
  read-back and the send by the input clearing; screenshot
  verification is only a fallback where no text read-back exists
  (self-drawn controls), and in the `safe` profile it is an extra
  check on top of the read-back, never a replacement.
- Version bumped to 0.4.0 (`pyproject.toml`, `mcp_server.py`,
  `tools.json`).

## [0.3.0] - 2026-12-03

### Added

- **Windows UIA inspector & Set-of-Mark annotator (`uia_inspector.py`)**:
  - `snapshot`: OS-level semantic element discovery via optional
    `uiautomation` (Apache-2.0), with `--browser-dom` mode scoping into
    Chrome/Edge `RootWebArea` / `DocumentControl` without injecting browser
    scripts, and `--annotate` to render numbered Set-of-Mark bounding boxes
    onto screenshots via Pillow.
  - `click_element`: discover-then-act UIA click with a **Pre-Action
    Perception Guard** (verifies foreground window, enabled state,
    unambiguous target, and aborts with `drift_detected=true` if the live
    element centre drifted beyond `max_drift_px` from `expected_rect`).
- **Safe keyboard shortcuts (`keyboard_input.py hotkey`)**: sends combos
  or special keys (`ctrl+l`, `enter`, `esc`), blocks dangerous OS combos
  (`ctrl+alt+delete`, `win+l`), verifies foreground ownership when
  `--window` is specified, and supports `--dry-run`.
- **Enforced `allowed_apps` allowlist & JSONL audit log (`config.py`)**:
  - `check_allowed_app()` enforces `allowed_apps` across `uia_inspector`,
    `keyboard_input`, and `ui_activate` when configured.
  - `record_audit_event()` writes redacted JSONL audit logs when
    `audit.enabled` is true (automatically wired into MCP `tools/call`).
- **Expanded MCP server (`mcp_server.py` / `tools.json`)**: expanded from
  17 to **24 MCP tools**, adding `ui_snapshot`, `ui_click_element`,
  `ui_activate`, `ui_wait`, `keyboard_hotkey`, `mouse_doubleclick`, and
  `mouse_rightclick`.
- **`ui_detect.py activate`** CLI subcommand and optional dependency groups
  (`uia`, `fast-vision`) in `pyproject.toml`.

## [0.2.1] - 2026-12-03

### Fixed

- **MCP server**: `mouse_move` / `mouse_click` / `mouse_drag` / `mouse_scroll`
  under `dry_run=true` now return `ok=true` (`isError=false`) instead of
  falsely failing the 2px landing check; exposed `ui_check` (`verify_region`)
  as the 17th MCP tool so MCP clients can perform pre-send verification
  (Core Rule 2); added `list_tools` alias alongside `load_tools`.
- **Packaging & doctor**: added missing `config` module to
  `pyproject.toml` `[tool.setuptools] py-modules`; added `mcp_server.py`
  to `desktop_automation.py` `EXPECTED_SCRIPTS`; pretty-printed
  `tools.json` and `mcp.example.json`.
- **Protected directories (`trash`)**: resolved configured `protected_dirs`
  entries with `.resolve()` and narrowed `Path.home()` protection to direct
  top-level files inside the home directory (so nested temp/project folders
  under `C:\Users\<user>` are no longer falsely treated as protected, while
  `Desktop` / `Downloads` / `Documents` and custom dirs still protect their
  full subtrees).
- **`ui_detect.py`**: `atomic_flow` now calls
  `pool.shutdown(wait=False, cancel_futures=True)` on `FutureTimeoutError`
  so timed-out steps return immediately instead of blocking on thread exit;
  `grid_centers` makes `expected_pitch` optional (`None` by default,
  `--expected-pitch` on CLI) so regular grids work across DPI scales.
- **`keyboard_input.py`**: removed redundant recursion in
  `find_edit_candidates` (`EnumChildWindows` already traverses all
  descendants) and switched focus detection from thread-local `GetFocus()`
  to cross-process `GetGUIThreadInfo`; guarded `OpenClipboard`/`CloseClipboard`
  and prevented `_restore_clipboard` from wiping non-text clipboards;
  encoded `_send_unicode_text` as UTF-16LE code units (supporting Emoji
  surrogate pairs) with architecture-independent `c_size_t` `dwExtraInfo`;
  guarded `GetForegroundWindow() or 0`.
- **`dpi_utils.py`**: `ensure_dpi_awareness` now tries true Per-Monitor V2
  (`SetProcessDpiAwarenessContext(-4)`), checks `SetProcessDpiAwareness(2)`
  `HRESULT` return values, and falls back to `SetProcessDPIAware()`.
- **Docs & tests**: synced `-Force`, `SendMessageTimeoutW`, `highlight_row`,
  and `verify_region` docs; made `tests/test_precision.py` pass cleanly on
  Windows as well as Linux; added unit tests for `mcp_server.py`,
  `atomic_flow` timeout, high-DPI `grid_centers`, home-dir protection,
  clipboard preservation, and Emoji UTF-16LE encoding.

### Changed

- Generalized the skill for any user and any agent host. `SKILL.md` and
  `README.md` are rewritten fully in English; personal trigger phrases
  (including the original Chinese ones) are replaced with generic
  English triggers ("operate my computer", "click this", "type this").
- Personal login rules are replaced with a generic rule: never enter
  credentials without explicit user approval, and let the user complete
  2FA / device verification themselves.
- WorkBuddy-specific notes moved into a short "Host notes" section of
  `SKILL.md`; the main flow is now host-neutral.
- Long keyboard and UI-detection detail moved out of `SKILL.md` into
  `references/keyboard.md` and `references/ui-detection.md`.
- `README.md` now covers installation for WorkBuddy, Claude Code /
  Cursor, and generic pip use, plus migration notes.
- Added `CONTRIBUTING.md` and this changelog.

## [0.2.0] - 2026-12-03

Precision patch (P0 fixes). See the "Patch notes" section of `SKILL.md`
for the full list.

### Fixed

- `trash`: refuses symlinks; files under protected directories (Desktop /
  Downloads / Documents / home) need `--allow-protected`; resolved path
  logged before deletion; new `--dry-run` preview mode.
- `scan`: files whose `stat` fails are recorded under `skipped` instead
  of crashing the scan; extensions auto-gain a leading dot (`txt` and
  `.txt` are equivalent); new `--limit` (default 500); explicitly
  non-recursive (top-level files only).
- `screenshot`: only png/jpg/bmp extensions accepted; new
  `--region x,y,w,h` and `--monitor` (monitor index, best effort).
- `sysinfo`: disk usage now reads the drive containing the home
  directory instead of hard-coding `/`.
- Clipboard: `clip-get` / `clip-set` return a JSON error object when the
  clipboard is locked or empty, instead of raising an unhandled
  exception.
- Mouse: the unified entry point forwards to `mouse_controller.py` in
  the same directory via subprocess and passes its exit code through;
  coordinates validated against the multi-monitor virtual screen; click
  coordinates must be given as a pair; landing position verified after
  a move.
- UI detection: `parse_box` rejects negative coordinates and inverted
  boxes; `highlight_row` takes the longest segment when there are
  several candidates; `grid_centers` drops outliers by median spacing.
- Launcher: `DETACHED_PROCESS` proven by experiment not to keep a
  process alive across commands — the real mechanism is hosting by the
  agent host's background task. `launch` checks that the executable
  exists, returns a JSON error on launch failure, and polls for about 1
  second to confirm the process is alive; `check` gained `--pid` for
  exact checks (returns pid / create_time / exe).
- `install.ps1`: no longer deletes an existing target directory without
  `--force`; with `--force` it backs up first, then overwrites. Copies
  all documentation (`SKILL.md`, `README.md`, `TEST_REPORT.md`) and
  requires Python >= 3.10.

### Added

- `ui_detect.py`: window probing (hwnd / class / visibility /
  rectangle), foreground activation checks, colour-region detection,
  highlighted-row detection, grid-centre detection, input-field pixel
  verification, render-wait retries, and atomic UI flows.
- `keyboard_input.py`: `write_text()` automatic fallback (API failure →
  clipboard); `api_write` error objects gained a `fallback` field;
  `probe_window()` and the `window` subcommand.
- `tests/test_precision.py`: unit tests for the precision fixes;
  runnable on Linux (`python -m unittest discover -s tests`),
  Windows-only cases skip there.

### Verified

- Two end-to-end messaging-app tests (WeChat 4.x) on 2026-12-03, both
  delivered; see [TEST_REPORT.md](TEST_REPORT.md).

## [0.1.0] - 2026-12-03

Initial release.

### Added

- Mouse control (`mouse_controller.py`): move, click, double-click,
  right-click, drag, scroll, with Failsafe stop and `--dry-run`.
- Keyboard input (`keyboard_input.py`): API direct write, clipboard
  paste, simulated keystrokes, window listing, control-text reading.
- Basic tools (`desktop_automation.py`): read-only directory scan,
  screenshots, clipboard read/write, system info, safe deletion to the
  Recycle Bin.
- GUI process launcher (`detached_launcher.py`) with liveness checks.
- `SKILL.md`, `README.md`, `TEST_REPORT.md`, `install.ps1`,
  `requirements.txt`.
