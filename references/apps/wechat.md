# WeChat PC (微信) Playbook

- **Last verified**: 2026-12-03
- **Window title**: `微信` (fallback `WeChat`)
- **Window class**: `Qt51514QWindowIcon` (WeChat 4.0 Qt desktop client)
- **UI framework / UIA support**: Self-drawn Qt UI — `ui_snapshot` returns `count: 0` interactive elements.

## Fastest Verified Path: Send a Message

Call `wechat_send` directly in **one MCP call** — do **not** run `ui_window`, `dry_run: true`, or manual screenshots beforehand when the user gave an explicit contact name and message:

```json
{
  "contact": "<exact contact or group name>",
  "text": "<message text>",
  "profile": "fast",
  "dry_run": false
}
```

- Handles activating WeChat (even when behind another window or minimized), switching to the Chat tab, searching and opening the contact via `Ctrl+F`, clearing stale draft text, clipboard-preserving paste, clicking Send, verifying chat-area update (`input_verified: true`, `sent_verified: true`), and restoring the mouse cursor.
- Typical runtime: ~2.5–3.5s (`balanced`), faster with `fast`.

## Known Quirks & Rules

1. **No UIA element tree**: Do not expect `ui_snapshot` to enumerate WeChat buttons or text boxes. Only capture an annotated screenshot (`ui_snapshot` with `annotate` or `desktop_screenshot`) when diagnosing a failure.
2. **Exact contact names are authoritative**: Two accounts for the same person may share an identical avatar and have empty local chat history (e.g., primary vs. secondary account). When the user explicitly specifies a contact name and it matches, send directly without pausing to second-guess.
3. **Input method**: Standard `WM_SETTEXT` does not apply to Qt self-drawn inputs; clipboard paste (built into `wechat_send` and `keyboard_write`) is the reliable path for Chinese/Unicode text.
4. **Search focus & anti-leak guard**: Never press `Enter` after pasting a contact query unless the search dropdown visibly appeared and the chat input box did not gain text. Otherwise, if `Ctrl+F` is dropped while WeChat is busy/frozen, `Enter` will send the contact's name into the previously open chat. `wechat_send` now clicks `search_box_point` before `Ctrl+F`, verifies the dropdown opens (and aborts + cleans up without `Enter` on leak/timeout), and verifies the dropdown closes after `Enter`.
