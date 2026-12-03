---
name: desktop-automation
description: Use when operating a Windows desktop on the user's behalf — controlling the mouse (move, click, double-click, right-click, drag, scroll), typing text (API direct write, clipboard paste, simulated keystrokes), reading screen and mouse state, enumerating windows and reading control text, clipboard read/write, screenshots, read-only directory scans, system resource checks, safely moving files to the Recycle Bin, and launching GUI programs that must survive across commands. Load this skill when the user asks you to "operate my computer", "click this", "type this", "automate this click", "type text for me", "organize these files", "check running processes", or any local desktop-automation task.
---

# Desktop Automation

## Overview

A safety-first set of Windows desktop-automation scripts, verified in a real
environment. It covers mouse control, keyboard text input, UI state
detection, read-only file scans, clipboard access, screenshots, system
information, safe deletion to the Recycle Bin, and launching GUI programs
that must stay alive across commands.

The scripts live flat in the repository root: `desktop_automation.py`
(unified entry point, `doctor`, and basic tools), `uia_inspector.py`
(Windows UIA semantic snapshot, browser DOM scoping, Set-of-Mark
annotation, and drift-guarded clicks), `mouse_controller.py` (mouse),
`keyboard_input.py` (keyboard input & safe hotkeys), `ui_detect.py`
(programmatic pixel & window detection), `detached_launcher.py`
(independent process launch and checks), `dpi_utils.py` (DPI /
multi-monitor helpers), `config.py` (allowlist & audit log), and
`mcp_server.py` (24-tool stdio MCP server).

## Setup

Requires Python >= 3.10. Dependencies: `pyautogui`, `pyperclip`, `Pillow`, `psutil`, `openpyxl`, `watchdog`, `requests`, `send2trash` (see `requirements.txt`).

Create an isolated virtual environment inside the project (no admin rights
needed, does not pollute the system Python):

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
```
Run every command with `.venv/Scripts/python`.

## Core rules (P0 — must follow)

1. **Click coordinates must come from programmatic data only.** Never use
   coordinates estimated from looking at a screenshot. Prefer Windows UIA
   snapshots (`uia_inspector.py snapshot` / `ui_snapshot`, with
   `--browser-dom` for web pages and `--annotate` for numbered Set-of-Mark
   verification) and drift-guarded clicks (`uia_inspector.py click`), or
   window rectangles / color-region segments from `ui_detect.py` (see
   [references/ui-detection.md](references/ui-detection.md)).
2. **Verify before sending.** Before any submit/send action, verify the
   preconditions: the correct conversation or window title, and that the
   input field actually contains the expected content. If verification
   fails, stop — do not send.
3. **Type API-first.** Prefer API direct write (`api`, `WM_SETTEXT`); it
   does not depend on window focus. If the target has no standard Edit
   control (self-drawn Qt / Chromium windows), fall back automatically to
   clipboard paste via `write` (see
   [references/keyboard.md](references/keyboard.md)).
4. **Simulated keystrokes (`keys`) are a last resort.** They go to
   whichever window currently has focus, which may be the wrong one. Use
   them only when key events themselves are required (shortcuts, games,
   controls that do not support `WM_SETTEXT`), and confirm focus first.
5. **A window existing does not mean it is visible.** A window minimized
   to the tray reports `IsWindowVisible=False`. Check visibility and
   rectangle with `ui_detect.py window <keyword>` first, then restore and
   bring it to the front — and re-check `active=True` before every click,
   because the host can steal the foreground at any time.
6. **Never enter credentials without explicit user approval.** Let the
   user complete 2FA / device verification themselves; never do it for them.
7. **Deleting is Recycle Bin only, confirmed, small batches.** See
   "Safety boundaries" below.

## Mouse

```bash
.venv/Scripts/python mouse_controller.py position
.venv/Scripts/python mouse_controller.py size
.venv/Scripts/python mouse_controller.py move 100 200 [--dry-run]
.venv/Scripts/python mouse_controller.py click [x] [y] [--dry-run]
.venv/Scripts/python mouse_controller.py doubleclick [x] [y] [--dry-run]
.venv/Scripts/python mouse_controller.py rightclick [x] [y] [--dry-run]
.venv/Scripts/python mouse_controller.py drag 100 200 300 400 [--dry-run]
.venv/Scripts/python mouse_controller.py scroll 5 [--dry-run]
```

Also available through the unified entry point: `desktop_automation.py mouse <command> [args]`.

Safety: moving the mouse to the top-left corner (0,0) triggers the
Failsafe and aborts immediately; `--dry-run` only previews; coordinates
are validated against the multi-monitor virtual screen and out-of-range
values are rejected; click coordinates must be given as a pair; after a
move the landing position is verified (within 2 px); scroll is limited
to -100…100.

Before a real mouse operation, record the original position with
`position` and restore it afterwards with `move`, so the user's desktop
is left undisturbed. Before clicking an application, bring its window to
the front via the Windows API so the click cannot land on another window.

## Keyboard input

```bash
.venv/Scripts/python keyboard_input.py list
.venv/Scripts/python keyboard_input.py window <keyword>
.venv/Scripts/python keyboard_input.py api <window keyword> <text>       # API direct write (preferred)
.venv/Scripts/python keyboard_input.py api-append <window keyword> <text>
.venv/Scripts/python keyboard_input.py write <window keyword> <text> [--focus X Y]  # auto fallback
.venv/Scripts/python keyboard_input.py read <window keyword>            # read control text (read-only)
.venv/Scripts/python keyboard_input.py paste <text>
.venv/Scripts/python keyboard_input.py keys <text> [--window <keyword>]
.venv/Scripts/python keyboard_input.py hotkey ctrl l --window Chrome [--dry-run]
```

Full rules — API-first ordering, self-drawn window fallback, Chromium
address-bar flow, multi-file dialog paths, clipboard save/restore, and
read-back verification — are in
[references/keyboard.md](references/keyboard.md). In short: `api` writes
with `WM_SETTEXT` and **replaces** the control's whole text (use
`api-append` to append); verify the result with `read` (`WM_GETTEXT`),
which is more reliable than a screenshot.

## UI detection & UIA grounding

```bash
.venv/Scripts/python uia_inspector.py snapshot --window Chrome --browser-dom --annotate shot_som.png
.venv/Scripts/python uia_inspector.py click --window Chrome --id 12 [--expected-rect x0,y0,x1,y1] [--dry-run]
.venv/Scripts/python ui_detect.py window <keyword>
.venv/Scripts/python ui_detect.py activate <keyword>
.venv/Scripts/python ui_detect.py highlight shot.png 630,34,870,680
.venv/Scripts/python ui_detect.py grid shot.png 660,110,1130,430 --color yellow
.venv/Scripts/python ui_detect.py check shot.png 878,524,1438,634
.venv/Scripts/python ui_detect.py wait 558,34,1454,682 --timeout 6
```

Boxes are absolute screen pixels `x0,y0,x1,y1`. The seven mandatory
rules (no screenshot-estimated clicks, reordered lists, popups as a
single atomic process, render lag, pre-send verification) are in
[references/ui-detection.md](references/ui-detection.md).

## Basic tools

```bash
.venv/Scripts/python desktop_automation.py scan <directory> [--ext .txt .log] [--limit 500]
.venv/Scripts/python desktop_automation.py screenshot <output path> [--region x,y,w,h] [--monitor 0]
.venv/Scripts/python desktop_automation.py clip-get
.venv/Scripts/python desktop_automation.py clip-set "text"
.venv/Scripts/python desktop_automation.py sysinfo
.venv/Scripts/python desktop_automation.py trash <files...> --yes [--allow-protected] [--dry-run]
```

`scan` is read-only and non-recursive (top-level files only); files whose
`stat` fails are listed under `skipped`. `trash` requires explicit
`--yes`, refuses directories and symlinks, moves at most 10 items per
batch to the Recycle Bin (never permanently deletes), and requires
`--allow-protected` for files under protected directories
(Desktop / Downloads / Documents / home). `--dry-run` only lists what
would be deleted.

## Launching GUI programs

A GUI program started from an ordinary command may be reclaimed when the
command ends. `DETACHED_PROCESS` was verified not to help; the working
mechanism is to host the process in the agent host's background task:

```bash
.venv/Scripts/python -c "import subprocess; p=subprocess.Popen(['notepad.exe']); p.wait()"
```

Check liveness read-only across commands:

```bash
.venv/Scripts/python detached_launcher.py check notepad.exe
.venv/Scripts/python detached_launcher.py check --pid 1234
```

## Safety boundaries

- Scans of personal directories (Desktop, Downloads, Documents, home)
  are read-only: no moving, renaming, or deleting.
- Deletion goes to the Recycle Bin, needs explicit confirmation, small
  batches (≤10), never recursive deletion of personal or system
  directories.
- Any deploy / release / publish operation needs the user's explicit
  agreement before running.
- Before a high-risk operation, warn in bold, list the affected files,
  and get confirmation first.
- Any submit/send action to an external application needs verifiable
  preconditions (correct conversation title, input-field content verified).

## Host notes

WorkBuddy-specific notes; the rules above apply on any host.

- Install with `install.ps1` (PowerShell), which copies the repo into
  `~/.workbuddy/skills/desktop-automation/` and creates a `.venv` there.
  Without `-Force` it refuses to overwrite an existing install; with
  `-Force` it backs the existing directory up first.
- GUI programs must be launched via the host's background-task mechanism
  (see "Launching GUI programs"); a plain command's child process is
  reclaimed when the command ends.
- The host may steal window focus, so re-verify the foreground window
  before every click (Core rule 5).

## Patch notes (2026-12-03)

Precision patch (P0 fixes; details in each script's docstring):
- **Trash is stricter**: `trash` refuses symlinks; files under protected
  directories (Desktop / Downloads / Documents / home) need
  `--allow-protected`; the resolved path is logged before deletion; new
  `--dry-run` lists what would be deleted without deleting.
- **Scan is sturdier**: files whose `stat` fails go to `skipped` instead
  of crashing the scan; extensions auto-gain a leading dot (`txt` and
  `.txt` are equivalent); new `--limit` (default 500); explicitly
  non-recursive (top-level files only).
- **Screenshot is stricter**: only png/jpg/bmp extensions are accepted;
  new `--region x,y,w,h` and `--monitor` (monitor index, best effort:
  bounds checking only).
- **System info fix**: `sysinfo` disk usage reads the drive containing
  the home directory instead of hard-coding `/`.
- **Clipboard**: `clip-get` / `clip-set` return a JSON error object when
  the clipboard is locked or empty, instead of raising an unhandled
  exception.
- **Mouse forwarding**: the unified entry point forwards to
  `mouse_controller.py` in the same directory via subprocess and passes
  its exit code through; mouse coordinates are validated against the
  multi-monitor virtual screen, click coordinates must be given as a
  pair, and the landing position is verified after a move.
- **UI detection**: `parse_box` rejects negative coordinates and
  inverted boxes; `highlight_row` takes the segment with the most
  matching pixels when there are several candidates; `grid_centers`
  drops outliers by median spacing (and works across DPI scales unless
  `--expected-pitch` is set).
- **Launcher correction**: `DETACHED_PROCESS` was proven by experiment
  not to keep a process alive across commands; the real mechanism is
  hosting by the agent host's background task. `launch` checks that the
  executable exists, returns a JSON error on launch failure, and polls
  for about 1 second to confirm the process is alive; `check` gained
  `--pid` for exact checks (returns pid / create_time / exe).
- **Installer**: `install.ps1` no longer deletes an existing target
  directory without `-Force`; with `-Force` it backs up first, then
  overwrites. It copies all documentation and scripts (including
  `dpi_utils.py`, `config.py`, `mcp_server.py`, and `references/`) and
  requires Python >= 3.10.

## Verification record

Verified 2026-12-03: coordinate queries, real moves with restore, clicks,
dry-run, bounds checks, unified-entry forwarding; closed loop — launch
Notepad → click the edit area → type → screenshot confirms the text;
GUI process survival across commands; keyboard input comparison —
simulated keys failed (empty text), clipboard paste succeeded, API direct
write succeeded and read back identically; web loop — launch Chrome →
click the address bar → paste a URL from the clipboard → Enter navigates
to example.com → click a page link to IANA Example Domains, both jumps
confirmed via window title and screenshot.

Also verified 2026-12-03 in two end-to-end messaging-app tests (see
[TEST_REPORT.md](TEST_REPORT.md)): recovering a tray-hidden window,
switching conversations, API write falling back to clipboard paste for a
self-drawn Qt window, emoji-grid detection (10×5, 44 px spacing),
input-field verification before sending, and the triple delivery check
(new message in the chat area + conversation-list preview updated +
input field cleared with no failure notice).
