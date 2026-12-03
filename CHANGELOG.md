# Changelog

All notable changes to this project are documented here. The format is
based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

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
