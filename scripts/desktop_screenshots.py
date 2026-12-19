"""
Retakes the PC window in the README pictures:

- docs/screenshots/desktop-app.png: the PC window next to its QR code and
  Settings windows, on the README's dark blue backdrop.
- docs/screenshots/hero.png: the banner's PC window is swapped for a fresh
  one, everywhere the phone in front of it doesn't cover it. The phones and
  the text are left as they are.

    python scripts/desktop_screenshots.py           # writes both PNGs
    python scripts/desktop_screenshots.py --keep    # also keeps the raw shots

Runs the real Tk window with a fake server, so nothing listens on the network
and no real data appears: one demo phone and a placeholder link, shown hidden
the way the app starts (the demo host names are masked like real addresses),
and the activity log blurred. The QR code only holds https://your-pc:8787/.
Needs Pillow (requirements-dev.txt) and a Windows desktop at 150% scaling,
which the pictures were made at; the windows flash up briefly while they are
photographed.

phone-screens.png, game-controller.png and the phones in hero.png are made
from the phone app, by hand.
"""

import os
import sys
import tempfile
import time
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
SHOTS = os.path.join(ROOT, "docs", "screenshots")
OUT_FILE = os.path.join(SHOTS, "desktop-app.png")
HERO_FILE = os.path.join(SHOTS, "hero.png")
# Where the PC window sits in hero.png, and the phone that overlaps it.
HERO_WINDOW = (1150, 150, 560, 900)       # x, y, width, height
HERO_PHONE_SEARCH = 1600                  # the phone's left edge is right of this
sys.path.insert(0, SRC)

from PIL import Image, ImageDraw, ImageFilter, ImageGrab  # noqa: E402

import gui  # noqa: E402
import updater  # noqa: E402

DEMO_URL = "https://your-pc:8787/"
DEMO_ADDR = "phone-address"  # placeholder, and blurred anyway
DEMO_CODE = "606962"
# The window shows an update banner: "NEW is available, you have OLD".
NEW_VERSION = gui.version.__version__
OLD_VERSION = "1.1.2"


# ── Demo data in place of the real server ──

class _Pairing:
    code = DEMO_CODE

    def list_sessions(self):
        return [{"token": "t", "label": "iPhone (Safari)", "address": DEMO_ADDR,
                 "live": True, "created": 1}]

    def rotate_code(self):
        pass


class _Trust:
    def list_devices(self):
        return [{"id": "d", "label": "iPhone (Safari)", "address": DEMO_ADDR,
                 "created": 1, "last_seen": time.time() - 60}]

    def count(self):
        return 1


class _FakeServer:
    def __init__(self, on_event=None, on_sessions_changed=None):
        self.running = False
        self.tls_enabled = True
        self.port = 8787
        self.config = {"port": 8787, "use_tls": True, "natural_scroll": True,
                       "allow_power": True, "allow_trusted": True,
                       "pointer_speed": 1.0, "check_updates": True,
                       "auto_update": False}
        self.pairing = _Pairing()
        self.trust = _Trust()

    def start(self):
        self.running = True
        return True, ""

    def stop(self):
        self.running = False

    def primary_url(self):
        return DEMO_URL if self.running else None

    def cert_url(self):
        return "http://your-pc:8788/cert"


# ── Capturing the windows ──

def _walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _walk(child)


def _sensitive(win):
    """Widgets showing the link, an address or the activity log."""
    for w in _walk(win):
        if isinstance(w, tk.Text):
            yield w
        elif isinstance(w, tk.Entry):
            if "your-pc" in w.get():
                yield w
        else:
            try:
                text = w.cget("text")
            except tk.TclError:
                continue
            if DEMO_ADDR in text or DEMO_URL in text:
                yield w


def _grab(win, bottom_widget=None):
    """Photograph a window's client area, blurring anything sensitive."""
    win.update()
    time.sleep(0.4)
    win.update()
    x, y = win.winfo_rootx(), win.winfo_rooty()
    w, h = win.winfo_width(), win.winfo_height()
    img = ImageGrab.grab((x, y, x + w, y + h), all_screens=True)

    # Widgets scrolled out of sight are still "mapped"; stop at the footer.
    bottom = bottom_widget.winfo_rooty() - y if bottom_widget else h
    for wid in _sensitive(win):
        if not wid.winfo_ismapped():
            continue
        bx, by = wid.winfo_rootx() - x, wid.winfo_rooty() - y
        box = (max(bx, 0), max(by, 0),
               min(bx + wid.winfo_width(), w), min(by + wid.winfo_height(), bottom))
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        img.paste(img.crop(box).filter(ImageFilter.GaussianBlur(9)), box[:2])
    return img.convert("RGB")


def capture():
    """Returns images of the main window, the main window for the hero
    (no update banner), and the QR and Settings windows."""
    gui.version.DISPLAY = gui.version.display(OLD_VERSION)
    gui.server_module.RemoteServer = _FakeServer
    # The demo names aren't IP addresses; mask them as the app masks real ones.
    real_mask = gui.mask_addresses
    gui.mask_addresses = lambda text: real_mask(text).replace(
        "your-pc", gui.HIDDEN_ADDRESS).replace(DEMO_ADDR, gui.HIDDEN_ADDRESS)
    gui.App._check_firewall = lambda self: None
    gui.App._scheduled_update_check = lambda self: None
    updater.cleanup_old_versions = lambda: None
    updater.can_apply = lambda: True

    gui._enable_dpi_awareness()
    app = gui.App()
    root = app.root
    root.geometry("%dx%d+40+40" % (gui.S(560), gui.S(896)))
    root.attributes("-topmost", True)
    shots = {}
    footer = app.power_btn.master.master

    def modal():
        return [w for w in root.winfo_children()
                if isinstance(w, tk.Toplevel) and w.winfo_ismapped()][-1]

    def beside(win):
        win.attributes("-topmost", True)
        win.geometry("+%d+40" % (root.winfo_rootx() + root.winfo_width() + 60))

    def fill():
        app._show_update_banner(
            "Version %s is available" % gui.version.display(NEW_VERSION),
            "You have v%s. Installing restarts PC Remote, which briefly "
            "disconnects any phone." % gui.version.display(OLD_VERSION))
        for level, msg in (("good", "Listening on " + DEMO_URL),
                           ("good", "iPhone (Safari) connected from " + DEMO_ADDR),
                           ("info", "Trusted iPhone (Safari)")):
            app._append_log(level, msg)
        app._refresh_devices()
        app._refresh_trusted()
        root.after(800, shoot_main)

    def shoot_main():
        shots["main"] = _grab(root, footer)
        # The hero's window has no update banner and is a little taller.
        app.update_card.pack_forget()
        root.geometry("%dx%d" % (gui.S(560), gui.S(900)))
        root.after(800, shoot_hero)

    def shoot_hero():
        shots["hero"] = _grab(root, footer)
        app._show_qr()
        root.after(800, shoot_qr)

    def shoot_qr():
        win = modal()
        beside(win)
        shots["qr"] = _grab(win)
        win.destroy()
        app._show_settings()
        root.after(800, shoot_settings)

    def shoot_settings():
        win = modal()
        beside(win)
        shots["settings"] = _grab(win)
        win.destroy()
        root.destroy()

    root.after(1200, fill)
    root.mainloop()
    return shots["main"], shots["hero"], shots["qr"], shots["settings"]


# ── Composing the picture ──

def _backdrop(w, h):
    base = Image.new("RGB", (w, h), (14, 16, 22))
    glow = Image.new("RGB", (w, h), (22, 44, 90))
    mask = Image.new("L", (w, h), 0)
    cx, cy, r = w, int(h * 0.35), int(w * 0.85)
    ImageDraw.Draw(mask).ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(w // 5))
    return Image.composite(glow, base, mask)


def _place(canvas, img, x, y, radius=16):
    w, h = img.size
    shadow = Image.new("L", canvas.size, 0)
    ImageDraw.Draw(shadow).rounded_rectangle(
        (x, y + 14, x + w, y + h + 14), radius, fill=170)
    shadow = shadow.filter(ImageFilter.GaussianBlur(26))
    canvas.paste(Image.new("RGB", canvas.size, (0, 0, 0)), (0, 0), shadow)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=255)
    canvas.paste(img, (x, y), mask)


def compose(main, qr, settings):
    margin, gap = 110, 80
    width = margin * 2 + main.width + qr.width + settings.width + gap * 2
    height = main.height + margin * 2
    canvas = _backdrop(width, height)
    _place(canvas, main, margin, margin)
    x = margin + main.width + gap
    _place(canvas, qr, x, margin + (main.height - qr.height) // 2)
    x += qr.width + gap
    _place(canvas, settings, x, margin + (main.height - settings.height) // 2)
    return canvas


def patch_hero(window):
    """Paste a new PC window into hero.png, behind the phone that overlaps it."""
    hero = Image.open(HERO_FILE).convert("RGB")
    x0, y0, w, h = HERO_WINDOW
    window = window.resize((w, h), Image.LANCZOS)

    # The phone's dark frame marks where the window stops on each row.
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, w - 1, h - 1), 11, fill=255)
    for row in range(h):
        y = y0 + row
        for x in range(HERO_PHONE_SEARCH, x0 + w):
            if sum(hero.getpixel((x, y))) < 40:
                draw.line((x - x0 - 1, row, w, row), fill=0)
                break
    hero.paste(window, (x0, y0), mask)
    return hero


def main():
    main_img, hero_img, qr_img, settings_img = capture()
    if "--keep" in sys.argv:
        keep = tempfile.mkdtemp(prefix="pcremote-shots-")
        for name, img in (("main", main_img), ("hero-window", hero_img),
                          ("qr", qr_img), ("settings", settings_img)):
            img.save(os.path.join(keep, name + ".png"))
        print("Raw shots in", keep)
    picture = compose(main_img, qr_img, settings_img)
    picture.save(OUT_FILE, optimize=True)
    print("Wrote %s (%dx%d)" % (OUT_FILE, *picture.size))
    hero = patch_hero(hero_img)
    hero.save(HERO_FILE, optimize=True)
    print("Wrote %s (%dx%d)" % (HERO_FILE, *hero.size))


if __name__ == "__main__":
    main()
