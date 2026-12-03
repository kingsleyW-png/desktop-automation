# Keyboard input — detailed rules

Companion to [SKILL.md](../SKILL.md). All commands run with
`.venv/Scripts/python keyboard_input.py ...`.

## Commands

```bash
keyboard_input.py list                        # list window titles
keyboard_input.py window <keyword>            # window visibility and rectangle
keyboard_input.py api <keyword> <text>        # API direct write (preferred)
keyboard_input.py api-append <keyword> <text> # API append (does not replace)
keyboard_input.py write <keyword> <text> [--focus X Y] [--append]  # auto fallback
keyboard_input.py read <keyword>              # read control text (read-only)
keyboard_input.py paste <text>                # clipboard paste
keyboard_input.py keys <text> [--window <keyword>]  # simulated keystrokes
```

## Reliability order (highest first)

1. **API direct write (`api`)** — preferred default. Writes the control's
   text with Windows `WM_SETTEXT` via `SendMessageTimeoutW` (2s timeout,
   `SMTO_ABORTIFHUNG`); it does not depend on window focus and supports
   non-ASCII text. Note it **replaces** the control's whole text; use
   `api-append` (or `api --append`) to append.
   Flow: enumerate windows for a title match → find an Edit child window
   → `SendMessageTimeoutW(WM_SETTEXT)` → read back with `WM_GETTEXT` to
   confirm.
2. **Clipboard paste (`paste`, or `write`'s automatic fallback)** —
   supports non-ASCII text but depends on the target window having focus.
   `paste_text` saves the current clipboard content and restores it
   afterwards, so the user's clipboard is not clobbered.
3. **Simulated keystrokes (`keys`)** — least reliable. Key events go to
   whichever window currently has focus, and in a busy environment that
   can be the agent host itself; in testing, text typed this way into a
   target Notepad came out empty. Use it only when key events themselves
   are required (keyboard shortcuts, games, controls that do not support
   `WM_SETTEXT`), and confirm the target has focus first. `--window`
   checks foreground ownership before typing.

## Self-drawn windows: automatic fallback

If `api` returns "no Edit control found", the window is self-drawn and
`WM_SETTEXT` does not apply. Do not retry the API on the same window —
use `write <window> <text> --focus X Y` instead: it clicks the input
field to take focus, then falls back to clipboard paste automatically.

Verified example: a Qt-based messaging app (main window class
`Qt51514QWindowIcon`) exposes only one child window
(`MMUIRenderSubWindowHW`) and no standard Edit control, so `api` always
returns "no Edit control found" (with a `fallback: clipboard` hint).
`write` with a focus point handles it.

## Chromium / browser address bar

Chrome, Edge, and other Chromium browsers draw their own address bar; it
is not a standard Win32 Edit control, so `api` returns "no Edit control
found". Use the clipboard flow instead: `SetForegroundWindow` → click
the address bar with the mouse → `Ctrl+A` → write the URL to the
clipboard → `Ctrl+V` → `Enter`. This flow was verified to complete a
real navigation.

## Multi-file paths in Windows file dialogs

When writing several paths into an "Open" dialog's file-name box with
`api`, use **single backslashes** (`D:\dir\file`). If the path is built
through a shell, double backslashes (`D:\\dir`) are rejected by Windows
as an invalid file name. Safest: build the path string with Python
`pathlib` and pass it to `api_write` directly, without shell escaping.
Separate paths with spaces and wrap each path in double quotes. This
method was verified to select 11 files in one upload.

## Verification

Verify a write with `read` (`WM_GETTEXT`). It is more reliable than a
screenshot: at screenshot time the focus may have been stolen by the
agent host, so the picture may not show the target window at all.
