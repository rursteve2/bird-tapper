"""Watch BlueStacks over ADB and tap the golden birds whenever it shows up.

Taps are sent over ADB, so the real mouse is never moved and BlueStacks can sit
in the background. Timing and tap position are randomised so it looks less robotic.

Usage:
    py bird_tapper.py              # scan every 4-9s forever
    py bird_tapper.py --hours 9-23 # only run between 09:00 and 23:00
    py bird_tapper.py --tophat 10 --wizard 5   # stop after today's hat-bird limits
    py bird_tapper.py --once       # single scan, print the result, exit
    py bird_tapper.py --dry-run    # detect + log, but don't tap
    py bird_tapper.py --verbose    # also log every scan's best score and why it chose the variant

Templates in templates/ are named by variant: gold.png, tophat.png, wizard.png
(add more samples as e.g. tophat_2.png). Only hat birds count toward the limits.
"""
import argparse
import ctypes
import glob
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback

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

# ---- Screen geometry. Everything below assumes BlueStacks at 1600x900, which the game
# ---- shows in portrait, so screenshots are 900 wide by 1600 tall.
SCREEN_SHAPE = (1600, 900)  # (rows, cols) as OpenCV reports it
# Screen areas with gold UI (coin counter, trophy, menu buttons) that a bird never needs
# tapping in, as (x0, y0, x1, y1).
UI_AREAS = [
    (0, 0, 900, 100),       # top bar: coins, gems, floor
    (0, 1420, 900, 1600),   # bottom menu buttons
    (0, 100, 100, 400),     # left icon column
    (800, 100, 900, 400),   # right icon column (settings, trophy, ...)
]
HEAD_STRIP = 30       # px above the body box that holds the hat, if any
MOVED_RADIUS = 60     # px a detection can shift and still be the same bird
MISS_REPEAT_RADIUS = 20  # px within which a near miss counts as the same spot
NEAR_MISS_BAND = 0.08    # near misses are logged from threshold - this up to threshold
CROP_MARGIN = 150     # px kept around a bird in saved screenshots
KEEP_SHOTS = 200      # newest files kept per screenshot folder at startup

# ---- Colour ranges (OpenCV HSV: hue 0-179, sat/val 0-255).
OUTLINE_HSV = ((14, 22), (200, 255), (0, 120))     # dark brown outline
BODY_HSV = ((18, 30), (150, 255), (121, 245))      # gold body
WIZARD_HSV = ((105, 150), (90, 255), (40, 255))    # blue-purple wizard hat
HAT_MAX_VAL, HAT_MAX_SAT = 80, 120                 # black/grey top hat: dark and unsaturated
WIZARD_MIN_BLUE = 0.08   # top-hat birds show at most ~3% blue (sparkles); the wizard hat is far bluer
TOPHAT_MIN_DARK = 0.2

VARIANT_RE = re.compile(r"(gold|tophat|wizard)(_\d+)?", re.IGNORECASE)
VERBOSE = False


def find_adb():
    env = os.environ.get("ADB")
    if env:
        if os.path.exists(env):
            return env
        sys.exit(f"ADB environment variable points to {env!r}, which does not exist.")
    for path in ADB_CANDIDATES:
        if os.path.exists(path):
            return path
    found = shutil.which("adb")
    if found:
        return found
    sys.exit("Could not find adb. Set the ADB environment variable to its path.")


def already_running():
    """Hold a named Windows mutex for the life of the process; a second copy finds it taken.
    Shared by the console and tray versions so they can't tap the same bird twice."""
    global _mutex
    if not hasattr(ctypes, "windll"):
        return False
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "BirdTapperTray")
    return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS


class Device:
    def __init__(self, adb, serial, wait=300):
        """Connect, waiting up to `wait` seconds for BlueStacks to start and finish booting."""
        self.adb = adb
        self.fixed_serial = bool(serial)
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

    def rediscover(self):
        """After repeated failures: switch to whatever device ADB lists now, unless the
        serial was given on the command line. BlueStacks can come back under a new one
        (e.g. emulator-5554 instead of 127.0.0.1:5555). Returns True if it changed."""
        if self.fixed_serial:
            return False
        found = self._first_device()
        if not found or found == self.serial:
            return False
        log(f"ADB device changed from {self.serial} to {found}")
        self.serial = found
        return True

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


def check_screen_size(screen):
    """Warn once if BlueStacks isn't at the resolution the templates and UI areas assume."""
    if screen.shape[:2] != SCREEN_SHAPE:
        h, w = screen.shape[:2]
        log(f"WARNING: screen is {w}x{h}, expected {SCREEN_SHAPE[1]}x{SCREEN_SHAPE[0]}. "
            "Set BlueStacks to 1600 x 900 at 240 DPI or birds won't match (see README step 4).")


def hsv_in(hsv, ranges):
    """Mask of pixels whose (h, s, v) each fall inside ((h0, h1), (s0, s1), (v0, v1))."""
    mask = np.ones(hsv.shape[:2], bool)
    for i, (lo, hi) in enumerate(ranges):
        channel = hsv[..., i]
        mask &= (channel >= lo) & (channel <= hi)
    return mask


def classify(img):
    """Reduce an image to 0 = anything else, 1 = dark brown outline, 2 = gold body.

    Matching on these classes instead of raw colours ignores the floor background and
    the bright sparkles that flicker around the bird."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.int16)
    out = np.zeros(hsv.shape[:2], np.float32)
    out[hsv_in(hsv, OUTLINE_HSV)] = 1
    out[hsv_in(hsv, BODY_HSV)] = 2
    return out


def hat_mask(img):
    """Black/grey top-hat pixels: dark and unsaturated (the brown outline is saturated)."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    return (hsv[..., 2] <= HAT_MAX_VAL) & (hsv[..., 1] <= HAT_MAX_SAT)


def body_only(img):
    """Trim a hat sample down to the rows below the hat, so every sample matches on the body."""
    hat_rows = np.nonzero(hat_mask(img).sum(axis=1) >= 4)[0]
    return img[hat_rows.max() + 1:] if len(hat_rows) else img


def identify(screen, box):
    """Name the bird in `box` (x, y, w, h) by what sits on its head: a blue-purple
    wizard hat, a black top hat, or nothing. Returns (variant, blue ratio, dark ratio)."""
    x, y, w, h = box
    above = screen[max(y - HEAD_STRIP, 0):y + 3, x:x + w]
    if not above.size:
        return "gold", 0.0, 0.0
    hsv = cv2.cvtColor(above, cv2.COLOR_BGR2HSV).astype(np.int16)
    blue = hsv_in(hsv, WIZARD_HSV).mean()
    dark = hat_mask(above).mean()
    if blue >= WIZARD_MIN_BLUE:
        return "wizard", blue, dark
    return ("tophat" if dark >= TOPHAT_MIN_DARK else "gold"), blue, dark


def find_close_button(screen, close_tmpl):
    """Centre of the popup's red X button, or None if no popup is showing."""
    result = cv2.matchTemplate(screen, close_tmpl, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(result)
    if score < 0.8:
        return None
    h, w = close_tmpl.shape[:2]
    return loc[0] + w // 2, loc[1] + h // 2


def same_spot(a, b, radius=MOVED_RADIUS):
    """True if two (x, y) positions are within `radius` px: the same bird, not a new one."""
    return np.hypot(a[0] - b[0], a[1] - b[1]) <= radius


def settle_variant(first, first_pos, second, second_pos):
    """Which identify to trust when the bird is seen twice before tapping.

    The first look has the clearest view (the second often catches sparkles or the
    bird mid-hop), so if the second detection is the same bird the first name wins."""
    if first != second and same_spot(first_pos, second_pos):
        log(f"re-identified as {second} at {second_pos}; keeping {first} from the first look")
        return first
    return second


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
    return score < threshold or not same_spot(new_pos, pos)


def load_templates():
    templates = []
    for path in sorted(glob.glob(os.path.join(TEMPLATE_DIR, "*.png"))):
        name = os.path.basename(path)
        variant = variant_of(name)
        if variant is None:
            log(f"WARNING: skipping {name}: templates must be named gold, tophat or wizard, "
                "optionally with _N (e.g. tophat_2.png)")
            continue
        img = cv2.imread(path, cv2.IMREAD_COLOR)
        if variant != "gold":
            img = body_only(img)
        # The bird can face either way, so match the mirrored sprite too.
        templates.append((name, classify(img)))
        templates.append((name + " (flipped)", classify(cv2.flip(img, 1))))
    if not templates:
        sys.exit(f"No templates found in {TEMPLATE_DIR}")
    return templates


def variant_of(template_name):
    """'tophat_2.png (flipped)' -> 'tophat'; None if the name isn't gold/tophat/wizard[_N]."""
    stem = template_name.replace(" (flipped)", "").rsplit(".", 1)[0]
    m = VARIANT_RE.fullmatch(stem)
    return m.group(1).lower() if m else None


def today():
    return time.strftime("%Y-%m-%d")


def stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def load_counts():
    """Today's tap counts per variant; starts fresh on a new day."""
    try:
        with open(COUNTS_FILE) as f:
            data = json.load(f)
        if data.get("date") == today():
            return data
    except (OSError, ValueError):
        pass
    return {"date": today()}


def save_counts(counts):
    """Write to a temp file and swap it in, so a crash mid-write can't leave a half file."""
    tmp = COUNTS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(counts, f, indent=2)
    os.replace(tmp, COUNTS_FILE)


def save_shot(folder, name, screen, pos):
    """Save the part of the screen around `pos` (bird +/- CROP_MARGIN px) as folder/name."""
    x, y = int(pos[0]), int(pos[1])
    h, w = screen.shape[:2]
    crop = screen[max(y - CROP_MARGIN, 0):min(y + CROP_MARGIN, h), max(x - CROP_MARGIN, 0):min(x + CROP_MARGIN, w)]
    os.makedirs(folder, exist_ok=True)
    cv2.imwrite(os.path.join(folder, name), crop)


def prune_folder(folder, keep=KEEP_SHOTS):
    """Delete all but the newest `keep` PNGs so the folder can't grow forever."""
    files = sorted(glob.glob(os.path.join(folder, "*.png")), key=os.path.getmtime)
    for path in files[:-keep] if keep else files:
        try:
            os.remove(path)
        except OSError:
            pass
    removed = max(len(files) - keep, 0)
    if removed:
        log(f"removed {removed} old screenshots from {os.path.basename(folder)}/")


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
    variant, blue, dark = identify(screen, box)
    if VERBOSE:
        log(f"scan: best {best[0]:.2f} {best[2]} at {best[1]}; blue {blue:.2f} dark {dark:.2f} -> {variant}")
    return best[0], best[1], variant


def parse_range(text, cast=float):
    """'4-9' -> (4.0, 9.0). Exits with a readable message for anything else."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*", text or "")
    if not m:
        sys.exit(f"Bad range {text!r}: use two numbers joined by a dash, e.g. 4-9 (not a single or negative number)")
    lo, hi = cast(float(m.group(1))), cast(float(m.group(2)))
    return lo, hi


def in_active_hours(hours):
    if hours is None:
        return True
    start, end = hours
    now = time.localtime().tm_hour
    # Supports ranges that wrap past midnight, e.g. 22-6. Equal hours (9-9) mean always.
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
    p.add_argument("--hours", help="only run between these hours, e.g. 9-23 or 22-6; 9-9 means always (default: always)")
    p.add_argument("--threshold", type=float, default=0.77, help="match score needed to tap (0-1, default 0.77)")
    p.add_argument("--popup-delay", default="1.2-2.5", help="random seconds to wait before closing a hat-bird popup")
    p.add_argument("--tophat", type=int, default=10, help="top-hat birds to tap today before stopping (default 10)")
    p.add_argument("--wizard", type=int, default=5, help="wizard-hat birds to tap today before stopping (default 5)")
    p.add_argument("--idle-stop", type=float, default=20,
                   help="stop after this many minutes without a hat bird, e.g. after tapping some by hand (default 20, 0 = never)")
    p.add_argument("--serial", help="ADB device serial (default: first connected device)")
    p.add_argument("--once", action="store_true", help="scan once and exit")
    p.add_argument("--dry-run", action="store_true", help="detect but don't tap")
    p.add_argument("--verbose", action="store_true", help="log every scan's best score, template and hat ratios")
    return p


def run(args, stop=None, paused=None, on_event=None):
    """Scan/tap loop. `stop`/`paused` are threading.Events; `on_event(kind, **info)` gets
    'status', 'tap', 'done', 'idle', 'disconnected' and 'reconnected' updates."""
    global VERBOSE
    VERBOSE = args.verbose
    stop = stop or threading.Event()
    paused = paused or threading.Event()
    emit = on_event or (lambda kind, **info: None)

    interval, reaction, popup_delay = (parse_range(v) for v in (args.interval, args.reaction, args.popup_delay))
    hours = parse_range(args.hours, int) if args.hours else None
    device = Device(find_adb(), args.serial)
    templates = load_templates()
    close_tmpl = cv2.imread(CLOSE_BUTTON, cv2.IMREAD_COLOR)
    log(f"Connected to {device.serial}; {len(templates)} templates; threshold {args.threshold}")
    try:
        check_screen_size(device.screenshot())
    except (RuntimeError, subprocess.TimeoutExpired):
        pass  # the loop below retries and reports it
    for folder in (HAT_DIR, MISS_DIR):
        prune_folder(folder)
    limits = {"tophat": args.tophat, "wizard": args.wizard}
    counts = load_counts()
    adb_failures = 0
    # The game stops sending hat birds once its daily limits are hit, so a long gap means
    # they're done even if some were tapped by hand and never counted here.
    last_hat = time.monotonic()
    scans_since_hat = golds_since_hat = 0
    last_miss = None

    while not stop.is_set():
        if counts["date"] != today():
            counts = {"date": today()}
            save_counts(counts)
        emit("status", counts=counts, limits=limits)
        if all(counts.get(v, 0) >= n for v, n in limits.items()):
            progress = ", ".join(f"{v} {counts.get(v, 0)}/{n}" for v, n in limits.items())
            log(f"Daily hat-bird limits reached ({progress}). Stopping.")
            emit("done", counts=counts, limits=limits)
            break
        if args.idle_stop and time.monotonic() - last_hat >= args.idle_stop * 60:
            log(f"No hat birds in {args.idle_stop:g} minutes of watching ({scans_since_hat} scans, "
                f"{golds_since_hat} gold birds tapped); assuming today's hat birds are all collected. Stopping.")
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
            scans_since_hat += 1
            score, pos, variant = find_bird(screen, templates)
            if score >= args.threshold:
                if variant != "gold":
                    last_hat = time.monotonic()
                    scans_since_hat = golds_since_hat = 0
                    if not args.dry_run:
                        # Keep a copy so the hat check can be verified/tuned later.
                        save_shot(HAT_DIR, f"{stamp()}_{variant}.png", screen, pos)
                log(f"{variant} bird at {pos} (score {score:.2f})" + (" [dry run]" if args.dry_run else ""))
                if not args.dry_run and not stop.wait(random.uniform(*reaction)):
                    # Re-locate after the pause in case the bird moved or left.
                    first_variant, first_pos = variant, pos
                    screen = device.screenshot()
                    score, pos, variant = find_bird(screen, templates)
                    if score >= args.threshold and find_close_button(screen, close_tmpl):
                        # A menu or popup is open (maybe yours); tapping now could press
                        # something in it, and its X must not be mistaken for the bird's.
                        log("a popup is open; not tapping until it's closed")
                        last_hat = time.monotonic()  # we aren't watching for birds while blocked
                    elif score >= args.threshold:
                        variant = settle_variant(first_variant, first_pos, variant, pos)
                        # Only count taps that visibly worked: hat birds open a reward
                        # popup, gold birds disappear. Otherwise the next scan retries.
                        if variant != "gold":
                            registered = collect_hat_bird(device, templates, close_tmpl, args.threshold,
                                                          pos, stop, popup_delay)
                        else:
                            device.tap(*pos, jitter=6)
                            registered = bird_collected(device, templates, args.threshold, pos, stop)
                            button = find_close_button(device.screenshot(), close_tmpl)
                            if button:
                                # Only hat birds open a popup, so this one was misnamed.
                                # Close it now or every later scan refuses to tap.
                                close_bird_popup(device, close_tmpl, button, stop)
                                if first_variant != "gold":
                                    variant = first_variant
                                    log(f"popup appeared after a gold tap; counting it as the {variant} first seen")
                                else:
                                    log("popup appeared after a gold tap: a hat bird named gold twice; closed it, not counted")
                                    registered = False
                        if registered:
                            counts[variant] = counts.get(variant, 0) + 1
                            save_counts(counts)
                            if variant == "gold":
                                golds_since_hat += 1
                            log(f"tapped {variant}" + (f" ({counts[variant]}/{limits[variant]})" if variant in limits else ""))
                            emit("tap", variant=variant, counts=counts, limits=limits)
                        else:
                            log(f"{variant} tap didn't register (screen busy?); not counted")
                    else:
                        log("bird gone before tap")
            elif score >= args.threshold - NEAR_MISS_BAND:
                # Close but not sure: keep the screenshot so the threshold/templates can be tuned.
                # Skip repeats of the same spot (e.g. a menu icon while a menu stays open).
                if last_miss is None or not same_spot(pos, last_miss, MISS_REPEAT_RADIUS):
                    save_shot(MISS_DIR, f"{stamp()}_{score:.2f}.png", screen, pos)
                    log(f"near miss at {pos} (score {score:.2f}) - saved to near_misses/")
                last_miss = pos
            elif args.once:
                log(f"no bird (best score {score:.2f})")
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            adb_failures += 1
            last_hat = time.monotonic()  # an outage isn't a quiet game
            log(f"ADB error: {e}; retrying")
            if adb_failures == 3:
                emit("disconnected")
            if adb_failures >= 3:
                device.rediscover()
        if args.once:
            break
        stop.wait(random.uniform(*interval))


def main():
    args = build_parser().parse_args()
    if not args.dry_run and already_running():
        sys.exit("Bird Tapper is already running (console or tray). Stop that one first.")
    run(args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except SystemExit:
        raise
    except Exception:
        log("Stopped by an error:\n" + traceback.format_exc())
        raise
