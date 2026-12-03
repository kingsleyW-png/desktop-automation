# UI detection — mandatory rules

Companion to [SKILL.md](../SKILL.md). All commands run with
`.venv/Scripts/python ui_detect.py ...`. Every `box` is absolute screen
pixels `x0,y0,x1,y1`.

## Commands

```bash
ui_detect.py window <keyword>                                  # window visibility and rectangle
ui_detect.py highlight shot.png 630,34,870,680                 # detect the highlighted list row
ui_detect.py grid shot.png 660,110,1130,430 --color yellow     # detect regular grid centers
ui_detect.py check shot.png 878,524,1438,634 --color yellow --threshold 15  # verify region content
ui_detect.py wait 558,34,1454,682 --timeout 6                  # wait for the region to change
```

Color thresholds (`WECHAT_GREEN` / `EMOJI_YELLOW` in `ui_detect.py`) are
calibrated for a light theme and one messaging app (WeChat 4.x). Dark
themes or other apps need recalibration.

## The seven rules

These come from two end-to-end messaging-app tests on 2026-12-03 that
exposed seven classes of misrecognition (E1–E7). They apply to every GUI
state judgement.

1. **Never click on coordinates estimated from looking at a screenshot.**
   An enlarged screenshot is display-scaled, so coordinates read off it
   drift from the real pixels — in testing this clicked the neighbouring
   conversation twice. Every click coordinate must come from
   programmatic data: window rectangles, colour-region segments, or grid
   centres from `ui_detect.py`.
2. **A window existing does not mean it is visible.** Minimized-to-tray
   windows report `IsWindowVisible=False`. Confirm visibility and the
   rectangle with `ui_detect.py window <keyword>` first, then restore and
   bring the window to the front with `activate()`. The host repeatedly
   steals the foreground, so **re-check `active=True` before every
   click**.
3. **One unchanged screenshot does not mean the click failed.** Rendering
   can lag several seconds (Qt); in testing a screenshot taken right
   after a click was pixel-identical to the one before it, yet the view
   updated normally moments later. Use `wait_for_change()` to sample
   repeatedly; never declare failure from a single unchanged frame.
4. **Lists reorder live — never use a fixed row number.** Conversation
   lists sort by latest message and can reshuffle while you work. Use
   `highlight_row()` to detect the currently highlighted row's centre
   and row height (in testing: centre 212, row height 65 px), compute
   neighbouring rows as ± row height, and confirm the conversation title
   after clicking.
5. **Temporary popups must be handled atomically in one process.**
   Emoji panels and similar popups close as soon as they lose focus, so
   a second command invocation finds the popup gone and the click lands
   on the list underneath — in testing this switched the conversation by
   accident. Use `atomic_flow()` to run "open → pick → verify → submit"
   inside a single Python process.
6. **Text input falls back automatically.** `api` returning "no Edit
   control found" means the window is self-drawn: switch to
   `write <window> <text> --focus X Y` (clipboard paste) and do not
   retry the API. See [keyboard.md](keyboard.md).
7. **Verify before sending.** Use `verify_region()` to confirm the input
   field really contains content (in testing, 147 yellow pixels in the
   input area, above a threshold of 15, confirmed an emoji had been
   inserted) before clicking send. If verification fails, stop — never
   send empty or wrong content.

## How the detection works

- `parse_box` rejects negative coordinates and inverted boxes.
- `highlight_row` takes the colour segment with the most matching pixels
  when there are several candidates.
- `grid_centers` drops outliers by median spacing, so a partially
  visible row does not skew the grid; pass `--expected-pitch` only when
  you want to enforce a fixed pixel pitch.
- `verify_region` defaults to `mode="content"` (fraction of pixels
  differing from the modal background colour, default threshold 0.5%);
  pass `--mode emoji` or `--color yellow` to match a specific colour
  spec instead.
- `wait_for_change` samples the region repeatedly up to a timeout
  instead of trusting a single comparison.
- `atomic_flow` runs a multi-step popup interaction in one process.
