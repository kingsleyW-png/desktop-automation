---
name: desktop-automation
description: Use when operating a Windows desktop on the user's behalf — controlling the mouse (move, click, double-click, right-click, drag, scroll), typing text (API direct write, clipboard paste, simulated keystrokes), sending a chat message in one call (composite send with profiles and per-step timings), reading screen and mouse state, enumerating windows and reading control text, clipboard read/write, screenshots, read-only directory scans, system resource checks, safely moving files to the Recycle Bin, and launching GUI programs that must survive across commands. Load this skill when the user asks you to "operate my computer", "click this", "type this", "send this message", "automate this click", "type text for me", "organize these files", "check running processes", or any local desktop-automation task.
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
`mcp_server.py` (25-tool stdio MCP server), `send_message.py` (composite
one-call chat send with per-step timings), and `resident_cache.py`
(in-process TTL cache for the long-lived MCP server).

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
8. **Execute explicit instructions directly; skip redundant dry-runs.**
   When the user specifies an exact target and action (e.g., an exact
   contact name + message text) and a verified composite tool exists
   (`wechat_send`, `chat_send_message`), call it directly (`dry_run=false`)
   without prefacing it with `ui_window`, `dry_run=true`, or manual
   screenshots. Do not pause to second-guess an exact match based on
   circumstantial cues (empty local chat history, identical avatars, or
   prior conversation topic). Stop to ask only when the target is missing,
   ambiguous without an exact match, verification fails, or an unauthorized
   high-risk action is involved.

## Cross-app playbooks & continuous learning

Before operating a desktop application, check `references/apps/` for a
saved playbook and read [references/lessons.md](references/lessons.md) for
learned workflow rules.

- **Verified app playbooks**:
  - WeChat PC (微信): [references/apps/wechat.md](references/apps/wechat.md)
- **New app template**: [references/apps/_template.md](references/apps/_template.md)

Whenever you operate a new application, hit a UI quirk (e.g., self-drawn
Qt/Electron apps where `ui_snapshot` returns 0 elements), discover a faster
shortcut/tool path, or receive a user correction:

1. Create or update `references/apps/<app-slug>.md` using the template
   (window title/class, UI framework, fastest verified MCP call/shortcuts,
   reliable input method, and pitfalls).
2. Merge general workflow rules or user preferences into
   [references/lessons.md](references/lessons.md) without storing
   credentials, tokens, or personal data.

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

## Composite send & speed profiles (0.4.0)

Sending a chat message used to take 5–7 separate calls, each in its own
process, re-resolving the same window and input handles and paying a
full fixed sleep at every step. `send_message` does the whole flow in
**one process / one MCP call**:

```bash
.venv/Scripts/python desktop_automation.py send WeChat "hello" --profile fast
.venv/Scripts/python desktop_automation.py send WeChat "hello" --send-button 930 615 --verify-box 558,34,1454,682
```

MCP tool: `chat_send_message` (`window`, `text`, `profile`,
`send_button`, `send_element_name`, `send_via_enter`, `verify_box`,
`append`).

For **WeChat PC**, prefer the dedicated one-call **`wechat_send`** MCP tool
(CLI: `desktop_automation.py wechat-send <contact> <text> --profile fast`),
which handles activating WeChat, switching back to the Chat tab if needed,
searching and opening `<contact>` via `Ctrl+F`, clearing stale drafts,
pasting `<text>`, verifying non-empty input, clicking the programmatically
detected Send button, verifying chat-area delivery, and restoring the mouse
cursor — all in **one single MCP call** (supports `dry_run=true`).

Steps for generic `chat_send_message`: resolve window (resident-cached) → activate with
early-exit polling → resolve the input control **once** → type API-first
(`WM_SETTEXT`, clipboard paste only as fallback) → verify the input by
text read-back (`WM_GETTEXT`, never a screenshot) → click Send via a
drift-guarded UIA click where available, else a verified mouse click at
`--send-button`, else Enter when `--send-via-enter` is given → verify
the message was sent (input cleared, or chat-area change). A failed
read-back or a failed send verification aborts the flow instead of
sending blind; a drifting Send button is never clicked at stale
coordinates.

**Profiles** (`fast` / `balanced` / `safe`, per-call `--profile` or
`default_profile` in `config.json`; `balanced` is the default and
matches the previous behaviour):

| profile | wait timeout | activate timeout | poll interval | screenshot verification |
| --- | --- | --- | --- | --- |
| `fast` | 3 s | 1 s | 20 ms | skipped where a text read-back exists |
| `balanced` | 6 s | 2 s | 50 ms | skipped where a text read-back exists |
| `safe` | 6 s | 2 s | 50 ms | added when a `--verify-box` is supplied |

Timeouts are ceilings, not fixed waits: activation, clipboard checks
and change-waiting poll at 20–50 ms and return the moment the
condition holds. Mouse moves scale their transit time by distance
(short hops ≈ 0.05 s, long sweeps up to 0.2 s) while keeping the 2 px
landing check and retries. Every composite result — and every MCP
result — carries `timings_ms` per step and `total_ms`; the JSONL audit
log records `duration_ms` per call when auditing is enabled.

**Resident caching** (`resident_cache.py`, TTL 30 s by default, see
`cache` in `config.json`) applies only to the long-lived MCP server:
resolved window handles, Edit handles, DPI scales and UIA element
rects are cached in-process. Each CLI run is a fresh process, so
caching is a no-op there. A cached entry is dropped when a lookup that
used it fails, when the cached window title no longer matches, or when
the foreground changes; every cached handle is still verified by the
action that uses it.

**Verification preference**: text reads beat pixel checks. Input is
verified by `WM_GETTEXT` read-back and the send by the input clearing
(or chat-area text change). Screenshot verification (`ui_check` /
`verify_region`) is only a fallback when a window has no standard Edit
control (self-drawn Qt / Chromium / WeChat input) and no text
read-back exists — in the `safe` profile it is an extra check on top
of the read-back, never a replacement for it.

## Basic tools

```bash
.venv/Scripts/python desktop_automation.py scan <directory> [--ext .txt .log] [--limit 500]
.venv/Scripts/python desktop_automation.py send <window> <text> [--profile fast|balanced|safe] [--send-button X Y] [--send-via-enter]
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

### 0.4.0 — speed: composite send, resident caching, early-exit polling

- **Composite send (`send_message.py`, MCP `chat_send_message`, CLI
  `desktop_automation.py send`)**: one process / one MCP call does
  resolve → activate → type → read-back verify → click Send → verify
  sent, returning per-step `timings_ms` and `total_ms`. All previous
  granular tools are untouched and still work.
- **Profiles** (`fast` / `balanced` / `safe`, per-call parameter or
  `default_profile` in `config.json`): fast shortens timeouts (wait
  3 s, activate 1 s) and polls at 20 ms; safe adds screenshot
  verification when a `verify_box` is supplied. Balanced is the
  previous behaviour.
- **Early-exit polling**: activation, clipboard verification and
  change-waiting poll at 20–50 ms and return as soon as the condition
  holds; `ui_detect.wait_for_change` now samples every 0.2 s (was
  0.5 s). Timeouts are ceilings only — no safety verification was
  removed, only dead waiting time.
- **Distance-scaled mouse moves**: transit time scales with distance
  (short hops ≈ 0.05 s, capped at 0.2 s); the 2 px landing check and
  retries are unchanged.
- **Resident cache (`resident_cache.py`)**: the long-lived MCP server
  caches window handles, Edit handles, DPI scales and UIA rects for
  30 s (configurable via `cache.ttl_s`), invalidating on lookup
  failure or title/foreground change. CLI runs are fresh processes
  and do not share the cache.
- **Timing instrumentation**: every MCP result carries `timings_ms` /
  `total_ms`, and the audit log records `duration_ms` per call.
- **Text reads over pixel checks**: the composite verifies input by
  `WM_GETTEXT` and the send by the input clearing; screenshots are
  only a fallback where no text read-back exists.

### Precision patch (P0 fixes; details in each script's docstring):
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
