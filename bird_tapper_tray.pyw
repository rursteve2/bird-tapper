"""System-tray version of bird_tapper.py: no console, counts in the tray tooltip,
Windows notifications for hat birds. Takes the same options, e.g.

    pythonw bird_tapper_tray.pyw --tophat 10 --wizard 5
"""
import ctypes
import os
import threading

import pystray
from PIL import Image

import bird_tapper as bt

NAMES = {"tophat": "Top hat", "wizard": "Wizard"}


def progress_text(counts, limits):
    hats = " · ".join(f"{NAMES[v]} {counts.get(v, 0)}/{n}" for v, n in limits.items())
    return f"{hats} · Gold {counts.get('gold', 0)}"


def already_running():
    """Hold a named Windows mutex for the life of the process; a second copy finds it taken."""
    global _mutex
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "BirdTapperTray")
    return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS


def main():
    if already_running():
        return  # one tray icon only; the running copy keeps going
    args = bt.build_parser().parse_args()
    stop, paused = threading.Event(), threading.Event()
    icon_img = Image.open(os.path.join(bt.TEMPLATE_DIR, "gold.png"))

    def toggle_pause(icon, item):
        if paused.is_set():
            paused.clear()
        else:
            paused.set()
        icon.title = "Bird Tapper (paused)" if paused.is_set() else "Bird Tapper"

    def quit_app(icon, item):
        stop.set()
        icon.stop()

    icon = pystray.Icon(
        "bird_tapper",
        icon_img,
        "Bird Tapper: starting…",
        menu=pystray.Menu(
            pystray.MenuItem("Pause", toggle_pause, checked=lambda item: paused.is_set()),
            pystray.MenuItem("Open log", lambda icon, item: os.startfile(bt.LOG_FILE)),
            pystray.MenuItem("Quit", quit_app),
        ),
    )

    def on_event(kind, counts=None, limits=None, variant=None):
        if kind == "status":
            icon.title = ("Bird Tapper (paused)\n" if paused.is_set() else "Bird Tapper\n") + progress_text(counts, limits)
        elif kind == "tap" and variant in limits:
            icon.notify(f"{NAMES[variant]} bird tapped ({counts[variant]}/{limits[variant]})", "Bird Tapper")
        elif kind == "done":
            icon.notify(f"Daily limits reached, stopping.\n{progress_text(counts, limits)}", "Bird Tapper")
        elif kind == "idle":
            icon.notify(f"No hat birds for a while; today's look done. Stopping.\n{progress_text(counts, limits)}", "Bird Tapper")
        elif kind == "disconnected":
            icon.notify("Lost connection to BlueStacks; retrying.", "Bird Tapper")
        elif kind == "reconnected":
            icon.notify("Reconnected to BlueStacks.", "Bird Tapper")

    def worker(icon):
        icon.visible = True
        try:
            bt.run(args, stop, paused, on_event)
        except BaseException as e:  # includes sys.exit() from setup errors
            bt.log(f"Stopped: {e}")
            icon.notify(f"Stopped: {e}", "Bird Tapper")
        # Leave the final notification up briefly before removing the icon.
        stop.wait(8)
        icon.stop()

    icon.run(setup=worker)


if __name__ == "__main__":
    main()
