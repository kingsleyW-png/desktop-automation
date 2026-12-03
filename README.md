# desktop-automation

A safety-first Windows desktop-automation skill: mouse control, keyboard
input, UI state detection, file scanning, screenshots, and process
management for AI agents that operate a Windows desktop on the user's
behalf.

Works with any agent host that can load a skill (SKILL.md) and run Python
scripts — WorkBuddy, Claude Code, Cursor, or plain scripts. See
[SKILL.md](SKILL.md) for the agent-facing rules; this README is for the
human setting it up.

## Features

- **Mouse**: move, click, double-click, right-click, drag, scroll, with a
  Failsafe emergency stop (mouse to the top-left corner) and `--dry-run`
  preview. Coordinates are validated against the multi-monitor virtual
  screen and the landing position is verified after a move.
- **Keyboard**: API direct write (`WM_SETTEXT`, no focus needed),
  clipboard paste, and simulated keystrokes. Self-drawn controls
  (Qt / Chromium apps) fall back automatically to clipboard paste.
- **UI detection**: window visibility and rectangle probing, foreground
  checks, colour-region and highlighted-row detection, regular-grid
  centre detection, pre-send content verification, render-wait retries,
  and single-process atomic flows for temporary popups.
- **Tools**: window enumeration, control-text reading, read-only
  directory scan, screenshots (full screen, region, or monitor),
  clipboard read/write, system information, safe deletion to the
  Recycle Bin.
- **Processes**: launching GUI programs that must stay alive across
  commands, with a liveness check.
- **MCP server**: `mcp_server.py` exposes the same capabilities over the
  Model Context Protocol; the exact tool list is declared in
  `tools.json` (see also `mcp.example.json` for a sample configuration).

## Requirements

- Windows 10/11
- Python >= 3.10
- Dependencies in `requirements.txt`: `pyautogui`, `pyperclip`,
  `Pillow`, `psutil`, `openpyxl`, `watchdog`, `requests`, `send2trash`

## Install

### (a) WorkBuddy

In PowerShell, from the repository root:

```powershell
./install.ps1
```

This copies the skill into `~/.workbuddy/skills/desktop-automation/`
and creates a `.venv` there with the dependencies. Without `--force`
it refuses to overwrite an existing install; with `--force` it backs
the existing directory up first, then overwrites.

### (b) Claude Code / Cursor

Copy the repository into the host's skill directory, for example:

```bash
cp -r desktop-automation ~/.claude/skills/desktop-automation/
```

(Cursor uses its equivalent skill directory.) Then create a virtual
environment inside it and install the dependencies:

```bash
cd ~/.claude/skills/desktop-automation
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
```

Restart the host or reload skills, and the agent can load `SKILL.md`.

### (c) Generic pip install (scripts only, no agent host)

```bash
git clone https://github.com/kingsleyW-png/desktop-automation.git
cd desktop-automation
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
```

Then run the scripts directly, e.g.
`.venv/Scripts/python mouse_controller.py position`.

> The `.py` scripts live flat in the repository root, and `install.ps1`
> copies them flat into the install target, so the command paths in
> `SKILL.md` match the installed layout.

## Quick start

Once the skill is loaded, the agent drives the scripts for you. Examples
of what it can do:

```powershell
# Mouse
.venv/Scripts/python mouse_controller.py move 100 200
.venv/Scripts/python mouse_controller.py click 100 200

# UI detection (never click on coordinates estimated from a screenshot)
.venv/Scripts/python ui_detect.py window Notepad
.venv/Scripts/python ui_detect.py highlight shot.png 630,34,870,680
.venv/Scripts/python ui_detect.py grid shot.png 660,110,1130,430 --color yellow
.venv/Scripts/python ui_detect.py check shot.png 878,524,1438,634 --color yellow --threshold 15

# Typing (API direct write first; self-drawn controls fall back automatically)
.venv/Scripts/python keyboard_input.py api "Notepad" "text to type"
.venv/Scripts/python keyboard_input.py write "My App" "hello" --focus 1100 580
.venv/Scripts/python keyboard_input.py read "Notepad"

# Read-only scan, screenshot, system info
.venv/Scripts/python desktop_automation.py scan <directory>
.venv/Scripts/python desktop_automation.py screenshot <path>
.venv/Scripts/python desktop_automation.py sysinfo
```

For the full rules, see [SKILL.md](SKILL.md), and the detail pages
[references/keyboard.md](references/keyboard.md) and
[references/ui-detection.md](references/ui-detection.md).

## Safety rules

- Typing defaults to API direct write, which does not depend on window
  focus; self-drawn controls fall back to clipboard paste.
- Click coordinates always come from programmatic pixel / Win32 data —
  never from visually estimating a screenshot.
- Before any send / submit action, the agent must verify the window or
  conversation title and the input-field content; if verification fails
  it stops instead of sending.
- Scans of personal directories (Desktop / Downloads / Documents) are
  read-only: no moving or deleting.
- Deletion goes to the Recycle Bin, needs `--yes` confirmation, and is
  limited to 10 items per batch.
- Never enter credentials without the user's explicit approval; the user
  completes 2FA / device verification themselves.
- Deploy / release / publish operations need the user's confirmation
  first.

## Testing

Unit tests live in `tests/` (`tests/test_precision.py`) and run on Linux
as well as Windows — Windows-only cases are skipped there:

```bash
python -m unittest discover -s tests -v
```

See [TEST_REPORT.md](TEST_REPORT.md) for the 2026-12-03 end-to-end test
record: two messaging-app tests, seven classes of misrecognition found,
and the fixes they led to. See [CHANGELOG.md](CHANGELOG.md) for what
changed in each release.

## Migration notes

- **From 0.1.0**: the 0.2.0 precision patch tightened `trash`, `scan`,
  `screenshot`, `sysinfo`, clipboard handling, mouse forwarding, UI
  detection, and the launcher (see [CHANGELOG.md](CHANGELOG.md)). No
  command-line interface changed, but `trash` now refuses symlinks and
  needs `--allow-protected` under protected directories, and
  `screenshot` only accepts png/jpg/bmp output.
- **Moving to a new machine**: copy the whole directory to the new
  machine and run `install.ps1` (WorkBuddy) or repeat the manual install
  above. Or clone from GitHub and install.
- **Generalization**: earlier versions were written for a single user
  and host (WorkBuddy, with personal trigger phrases and login rules).
  The current version is host-neutral and in English throughout; the
  WorkBuddy-specific notes now live in the "Host notes" section of
  `SKILL.md`. If you relied on the old personal trigger phrases, use the
  generic ones instead, e.g. "operate my computer" or "click this".

## Licence

MIT.
