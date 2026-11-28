"""Watch BlueStacks over ADB and tap the golden birds whenever it shows up.

Taps are sent over ADB, so the real mouse is never moved and BlueStacks can sit
in the background. Timing and tap position are randomised so it looks less robotic.

Usage:
    python bird_tapper.py              # scan every 4-9s forever
    python bird_tapper.py --hours 9-23 # only run between 09:00 and 23:00
    python bird_tapper.py --tophat 10 --wizard 5   # stop after today's hat-bird limits
    python bird_tapper.py --once       # single scan, print the result, exit
    python bird_tapper.py --dry-run    # detect + log, but don't tap

Templates in templates/ are named by variant: gold.png, tophat.png, wizard.png
(add more samples as e.g. tophat_2.png). Only hat birds count toward the limits.
"""
import argparse
import glob
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.join(HERE, "templates")
MISS_DIR = os.path.join(HERE, "near_misses")
HAT_DIR = os.path.join(HERE, "hat_birds")
CLOSE_BUTTON = os.path.join(HERE, "ui", "close_button.png")
COUNTS_FILE = os.path.join(HERE, "counts.json")
LOG_FILE = os.path.join(HERE, "bird_tapper.log")

ADB_CANDIDATES = [
    r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe",
    "/mnt/c/Program Files/BlueStacks_nxt/HD-Adb.exe",  # same exe, seen from WSL
]


def find_adb():
    if os.environ.get("ADB"):
        return os.environ["ADB"]
    for path in ADB_CANDIDATES:
        if os.path.exists(path):
            return path
    found = shutil.which("adb")
    if found:
        return found
    sys.exit("Could not find adb. Set the ADB environment variable to its path.")


class Device:
    def __init__(self, adb, serial, wait=300):
        """Connect, waiting up to `wait` seconds for BlueStacks to start and finish booting."""
        self.adb = adb
        deadline = time.monotonic() + wait
        waiting = False
        while True:
            self.serial = serial or self._first_device()
            if self.serial and self._booted():
                return
            if time.monotonic() >= deadline:
                if not self.serial:
                    sys.exit("BlueStacks not found over ADB. Is BlueStacks running, with "
                             "Settings > Advanced > Android Debug Bridge (ADB) turned on?")
                # BlueStacks still allows screenshots with ADB switched off, but blocks taps.
                sys.exit("BlueStacks is running but not accepting ADB commands (taps won't work). "
                         "Check Settings > Advanced > Android Debug Bridge (ADB) is on, then restart BlueStacks.")
            if not waiting:
                log("Waiting for BlueStacks to start...")
                waiting = True
            time.sleep(5)

    def _booted(self):
        """True once Android inside BlueStacks has finished starting and accepts commands."""
        try:
            return self._run("shell", "getprop", "sys.boot_completed").stdout.strip() == b"1"
        except subprocess.TimeoutExpired:
            return False

    def _run(self, *args, serial=True):
        cmd = [self.adb] + (["-s", self.serial] if serial else []) + list(args)
        # CREATE_NO_WINDOW stops a console flashing up for every adb call under pythonw.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.run(cmd, capture_output=True, timeout=20, creationflags=flags)

    def _first_device(self):
        try:
            out = self._run("devices", serial=False).stdout.decode(errors="ignore")
        except subprocess.TimeoutExpired:
            return None
        devices = [l.split()[0] for l in out.splitlines()[1:] if l.strip().endswith("device")]
        return devices[0] if devices else None

    def screenshot(self):
        png = self._run("exec-out", "screencap", "-p").stdout
        if not png:  # e.g. BlueStacks closing or restarting; the main loop retries
            raise RuntimeError("screencap returned nothing")
        img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise RuntimeError("screencap returned no image")
        return img

    def tap(self, x, y, jitter):
        """Press slightly off-centre for a human-ish length of time."""
        x = int(x + random.uniform(-jitter, jitter))
        y = int(y + random.uniform(-jitter, jitter))
        press_ms = random.randint(60, 160)
        # A zero-length swipe is a tap whose press duration we control.
        result = self._run("shell", "input", "swipe", str(x), str(y), str(x), str(y), str(press_ms))
        if result.returncode != 0:
            raise RuntimeError(f"tap failed: {(result.stderr or result.stdout).decode(errors='ignore').strip()}")


def classify(img):
    """Reduce an image to 0 = anything else, 1 = dark brown outline, 2 = gold body.

    Matching on these classes instead of raw colours ignores the floor background and
    the bright sparkles that flicker around the bird."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, s, v = (hsv[..., i].astype(np.int16) for i in range(3))
    out = np.zeros(h.shape, np.float32)
    out[(h >= 14) & (h <= 22) & (s >= 200) & (v <= 120)] = 1
    out[(h >= 18) & (h <= 30) & (s >= 150) & (v > 120) & (v <= 245)] = 2
    return out


# Screen areas with gold UI (coin counter, trophy, menu buttons) that a bird never needs
# tapping in, as (x0, y0, x1, y1) on the 900x1600 BlueStacks screen.
UI_AREAS = [
    (0, 0, 900, 100),       # top bar: coins, gems, floor
    (0, 1420, 900, 1600),   # bottom menu buttons
    (0, 100, 100, 400),     # left icon column
    (800, 100, 900, 400),   # right icon column (settings, trophy, ...)
]


def hat_mask(img):
    """Black/grey top-hat pixels: dark and unsaturated (the brown outline is saturated)."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    return (hsv[..., 2] <= 80) & (hsv[..., 1] <= 120)


def body_only(img):
    """Trim a hat sample down to the rows below the hat, so every sample matches on the body."""
    hat_rows = np.nonzero(hat_mask(img).sum(axis=1) >= 4)[0]
    return img[hat_rows.max() + 1:] if len(hat_rows) else img


def identify(screen, box):
    """Name the bird in `box` (x, y, w, h) by what sits on its head: a blue-purple
    wizard hat, a black top hat, or nothing."""
    x, y, w, h = box
    above = screen[max(y - 30, 0):y + 3, x:x + w]
    if not above.size:
        return "gold"
    hsv = cv2.cvtColor(above, cv2.COLOR_BGR2HSV)
    hue, sat, val = (hsv[..., i].astype(np.int16) for i in range(3))
    blue = (hue >= 105) & (hue <= 150) & (sat >= 90) & (val >= 40)
    # Top-hat birds show at most ~3% blue (sparkles); the wizard hat is far bluer.
    if blue.mean() >= 0.08:
        return "wizard"
    return "tophat" if hat_mask(above).mean() >= 0.2 else "gold"


def find_close_button(screen, close_tmpl):
    """Centre of the popup's red X button, or None if no popup is showing."""
    result = cv2.matchTemplate(screen, close_tmpl, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(result)
    if score < 0.8:
        return None
    h, w = close_tmpl.shape[:2]
    return loc[0] + w // 2, loc[1] + h // 2


def collect_hat_bird(device, templates, close_tmpl, threshold, pos, stop, delay):
    """Tap a hat bird, then close the reward popup that tap opens.

    Only called when no popup was showing before the tap, so an X that appears now is
    the bird's. If no popup appears (the screen was busy, e.g. moving to the next
    floor), the bird is found again and re-tapped, up to 3 times. Returns True once
    the bird's popup appeared."""
    for attempt in range(3):
        device.tap(*pos, jitter=6)
        stop.wait(random.uniform(*delay))
        button = None
        for _ in range(3):  # the popup can be slow to appear while the game is busy
            button = find_close_button(device.screenshot(), close_tmpl)
            if button or stop.wait(1.0):
                break
        if button:
            close_bird_popup(device, close_tmpl, button, stop)
            return True
        screen = device.screenshot()
        score, pos, variant = find_bird(screen, templates)
        if stop.is_set() or score < threshold or variant == "gold" or find_close_button(screen, close_tmpl):
            return False
        log(f"no popup after tap {attempt + 1}; tapping the bird again")
    return False


def close_bird_popup(device, close_tmpl, button, stop):
    """Tap the popup's X until it's gone, retrying for a few seconds if a tap is lost."""
    for _ in range(5):
        device.tap(*button, jitter=8)
        stop.wait(1.0)
        button = find_close_button(device.screenshot(), close_tmpl)
        if button is None:
            log("popup closed")
            return
    log("bird popup still open after 5 taps on its X")


def bird_collected(device, templates, threshold, pos, stop):
    """After tapping a gold bird: True once no bird is left where it was."""
    stop.wait(random.uniform(1.0, 1.5))
    score, new_pos, _ = find_bird(device.screenshot(), templates)
    return score < threshold or np.hypot(new_pos[0] - pos[0], new_pos[1] - pos[1]) > 60


def load_templates():
    templates = []
    for path in sorted(glob.glob(os.path.join(TEMPLATE_DIR, "*.png"))):
        img = cv2.imread(path, cv2.IMREAD_COLOR)
        name = os.path.basename(path)
        if variant_of(name) != "gold":
            img = body_only(img)
        # The bird can face either way, so match the mirrored sprite too.
        templates.append((name, classify(img)))
        templates.append((name + " (flipped)", classify(cv2.flip(img, 1))))
    if not templates:
        sys.exit(f"No templates found in {TEMPLATE_DIR}")
    return templates


def variant_of(template_name):
    """'tophat_2.png (flipped)' -> 'tophat'."""
    return template_name.split(".")[0].split("_")[0]


def load_counts():
    """Today's tap counts per variant; starts fresh on a new day."""
    today = time.strftime("%Y-%m-%d")
    try:
        with open(COUNTS_FILE) as f:
            data = json.load(f)
        if data.get("date") == today:
            return data
    except (OSError, ValueError):
        pass
    return {"date": today}


def save_counts(counts):
    with open(COUNTS_FILE, "w") as f:
        json.dump(counts, f, indent=2)


def find_bird(screen, templates):
    """Return (score, (x, y) centre, variant) of the best match.

    Samples are matched on the bird's body; the variant comes from checking for a hat
    above it, since the bodies look alike and one sample can match another variant."""
    best, box = (0.0, None, None), None
    classes = classify(screen)
    for x0, y0, x1, y1 in UI_AREAS:
        classes[y0:y1, x0:x1] = 0
    for name, tmpl in templates:
        result = cv2.matchTemplate(classes, tmpl, cv2.TM_CCOEFF_NORMED)
        result = np.nan_to_num(result, nan=0.0, posinf=0.0, neginf=0.0)
        _, score, _, loc = cv2.minMaxLoc(result)
        if score > best[0]:
            h, w = tmpl.shape[:2]
            best, box = (score, (loc[0] + w // 2, loc[1] + h // 2), name), (loc[0], loc[1], w, h)
    if box is None:
        return best
    return best[0], best[1], identify(screen, box)


def parse_range(text, cast=float):
    lo, hi = (cast(v) for v in text.split("-"))
    return lo, hi


def in_active_hours(hours):
    if hours is None:
        return True
    start, end = hours
    now = time.localtime().tm_hour
    # Supports ranges that wrap past midnight, e.g. 22-6.
    return start <= now < end if start < end else now >= start or now < end


def log(message):
    """Print and append to bird_tapper.log (the tray version has no console)."""
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(line)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--interval", default="4-9", help="random seconds between scans, min-max (default 4-9)")
    p.add_argument("--reaction", default="0.4-2.5", help="random delay before tapping a found bird (default 0.4-2.5)")
    p.add_argument("--hours", help="only run between these hours, e.g. 9-23 or 22-6 (default: always)")
    p.add_argument("--threshold", type=float, default=0.77, help="match score needed to tap (0-1, default 0.77)")
    p.add_argument("--popup-delay", default="1.2-2.5", help="random seconds to wait before closing a hat-bird popup")
    p.add_argument("--tophat", type=int, default=10, help="top-hat birds to tap today before stopping (default 10)")
    p.add_argument("--wizard", type=int, default=5, help="wizard-hat birds to tap today before stopping (default 5)")
    p.add_argument("--idle-stop", type=float, default=20,
                   help="stop after this many minutes without a hat bird, e.g. after tapping some by hand (default 20, 0 = never)")
    p.add_argument("--serial", help="ADB device serial (default: first connected device)")
    p.add_argument("--once", action="store_true", help="scan once and exit")
    p.add_argument("--dry-run", action="store_true", help="detect but don't tap")
    return p


def run(args, stop=None, paused=None, on_event=None):
    """Scan/tap loop. `stop`/`paused` are threading.Events; `on_event(kind, **info)` gets
    'status', 'tap', 'done', 'disconnected' and 'reconnected' updates."""
    stop = stop or threading.Event()
    paused = paused or threading.Event()
    emit = on_event or (lambda kind, **info: None)

    interval, reaction, popup_delay = (parse_range(v) for v in (args.interval, args.reaction, args.popup_delay))
    hours = parse_range(args.hours, int) if args.hours else None
    device = Device(find_adb(), args.serial)
    templates = load_templates()
    close_tmpl = cv2.imread(CLOSE_BUTTON, cv2.IMREAD_COLOR)
    log(f"Connected to {device.serial}; {len(templates)} templates; threshold {args.threshold}")
    limits = {"tophat": args.tophat, "wizard": args.wizard}
    counts = load_counts()
    adb_failures = 0
    # The game stops sending hat birds once its daily limits are hit, so a long gap means
    # they're done even if some were tapped by hand and never counted here.
    last_hat = time.monotonic()
    last_miss = None

    while not stop.is_set():
        if counts["date"] != time.strftime("%Y-%m-%d"):
            counts = {"date": time.strftime("%Y-%m-%d")}
        emit("status", counts=counts, limits=limits)
        if all(counts.get(v, 0) >= n for v, n in limits.items()):
            progress = ", ".join(f"{v} {counts.get(v, 0)}/{n}" for v, n in limits.items())
            log(f"Daily hat-bird limits reached ({progress}). Stopping.")
            emit("done", counts=counts, limits=limits)
            break
        if args.idle_stop and time.monotonic() - last_hat >= args.idle_stop * 60:
            log(f"No hat birds for {args.idle_stop:g} minutes; assuming today's are all collected. Stopping.")
            emit("idle", counts=counts, limits=limits)
            break
        if paused.is_set() or not in_active_hours(hours):
            last_hat = time.monotonic()  # only count time spent actually watching
            stop.wait(5 if paused.is_set() else 60)
            continue
        try:
            screen = device.screenshot()
            if adb_failures >= 3:
                log("BlueStacks reconnected")
                emit("reconnected")
            adb_failures = 0
            score, pos, variant = find_bird(screen, templates)
            if score >= args.threshold:
                if variant != "gold":
                    last_hat = time.monotonic()
                log(f"{variant} bird at {pos} (score {score:.2f})" + (" [dry run]" if args.dry_run else ""))
                if not args.dry_run and not stop.wait(random.uniform(*reaction)):
                    # Re-locate after the pause in case the bird moved or left.
                    screen = device.screenshot()
                    score, pos, variant = find_bird(screen, templates)
                    if score >= args.threshold and find_close_button(screen, close_tmpl):
                        # A menu or popup is open (maybe yours); tapping now could press
                        # something in it, and its X must not be mistaken for the bird's.
                        log("a popup is open; not tapping until it's closed")
                    elif score >= args.threshold:
                        if variant != "gold":
                            # Keep a copy so the hat check can be verified/tuned later.
                            os.makedirs(HAT_DIR, exist_ok=True)
                            cv2.imwrite(os.path.join(HAT_DIR, f"{time.strftime('%Y%m%d-%H%M%S')}_{variant}.png"), screen)
                        # Only count taps that visibly worked: hat birds open a reward
                        # popup, gold birds disappear. Otherwise the next scan retries.
                        if variant != "gold":
                            registered = collect_hat_bird(device, templates, close_tmpl, args.threshold,
                                                          pos, stop, popup_delay)
                        else:
                            device.tap(*pos, jitter=6)
                            registered = bird_collected(device, templates, args.threshold, pos, stop)
                        if registered:
                            counts[variant] = counts.get(variant, 0) + 1
                            save_counts(counts)
                            log(f"tapped {variant}" + (f" ({counts[variant]}/{limits[variant]})" if variant in limits else ""))
                            emit("tap", variant=variant, counts=counts, limits=limits)
                        else:
                            log(f"{variant} tap didn't register (screen busy?); not counted")
                    else:
                        log("bird gone before tap")
            elif score >= 0.72:
                # Close but not sure: keep the screenshot so the threshold/templates can be tuned.
                # Skip repeats of the same spot (e.g. a menu icon while a menu stays open).
                if last_miss is None or np.hypot(pos[0] - last_miss[0], pos[1] - last_miss[1]) > 20:
                    os.makedirs(MISS_DIR, exist_ok=True)
                    cv2.imwrite(os.path.join(MISS_DIR, f"{time.strftime('%Y%m%d-%H%M%S')}_{score:.2f}.png"), screen)
                    log(f"near miss at {pos} (score {score:.2f}) - saved to near_misses/")
                last_miss = pos
            elif args.once:
                log(f"no bird (best score {score:.2f})")
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            adb_failures += 1
            log(f"ADB error: {e}; retrying")
            if adb_failures == 3:
                emit("disconnected")
        if args.once:
            break
        stop.wait(random.uniform(*interval))


def main():
    run(build_parser().parse_args())


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
