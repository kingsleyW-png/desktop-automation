# Desktop Operations — Learned Lessons & Workflow Rules

Keep this file concise. Update or merge existing rules instead of duplicating entries. Never store credentials, tokens, or personal data here.

## Execution & Low-Friction Flow

- **[2026-12-03] Follow explicit instructions directly**: When the user gives a clear target and action (e.g., exact contact name + message text) and the target matches, execute immediately. Do not pause to second-guess based on circumstantial UI cues (empty chat history, identical avatars, or prior conversation topic).
- **[2026-12-03] Skip redundant `dry_run` + screenshot round-trips**: When a composite tool has built-in verification (`wechat_send`, `chat_send_message`), call it directly with `dry_run: false`. Use `dry_run: true` or manual screenshots only when explicitly asked to preview or when recovering from a real failure.

## Cross-App Technical Patterns

- **[2026-12-03] Detect UI framework once, then save an app playbook**: Self-drawn Qt/Electron apps (e.g., WeChat 4.0 `Qt51514QWindowIcon`) return `count: 0` from Windows UIA `ui_snapshot`. Record each newly operated app's UI framework, reliable input method, and fastest tool/shortcut path in `references/apps/<app>.md` after the first successful run so future tasks skip exploration.
- **[2026-12-03] Prefer one-call MCP composites over multi-step GUI clicking**: Prefer `wechat_send`, `chat_send_message`, or OS/CLI tools before falling back to manual coordinate clicks or simulated keystrokes.
- **[2026-12-03] Never ignore `wait_until` return values before pressing `Enter`**: In chat apps where `Enter` sends messages, pressing `Enter` after an unverified `Ctrl+F` search can send the search query to the previously open conversation. Always click the search field explicitly, verify the search dropdown opened (and did not leak into the message input), and abort before `Enter` if verification fails.
