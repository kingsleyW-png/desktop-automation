# Contributing

Contributions are welcome. This project is a small, safety-first Windows
desktop-automation skill: keep changes focused, verified, and documented.

## How to contribute

1. Fork the repository and create a branch from `main`.
2. Make your change (code or docs).
3. Run the tests (below) and, for Windows-only behaviour, verify on
   Windows if you can.
4. Update the docs that describe what you changed (see "Keep docs in
   sync").
5. Add an entry under `[Unreleased]` in `CHANGELOG.md`.
6. Open a pull request describing what changed and how it was verified.

## Running tests

```bash
python -m unittest discover -s tests -v
```

The suite runs on Linux as well as Windows; Windows-only cases are
skipped on Linux (the precision tests in `tests/test_precision.py` are
written that way). If you add a Windows-only test, follow the same
pattern: skip cleanly on other platforms instead of failing.

For behaviour that cannot be unit-tested (real mouse moves, real window
focus), verify manually on Windows and record what you checked in the
pull request — commands run, expected vs. actual outcome.

## Code style

- Python >= 3.10; standard library plus the dependencies in
  `requirements.txt`.
- Keep the flat root layout: scripts live in the repository root, tests
  in `tests/`, agent-facing docs in the root and `references/`.
- Functions that can fail return a JSON-serialisable result dict (with
  an `error` key on failure) instead of raising unhandled exceptions —
  the agent host parses that output.
- CLI commands print JSON so results are machine-readable.
- Safety invariants are not optional: coordinates are validated against
  the virtual screen, deletion goes to the Recycle Bin with explicit
  confirmation, and no credential is ever entered without the user's
  explicit approval.
- Do not add a new dependency without a reason in the pull request; the
  install must stay light and admin-free.

## How to add a tool

1. Add the implementation to the matching script (`mouse_controller.py`,
   `keyboard_input.py`, `ui_detect.py`, `desktop_automation.py`, or
   `detached_launcher.py`). If it is a genuinely new capability, prefer
   extending an existing script over adding a new file.
2. Expose it as a CLI subcommand with `argparse`, printing JSON.
3. If it is MCP-exposed, declare it in `tools.json` (see below).
4. Add unit tests in `tests/` where the logic is testable without a
   live desktop.
5. Document it in `SKILL.md` (short) or in the matching reference page
   (`references/keyboard.md` / `references/ui-detection.md`) if the
   detail is long, and mention it in `README.md` if it is user-visible.
6. Add a `CHANGELOG.md` entry.

## Keep docs and tools.json in sync

These must agree with each other at all times:

- `SKILL.md` — the agent-facing rules. Keep it short (aim under 250
  lines); move long detail into `references/`.
- `README.md` — human-facing setup, features, and safety rules.
- `references/keyboard.md` — keyboard rules in full.
- `references/ui-detection.md` — UI-detection rules in full.
- `tools.json` — the MCP tool declarations. Every MCP-exposed tool must
  be declared here, and every entry here must match a real command.
- `mcp_server.py` — the MCP server entry point; it must only expose
  tools declared in `tools.json`.
- `CHANGELOG.md` — one entry per user-visible change, under
  `[Unreleased]` until release.

When you change a command's flags, behaviour, or safety rule, update
all of the above that mention it in the same pull request. If you are
unsure whether a change is user-visible, treat it as visible and
document it.

## Docs language

All user-facing text is in English. Do not add host-specific or
user-specific trigger phrases, login rules, or personal notes to the
main docs; host-specific material belongs in the "Host notes" section
of `SKILL.md`.
