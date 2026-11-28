# Bird Tapper

Watches a game running in BlueStacks and taps the golden birds when they appear:

- **Gold birds:** one tap. No daily limit.
- **Top-hat birds:** tap, then close the reward popup. Default limit 10 a day.
- **Wizard birds:** tap, then close the reward popup. Default limit 5 a day.

It turns itself off once both hat limits are reached for the day, or after 20 minutes
with no hat birds at all. The game stops sending them once you've hit its daily limits,
so this also covers hat birds you tapped yourself, which the script can't count.

Taps are sent to BlueStacks through ADB (Android Debug Bridge), so **your mouse is never
moved** and BlueStacks can sit behind other windows. Scan timing, reaction delay, tap
position and press length are randomised so the taps don't look robotic.

Runs on **Windows 10/11** with **BlueStacks 5**.

---

## 1. Install Python

Open **PowerShell** (press the Windows key, type `powershell`, press Enter) and run:

```powershell
winget install -e --id Python.Python.3.12
```

When it finishes, **close PowerShell and open a new one** so it picks up Python. Then check:

```powershell
py --version
```

You should see something like `Python 3.12.x`.

> **"winget is not recognized"?** Download Python from https://www.python.org/downloads/
> instead, run the installer, and leave **"Use admin privileges when installing py.exe"**
> ticked. Then open a new PowerShell and run `py --version`.
>
> **"Python was not found; run without arguments to install from the Microsoft Store"?**
> You typed `python` instead of `py`. Every command here uses `py`.

## 2. Download Bird Tapper

**Option A, with Git:**

```powershell
winget install -e --id Git.Git
```

Close and reopen PowerShell, then:

```powershell
cd $HOME\Desktop
git clone https://github.com/rursteve2/bird-tapper.git
cd bird-tapper
```

**Option B, without Git:** on the GitHub page click **Code → Download ZIP**, extract it to
your Desktop, then in PowerShell:

```powershell
cd $HOME\Desktop\bird-tapper-main
```

All commands below are run from inside this folder.

## 3. Install the Python packages

```powershell
py -m pip install -r requirements.txt
```

This installs OpenCV (image matching), NumPy, pystray (the tray icon) and Pillow. It ends
with `Successfully installed ...`. A yellow notice about a newer pip version is harmless.

## 4. Set up BlueStacks

The bird pictures in `templates/` were taken at a specific screen size, so BlueStacks
has to use the same one. Open BlueStacks, click the **gear icon (Settings)**, then:

1. **Display** tab:
   - **Display resolution:** `1600 x 900`
   - **Pixel density:** `240 DPI`
2. **Advanced** tab: turn on **Android Debug Bridge (ADB)**.
3. Click **Save changes**. Restart BlueStacks if it asks.

Then open the game in BlueStacks and leave it on the mine screen (where the birds appear).

## 5. Test it (no tapping yet)

```powershell
py bird_tapper.py --once --dry-run
```

`--once` scans a single time, and `--dry-run` means it won't tap anything. You should see:

```
[2026-11-14 00:20:01] Connected to emulator-5554; 16 templates; threshold 0.77
[2026-11-14 00:20:01] no bird (best score 0.45)
```

or, if a bird is on screen, `gold bird at (433, 474) (score 0.97) [dry run]`.

If you get an error instead, see **Troubleshooting** below.

## 6. Run it

### Option A: tray icon (recommended)

```powershell
pyw bird_tapper_tray.pyw --tophat 10 --wizard 5
```

Nothing opens. A **gold bird icon** appears in the system tray, by the clock. If you
don't see it, click the **^** arrow there to show hidden icons.

- **Hover** over the icon to see today's counts: `Top hat 3/10 · Wizard 1/5 · Gold 12`.
- **Right-click** it for **Pause**, **Open log** and **Quit**.
- A Windows notification pops up for each hat bird, when the daily limits are reached
  (it then shuts itself off), and if BlueStacks disconnects.
- Only one copy can run. Running the command again while it's open does nothing.

**To stop it:** right-click the tray icon → **Quit**.

### Option B: console window

```powershell
py bird_tapper.py --tophat 10 --wizard 5
```

It prints each bird it sees and taps. Press **Ctrl+C** to stop. Double-clicking
`run.bat` does the same thing.

### Desktop shortcut (optional)

To start the tray version by double-clicking a desktop icon, run this from the
bird-tapper folder:

```powershell
$s = (New-Object -ComObject WScript.Shell).CreateShortcut("$HOME\Desktop\Bird Tapper.lnk")
$s.TargetPath = (Get-Command pyw).Source
$s.Arguments = 'bird_tapper_tray.pyw --tophat 10 --wizard 5'
$s.WorkingDirectory = (Get-Location).Path
$s.Save()
```

To change the limits later: right-click the shortcut → **Properties**, and edit the
numbers at the end of the **Target** box.

## Options

These work with both `bird_tapper.py` and `bird_tapper_tray.pyw`:

| Option | Default | What it does |
|---|---|---|
| `--tophat N` | `10` | Top-hat birds to tap per day |
| `--wizard N` | `5` | Wizard birds to tap per day |
| `--idle-stop N` | `20` | Stop after N minutes with no hat bird seen (`0` = never). Hat birds normally turn up every 1–6 minutes until the day's limits are hit. Paused time doesn't count. |
| `--hours 9-23` | always | Only run between these hours (`22-6` wraps past midnight) |
| `--interval 4-9` | `4-9` | Random seconds between scans |
| `--reaction 0.4-2.5` | `0.4-2.5` | Random delay before tapping a bird it found |
| `--threshold 0.77` | `0.77` | How closely something must match a bird to be tapped (0 to 1) |
| `--popup-delay 1.2-2.5` | `1.2-2.5` | Random seconds to wait before closing a hat bird's popup |
| `--dry-run` | off | Detect and log, but never tap |
| `--once` | off | Scan once and exit |
| `--serial ID` | first device | Which BlueStacks instance to use, if several are running |

`py bird_tapper.py --help` lists them all.

## Files it creates

| File | What's in it |
|---|---|
| `counts.json` | Today's counts per bird type. Resets at midnight (your PC's clock). Delete it to reset by hand. |
| `bird_tapper.log` | Everything it did, with times. The tray menu's **Open log** opens it. |
| `near_misses/` | Screenshots where something *almost* matched a bird (score 0.72–0.77) but wasn't tapped. |
| `hat_birds/` | A screenshot of every hat bird it tapped, named by what it decided (`..._tophat.png` or `..._wizard.png`). |

## Troubleshooting

**It says `Waiting for BlueStacks to start...`**
Normal if you started it before BlueStacks finished loading. It waits up to 5 minutes and
then carries on by itself.

**`BlueStacks not found over ADB`**
BlueStacks wasn't running within those 5 minutes, or ADB is off. Start BlueStacks, check
step 4, then run `py bird_tapper.py --once --dry-run` again.

**`BlueStacks is running but not accepting ADB commands`**
BlueStacks still allows screenshots with ADB off, but blocks taps. Turn on
**Settings → Advanced → Android Debug Bridge (ADB)**, save, and restart BlueStacks. If it's
already on, restart BlueStacks anyway. If you also use another copy of adb (e.g. Android
platform-tools), close anything using it: different adb versions shut each other's server
down.

**`Could not find adb`**
BlueStacks is installed somewhere other than `C:\Program Files\BlueStacks_nxt`. Point the
script at its `HD-Adb.exe`, for example:

```powershell
$env:ADB = "D:\BlueStacks_nxt\HD-Adb.exe"
py bird_tapper.py --once --dry-run
```

**A bird is on screen but it never taps it**
- Check the display settings in step 4. At any other resolution or DPI the birds are a
  different size and won't match.
- Look in `near_misses/`. If the bird is there, it was close but under the threshold.
  Crop the bird out of that screenshot, save it in `templates/` as `gold_6.png` (or
  `tophat_3.png`, `wizard_2.png`), and restart the script.

**It taps something that isn't a bird**
Check `bird_tapper.log` for the position it tapped, then run with a stricter threshold,
e.g. `--threshold 0.82`.

**A hat bird was counted as the wrong type**
Open the matching screenshot in `hat_birds/` to see what it saw. The counts can be fixed
by editing `counts.json` in Notepad while the script is stopped.

**The tray app stopped by itself**
It stops when the daily limits are reached, after 20 minutes without a hat bird
(`--idle-stop`), or on an error such as BlueStacks closing. The last lines of
`bird_tapper.log` say why. If it stops too early, raise the timer, e.g. `--idle-stop 30`.

**Extra bird icons in the tray**
Those are left behind when the script is force-closed (e.g. from Task Manager) and can't
remove its own icon. They're not running. Hover over them and Windows removes them.
Quitting from the tray menu doesn't leave them.

**Will the game detect this?**
The game only sees taps arriving through ADB. The timing and positions are randomised,
but no tool can guarantee a game won't notice automated play. Use it at your own risk.

## How detection works

1. Every few seconds it takes a screenshot of BlueStacks over ADB.
2. Each pixel is sorted into one of three groups: brown outline, gold body, or anything
   else. This ignores the floor background and the sparkles that flicker around the birds.
3. That map is compared against the bird pictures in `templates/`, and against mirrored
   copies since birds face either way. Hat pictures are trimmed to just the body, so all
   bird types are found the same way.
4. The type is decided by the strip just above the bird: mostly blue-purple means wizard,
   near-black means top hat, nothing means gold.
5. The coin bar, menu buttons and icon columns are ignored, so gold UI like the trophy is
   never tapped.
6. It never taps a bird while any popup or menu with a red X (`ui/close_button.png`) is
   open, such as one you opened yourself. The log says `a popup is open; not tapping
   until it's closed`. So the only X it ever taps is one that appeared right after it
   tapped a hat bird: that bird's reward popup. It keeps tapping that X for a few seconds
   until the popup is gone.
7. A bird is only counted once the tap is confirmed: a hat bird's popup appeared, or a
   gold bird disappeared. If the screen was busy (moving to the next floor, a boss fight
   starting), a hat bird is re-tapped up to 3 times. If it still doesn't work, the log
   says `tap didn't register (screen busy?); not counted`, and the next scan tries again
   if the bird is still there.
