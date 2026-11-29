# Bird Tapper tasks

## Audit fixes 2026-11-28 (from tasks/audit-2026-11-28.md)

- [x] HIGH hat->gold flip: `settle_variant()` keeps the first identify when the re-located bird is within 60 px; after a gold tap the close button is checked, any popup is closed, and the bird is counted under the first-seen hat variant (or logged and not counted if both looks said gold). Hat crop saved on the first identify.
- [x] MEDIUM serial resolved once: `Device.rediscover()` re-runs `_first_device()` from the 3rd consecutive ADB failure when `--serial` was not given.
- [x] MEDIUM idle shutoff during outages: `last_hat` reset on ADB errors and while a foreign popup blocks taps; idle message now says how many scans / gold taps were seen.
- [x] MEDIUM tracebacks: `traceback.format_exc()` logged by the tray and the console `__main__`; `ADB` env var path verified.
- [x] MEDIUM 900x1600 check: `check_screen_size()` warns at connect.
- [x] LOW atomic counts.json (tmp + `os.replace`), `save_counts` on day rollover.
- [x] LOW `variant_of` accepts only `^(gold|tophat|wizard)(_\d+)?$`; other templates warned and skipped.
- [x] LOW near-miss band is threshold-0.08..threshold.
- [x] LOW `parse_range` gives a readable error; `--hours 9-9` documented as always.
- [x] LOW tray: worker runs in a daemon thread; `icon.stop()` no longer called twice.
- [x] LOW mutex now shared by console and tray (`already_running()` in bird_tapper.py; `--dry-run` exempt).
- [x] Robustness: screenshots saved as bird +/- 150 px crops; folders pruned to the newest 200 on startup; requirements pinned to majors.
- [x] Code quality: geometry and HSV constants grouped at top; `today()`, `stamp()`, `save_shot()`, `same_spot()` helpers; `--verbose` per-scan line.
- [x] README: BlueStacks-closing claim, hat_birds description, portrait resolution note, near-miss range, `py` in docstring, Python version note, What's new line.
- Not changed: log file growth (fine for years per audit); game may reset at a UTC hour (unknown; counts still reset at local midnight).
