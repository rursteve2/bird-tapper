# Bird Tapper

Watches a BlueStacks game over ADB and taps the golden birds when they appear:
gold birds get a single tap; top-hat and wizard birds get a tap, then their reward
popup is closed. Stops once the daily hat-bird limits are reached.

Taps go through ADB, so the mouse is never moved and BlueStacks can stay in the
background. Scan timing, reaction delay, tap position and press length are randomised.

## Setup

1. BlueStacks: Settings > Advanced > turn on **Android Debug Bridge (ADB)**.
2. `pip install -r requirements.txt` (Python 3 on Windows).

## Running

- **Tray app (no console):** `pythonw bird_tapper_tray.pyw --tophat 10 --wizard 5`
  Hover the tray icon for today's counts; right-click to pause, open the log or quit.
  Notifies on each hat bird and when the limits are hit. Only one copy runs at a time.
- **Console:** `run.bat` or `python bird_tapper.py`. Useful flags: `--dry-run`, `--once`,
  `--hours 9-23`, `--interval 4-9`. See `python bird_tapper.py --help`.

Today's counts are kept in `counts.json` and reset at midnight.

## How detection works

- Each screenshot is reduced to three pixel classes (brown outline, gold body, other),
  which ignores the floor background and the flickering sparkles.
- That map is matched against the bird samples in `templates/`, mirrored too.
  Hat samples are trimmed to the body so every variant matches the same way.
- The variant comes from the strip above the body: blue-purple means wizard,
  near-black means top hat, nothing means gold.
- The coin bar, menu buttons and icon columns are ignored so gold UI isn't tapped.
- After a hat bird, the popup's X (`ui/close_button.png`) is found and tapped,
  re-checking until the popup is gone.

Screens that score just under the tap threshold are saved to `near_misses/`, and every
hat bird tapped is saved to `hat_birds/`. Crops from either can be added to `templates/`
(named `gold_*.png`, `tophat_*.png` or `wizard_*.png`) to cover new poses.
