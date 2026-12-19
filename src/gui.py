"""
PC Remote desktop app.

Tkinter front end over RemoteServer: shows the pairing code, lists paired
devices, and can hang up on any of them. Server callbacks arrive on worker
threads, so every UI mutation is marshalled onto the Tk thread via _ui().
"""

import ctypes
import os
import re
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox

import paths
import qrgen
import server as server_module
import updater
import version

# How often a running app looks for a new release, and how often a downloaded
# auto-update checks whether it is safe (no phone connected) to install.
UPDATE_INTERVAL_MS = 6 * 60 * 60 * 1000
FIRST_CHECK_MS = 8 * 1000
INSTALL_RETRY_MS = 60 * 1000

BG = "#0f1013"
SURFACE = "#16171c"
SURFACE_2 = "#212329"
LINE = "#2c2e36"
TEXT = "#f2f2f7"
DIM = "#8e8e93"
ACCENT = "#0a84ff"
OK = "#30d158"
WARN = "#ff9f0a"
DANGER = "#ff453a"

FONT = "Segoe UI"
MONO = "Consolas"

# The pairing code and IP addresses are hidden until "Show" is clicked, so
# they don't leak when the screen is shared (Discord, a stream, a meeting).
DOT = "\u2022"
HIDDEN_ADDRESS = "\u2022" * 3 + ".\u2022\u2022\u2022" * 3
REVEAL_SECONDS = 10      # Show hides itself again after this long
_IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}"
                   r"(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9A-Fa-f]{0,4})(?![\w:])")


def mask_addresses(text):
    """Replace every IP address in text with a fixed-width mask."""
    text = _IPV6.sub(HIDDEN_ADDRESS, text)
    return _IPV4.sub(HIDDEN_ADDRESS, text)


# Filled in once the root window exists. Tk scales point-sized fonts by itself
# once the process is DPI aware, but every explicit pixel dimension below has
# to be scaled by hand or the layout comes out cramped on a scaled display.
SCALE = 1.0


def S(n):
    return int(round(n * SCALE))


def _ago(stamp):
    if not stamp:
        return "never"
    delta = max(0, time.time() - stamp)
    if delta < 90:
        return "just now"
    if delta < 3600:
        return "%dm ago" % (delta // 60)
    if delta < 86400:
        return "%dh ago" % (delta // 3600)
    return "%dd ago" % (delta // 86400)


def _enable_dpi_awareness():
    """Must run before the first Tk window, or Windows blur-scales the app."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # per-monitor v2
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


class Button(tk.Label):
    """Flat themed button. tk.Button on Windows ignores most colour styling."""

    def __init__(self, parent, text, command, kind="normal", width=None,
                 pad=(14, 9), font_size=10, bold=False):
        palette = {
            "normal": (SURFACE_2, TEXT, "#33363f"),
            "primary": (ACCENT, "#ffffff", "#3399ff"),
            "danger": ("#3a1e1e", "#ff6961", DANGER),
            "ghost": (SURFACE, DIM, SURFACE_2),
        }[kind]
        self.bg_idle, self.fg, self.bg_hover = palette
        self.command = command
        self.enabled = True

        super().__init__(parent, text=text, bg=self.bg_idle, fg=self.fg,
                         font=(FONT, font_size, "bold" if bold else "normal"),
                         padx=S(pad[0]), pady=S(pad[1]), cursor="hand2")
        if width:
            self.configure(width=width)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._click)

    def _enter(self, _e):
        if self.enabled:
            self.configure(bg=self.bg_hover)

    def _leave(self, _e):
        self.configure(bg=self.bg_idle if self.enabled else SURFACE)

    def _click(self, _e):
        if self.enabled and self.command:
            self.command()

    def set_enabled(self, enabled):
        self.enabled = enabled
        self.configure(bg=self.bg_idle if enabled else SURFACE,
                       fg=self.fg if enabled else "#55575f",
                       cursor="hand2" if enabled else "arrow")

    def set_text(self, text):
        self.configure(text=text)


class App:
    def __init__(self):
        global SCALE
        self.root = tk.Tk()
        SCALE = self.root.winfo_fpixels("1i") / 96.0

        self.root.title("PC Remote")
        self.root.configure(bg=BG)
        self.root.geometry("%dx%d" % (S(560), S(860)))
        self.root.minsize(S(500), S(620))
        self._set_icon()

        # Code and addresses start hidden on every launch.
        self._revealed = False
        self._reveal_left = 0
        self._reveal_timer = None
        self._reveal_listeners = []
        self._log_entries = []

        self.server = server_module.RemoteServer(
            on_event=self._on_event,
            on_sessions_changed=self._on_sessions_changed)

        self._build()
        self._refresh_devices()
        self._refresh_trusted()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Updater state: the release we know about, the verified installer once
        # it is on disk, and whether a check/download is already in flight.
        self._update_release = None
        self._update_file = None
        self._update_busy = False
        self._update_token = None
        self._quitting = False
        updater.cleanup_old_versions()
        self.root.after(FIRST_CHECK_MS, self._scheduled_update_check)

        # Start listening as soon as the window is up, so the code on screen
        # is immediately usable.
        self.root.after(150, self._start_server)

    # -- infrastructure -------------------------------------------------

    def _ui(self, fn):
        """Run fn on the Tk thread."""
        try:
            self.root.after(0, fn)
        except RuntimeError:
            pass          # window already destroyed

    def _set_icon(self):
        try:
            path = paths.resource("www", "icon-180.png")
            if os.path.exists(path):
                self._icon = tk.PhotoImage(file=path)
                self.root.iconphoto(True, self._icon)
        except Exception:
            pass

    # -- layout ---------------------------------------------------------

    def _build(self):
        self._build_header()
        self._build_footer()          # claims the bottom before body expands
        body = self._build_scroll_area()
        self._body = body
        self._build_update_banner(body)
        self._build_code(body)
        self._build_connect(body)
        self._build_devices(body)
        self._build_trusted(body)
        self._build_log(body)

    def _build_scroll_area(self):
        """
        Scrolling container for the cards.

        The window is taller than some screens once every card is showing, and
        Tk will happily clip the bottom rather than complain, so the body
        scrolls instead of relying on the window being big enough.
        """
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True)

        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0, bd=0)
        canvas.pack(side="left", fill="both", expand=True)
        self._scroll_canvas = canvas

        inner = tk.Frame(canvas, bg=BG)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")

        def on_inner(_e):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def on_outer(event):
            # Keep the cards as wide as the viewport.
            canvas.itemconfigure(window, width=event.width)

        inner.bind("<Configure>", on_inner)
        canvas.bind("<Configure>", on_outer)

        def on_wheel(event):
            # The activity log scrolls itself; everything else scrolls the page.
            if getattr(self, "log", None) is not None and event.widget is self.log:
                return
            first, last = canvas.yview()
            if first <= 0.0 and last >= 1.0:
                return                      # nothing to scroll
            canvas.yview_scroll(-1 * (event.delta // 120), "units")

        self.root.bind_all("<MouseWheel>", on_wheel)

        padded = tk.Frame(inner, bg=BG)
        padded.pack(fill="both", expand=True, padx=S(16), pady=(S(12), S(10)))
        return padded

    def _card(self, parent, title=None, expand=False):
        card = tk.Frame(parent, bg=SURFACE, highlightbackground=LINE,
                        highlightthickness=1)
        card.pack(fill="both" if expand else "x", expand=expand,
                  pady=(0, S(10)))
        if title:
            tk.Label(card, text=title.upper(), bg=SURFACE, fg=DIM,
                     font=(FONT, 8, "bold")).pack(anchor="w", padx=S(14),
                                                  pady=(S(10), 0))
        return card

    def _build_header(self):
        header = tk.Frame(self.root, bg=SURFACE, height=S(60))
        header.pack(fill="x")
        header.pack_propagate(False)

        left = tk.Frame(header, bg=SURFACE)
        left.pack(side="left", padx=S(16))
        tk.Label(left, text="PC Remote", bg=SURFACE, fg=TEXT,
                 font=(FONT, 14, "bold")).pack(anchor="w")
        tk.Label(left, text="Control this PC from your iPhone", bg=SURFACE,
                 fg=DIM, font=(FONT, 8)).pack(anchor="w")

        self.status_label = tk.Label(header, text="  Starting…  ", bg=SURFACE_2,
                                     fg=DIM, font=(FONT, 9, "bold"),
                                     padx=S(9), pady=S(4))
        self.status_label.pack(side="right", padx=S(16))

    def _build_code(self, parent):
        card = self._card(parent, "Pairing code")
        inner = tk.Frame(card, bg=SURFACE)
        inner.pack(fill="x", padx=S(14), pady=(S(2), S(12)))

        self.code_label = tk.Label(inner, text="— — —   — — —", bg=SURFACE,
                                   fg=TEXT, font=(MONO, 30, "bold"))
        self.code_label.pack(anchor="w")
        self.code_label.bind("<Button-1>", lambda _e: self._set_revealed(True))

        tk.Label(inner, text="Enter this on your iPhone to connect. "
                             "It changes every time the app starts.",
                 bg=SURFACE, fg=DIM, font=(FONT, 8),
                 wraplength=S(420), justify="left").pack(anchor="w",
                                                         pady=(S(2), S(8)))
        row = tk.Frame(inner, bg=SURFACE)
        row.pack(anchor="w")
        Button(row, "New code", self._new_code,
               pad=(12, 7), font_size=9).pack(side="left")
        self.code_reveal_btn = Button(row, "Show", self._toggle_revealed,
                                      pad=(12, 7), font_size=9)
        self.code_reveal_btn.pack(side="left", padx=(S(6), 0))

    def _build_connect(self, parent):
        card = self._card(parent, "Open on your iPhone")
        inner = tk.Frame(card, bg=SURFACE)
        inner.pack(fill="x", padx=S(14), pady=(S(4), S(12)))

        self.url_entry = tk.Entry(inner, bg=SURFACE_2, fg=ACCENT,
                                  font=(MONO, 11), relief="flat",
                                  readonlybackground=SURFACE_2,
                                  highlightthickness=1,
                                  highlightbackground=LINE,
                                  insertbackground=TEXT)
        self.url_entry.pack(fill="x", ipady=S(6))
        self.url_entry.configure(state="readonly")
        self.url_entry.bind("<Button-1>", lambda _e: self._set_revealed(True))

        row = tk.Frame(inner, bg=SURFACE)
        row.pack(fill="x", pady=(S(8), 0))
        Button(row, "Copy link", self._copy_url,
               pad=(12, 7), font_size=9).pack(side="left")
        Button(row, "QR code", self._show_qr,
               pad=(12, 7), font_size=9).pack(side="left", padx=(S(6), 0))
        self.cert_btn = Button(row, "Set up certificate", self._show_cert_help,
                               pad=(12, 7), font_size=9)
        self.cert_btn.pack(side="left", padx=(S(6), 0))
        self.url_reveal_btn = Button(row, "Show", self._toggle_revealed,
                                     pad=(12, 7), font_size=9)
        self.url_reveal_btn.pack(side="left", padx=(S(6), 0))

        self.tls_note = tk.Label(inner, text="", bg=SURFACE, fg=DIM,
                                 font=(FONT, 8), wraplength=S(420),
                                 justify="left")
        self.tls_note.pack(anchor="w", pady=(S(8), 0))

        # Only appears when Windows Firewall would block the phone.
        self.fw_frame = tk.Frame(inner, bg="#2a2115",
                                 highlightbackground="#4a3a1c",
                                 highlightthickness=1)
        tk.Label(self.fw_frame,
                 text="Windows Firewall is blocking incoming connections, so "
                      "your phone cannot reach this PC.",
                 bg="#2a2115", fg=WARN, font=(FONT, 8), wraplength=S(400),
                 justify="left").pack(anchor="w", padx=S(10), pady=(S(8), S(6)))
        Button(self.fw_frame, "Allow through firewall", self._fix_firewall,
               pad=(11, 6), font_size=9).pack(anchor="w", padx=S(10),
                                              pady=(0, S(9)))

    def _build_devices(self, parent):
        card = self._card(parent, "Connected devices")
        self.devices_frame = tk.Frame(card, bg=SURFACE)
        self.devices_frame.pack(fill="x", padx=S(14), pady=(S(4), S(8)))

        row = tk.Frame(card, bg=SURFACE)
        row.pack(fill="x", padx=S(14), pady=(0, S(12)))
        self.disconnect_all_btn = Button(row, "Disconnect all",
                                         self._disconnect_all, kind="danger",
                                         pad=(12, 7), font_size=9)
        self.disconnect_all_btn.pack(side="left")

    def _build_trusted(self, parent):
        card = self._card(parent, "Trusted devices")
        self.trusted_frame = tk.Frame(card, bg=SURFACE)
        self.trusted_frame.pack(fill="x", padx=S(14), pady=(S(4), S(8)))

        row = tk.Frame(card, bg=SURFACE)
        row.pack(fill="x", padx=S(14), pady=(0, S(12)))
        self.forget_all_btn = Button(row, "Forget all", self._forget_all,
                                     kind="danger", pad=(12, 7), font_size=9)
        self.forget_all_btn.pack(side="left")

    def _build_log(self, parent):
        card = self._card(parent, "Activity")
        wrap = tk.Frame(card, bg=SURFACE)
        wrap.pack(fill="x", padx=S(14), pady=(S(6), S(12)))

        # No scrollbar widget: Tk draws it with the native light theme and
        # ignores the colours, so the wheel drives scrolling instead.
        self.log = tk.Text(wrap, bg=SURFACE_2, fg=DIM, font=(MONO, 8),
                           relief="flat", height=5, wrap="word",
                           highlightthickness=0, padx=S(8), pady=S(6),
                           cursor="arrow")
        self.log.pack(fill="x", expand=False)
        self.log.bind("<MouseWheel>",
                      lambda e: (self.log.yview_scroll(
                          -1 * (e.delta // 120), "units"), "break")[1])

        self.log.tag_configure("good", foreground=OK)
        self.log.tag_configure("warn", foreground=WARN)
        self.log.tag_configure("info", foreground=DIM)
        self.log.tag_configure("time", foreground="#55575f")
        self.log.configure(state="disabled")

    def _build_footer(self):
        footer = tk.Frame(self.root, bg=SURFACE, height=S(56))
        footer.pack(fill="x", side="bottom")
        footer.pack_propagate(False)

        inner = tk.Frame(footer, bg=SURFACE)
        inner.pack(side="left", padx=S(16), pady=S(10))
        self.power_btn = Button(inner, "Stop server", self._toggle_server,
                                kind="danger")
        self.power_btn.pack(side="left")
        Button(inner, "Settings", self._show_settings,
               kind="ghost").pack(side="left", padx=(S(6), 0))

        about = tk.Frame(footer, bg=SURFACE)
        about.pack(side="right", padx=S(16))
        link = tk.Label(about, text="Official GitHub ↗", bg=SURFACE,
                        fg=ACCENT, font=(FONT, 8, "underline"), cursor="hand2")
        link.pack(anchor="e")
        link.bind("<Button-1>", lambda _e: webbrowser.open(version.REPO_URL))
        tk.Label(about, text="v" + version.DISPLAY, bg=SURFACE, fg=DIM,
                 font=(FONT, 8)).pack(anchor="e")
        self._tooltip(link, version.REPO_URL.replace("https://", ""))

    def _tooltip(self, widget, text):
        tip = {}

        def show(_e):
            win = tk.Toplevel(widget)
            win.wm_overrideredirect(True)
            tk.Label(win, text=text, bg=SURFACE_2, fg=TEXT, font=(FONT, 8),
                     padx=S(6), pady=S(3)).pack()
            win.update_idletasks()
            x = widget.winfo_rootx() + widget.winfo_width() - win.winfo_width()
            y = widget.winfo_rooty() - win.winfo_height() - S(4)
            win.geometry("+%d+%d" % (x, y))
            tip["win"] = win

        def hide(_e):
            if tip.get("win"):
                tip.pop("win").destroy()

        widget.bind("<Enter>", show, add="+")
        widget.bind("<Leave>", hide, add="+")

    def _build_update_banner(self, parent):
        """Hidden until a newer release turns up."""
        card = self._card(parent)
        card.configure(highlightbackground=ACCENT)
        inner = tk.Frame(card, bg=SURFACE)
        inner.pack(fill="x", padx=S(14), pady=S(12))

        self.update_title = tk.Label(inner, text="", bg=SURFACE, fg=TEXT,
                                     font=(FONT, 10, "bold"), anchor="w")
        self.update_title.pack(anchor="w", fill="x")
        self.update_detail = tk.Label(inner, text="", bg=SURFACE, fg=DIM,
                                      font=(FONT, 8), wraplength=S(420),
                                      justify="left", anchor="w")
        self.update_detail.pack(anchor="w", fill="x", pady=(S(2), S(8)))

        row = tk.Frame(inner, bg=SURFACE)
        row.pack(anchor="w")
        self.update_btn = Button(row, "Install update", self._install_update,
                                 kind="primary", pad=(12, 7), font_size=9)
        self.update_btn.pack(side="left")
        Button(row, "What's new", self._open_release_page, kind="ghost",
               pad=(12, 7), font_size=9).pack(side="left", padx=(S(6), 0))

        card.pack_forget()
        self.update_card = card

    def _show_update_banner(self, title, detail, button=True):
        self.update_title.configure(text=title)
        self.update_detail.configure(text=detail)
        self.update_btn.set_enabled(button and updater.can_apply())
        if not self.update_card.winfo_ismapped():
            later = [w for w in self._body.winfo_children()
                     if w is not self.update_card]
            self.update_card.pack(fill="x", pady=(0, S(10)),
                                  before=later[0] if later else None)

    # -- server callbacks -----------------------------------------------

    def _on_event(self, level, message):
        self._ui(lambda: self._append_log(level, message))

    def _on_sessions_changed(self):
        def refresh():
            self._refresh_devices()
            self._refresh_trusted()
        self._ui(refresh)

    def _append_log(self, level, message):
        entry = (time.strftime("%H:%M:%S "), level, message)
        self._log_entries.append(entry)
        # Keep the buffer bounded during long sessions.
        if len(self._log_entries) > 300:
            del self._log_entries[:100]
            self._render_log()
            return
        self.log.configure(state="normal")
        self._insert_log_entry(entry)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _insert_log_entry(self, entry):
        stamp, level, message = entry
        self.log.insert("end", stamp, "time")
        self.log.insert("end", self._shown(message) + "\n", level)

    def _render_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        for entry in self._log_entries:
            self._insert_log_entry(entry)
        self.log.see("end")
        self.log.configure(state="disabled")

    # -- hiding the code and addresses ------------------------------------

    def _shown(self, text):
        """text as it may appear on screen right now."""
        return text if self._revealed else mask_addresses(text)

    def _toggle_revealed(self):
        self._set_revealed(not self._revealed)

    def _set_revealed(self, revealed):
        if self._reveal_timer:
            self.root.after_cancel(self._reveal_timer)
            self._reveal_timer = None
        if revealed:
            # Showing again (say, clicking the code) restarts the countdown.
            self._reveal_left = REVEAL_SECONDS
            self._reveal_tick()
        else:
            self._set_reveal_labels("Show")
        if revealed == self._revealed:
            return
        self._revealed = revealed
        self._refresh_state()
        self._render_log()
        for listener in list(self._reveal_listeners):
            listener()

    def _set_reveal_labels(self, text):
        self.code_reveal_btn.set_text(text)
        self.url_reveal_btn.set_text(text)

    def _reveal_tick(self):
        """Count down on the Hide buttons, then hide again."""
        if self._reveal_left <= 0:
            self._reveal_timer = None
            self._set_revealed(False)
            return
        self._set_reveal_labels("Hide (%d)" % self._reveal_left)
        self._reveal_left -= 1
        self._reveal_timer = self.root.after(1000, self._reveal_tick)

    def _on_reveal_change(self, win, listener):
        """Call listener when Show/Hide is used, while win is open."""
        self._reveal_listeners.append(listener)
        win.bind("<Destroy>", lambda e: (
            e.widget is win and listener in self._reveal_listeners
            and self._reveal_listeners.remove(listener)), add="+")
        listener()

    # -- actions --------------------------------------------------------

    def _start_server(self):
        ok, message = self.server.start()
        if not ok:
            self._append_log("warn", message)
            messagebox.showerror("PC Remote", message, parent=self.root)
        self._refresh_state()
        if ok:
            self._check_firewall()

    def _toggle_server(self):
        if self.server.running:
            count = len(self.server.pairing.list_sessions())
            if count and not messagebox.askyesno(
                    "PC Remote",
                    "Stop the server and disconnect %d device(s)?" % count,
                    parent=self.root):
                return
            self.server.stop()
        else:
            self._start_server()
        self._refresh_state()

    def _new_code(self):
        self.server.pairing.rotate_code()
        self._refresh_state()

    def _check_firewall(self):
        """Probe in the background; netsh takes a moment and blocks the UI."""
        def probe():
            ok = server_module.firewall_rule_ok(self.server.port)
            self._ui(lambda: self._show_firewall_warning(not ok))
        threading.Thread(target=probe, daemon=True).start()

    def _show_firewall_warning(self, show):
        if show and self.server.running:
            self.fw_frame.pack(fill="x", pady=(S(10), 0))
        else:
            self.fw_frame.pack_forget()

    def _make_shortcut(self):
        """Put a launcher on the Desktop so this feels like a normal app."""
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        try:
            import ctypes.wintypes
            buf = ctypes.create_unicode_buffer(ctypes.wintypes.MAX_PATH)
            # CSIDL_DESKTOPDIRECTORY follows OneDrive folder redirection.
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0,
                                                      buf) == 0:
                desktop = buf.value
        except Exception:
            pass
        ok, message = server_module.create_shortcut(
            os.path.join(desktop, "PC Remote.lnk"))
        self._append_log("good" if ok else "warn",
                         "Shortcut added to your Desktop" if ok else message)

    def _fix_firewall(self):
        ok, message = server_module.request_firewall_rule(self.server.port)
        self._append_log("good" if ok else "warn", message)
        if ok:
            self._show_firewall_warning(False)

    def _copy_url(self):
        url = self.server.primary_url()
        if not url:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(url)
        self._append_log("info", "Link copied to the clipboard")

    def _disconnect_all(self):
        if not self.server.pairing.revoke_all("disconnected from the PC"):
            self._append_log("info", "No devices are connected")

    def _disconnect(self, token, label):
        self.server.pairing.revoke(token, "disconnected from the PC")
        self._append_log("info", "Disconnected %s" % label)

    # -- rendering ------------------------------------------------------

    def _refresh_state(self):
        running = self.server.running

        self.status_label.configure(
            text="  ● Running  " if running else "  ● Stopped  ",
            fg=OK if running else DANGER)
        self.power_btn.set_text("Stop server" if running else "Start server")
        self.code_label.configure(
            text=self._pretty_code() if running else "— — —   — — —",
            cursor="" if self._revealed or not running else "hand2")

        url = self.server.primary_url()
        self.url_entry.configure(state="normal")
        self.url_entry.delete(0, "end")
        self.url_entry.insert(0, self._shown(url) if url else "not listening")
        self.url_entry.configure(state="readonly")

        if running and self.server.tls_enabled:
            self.tls_note.configure(
                text="Encrypted with a certificate generated on this PC. "
                     "Safari warns the first time — either tap through it, "
                     "or use Set up certificate to remove it for good.",
                fg=DIM)
            self.cert_btn.set_enabled(bool(self.server.cert_url()))
        elif running:
            self.tls_note.configure(
                text="TLS is off. Traffic is unencrypted — only do this on a "
                     "network you trust.", fg=WARN)
            self.cert_btn.set_enabled(False)
        else:
            self.tls_note.configure(text="", fg=DIM)
            self.cert_btn.set_enabled(False)

        self._refresh_devices()
        self._refresh_trusted()

    def _pretty_code(self):
        code = self.server.pairing.code
        if not self._revealed:
            code = DOT * len(code)
        return "  ".join([" ".join(code[:3]), " ".join(code[3:])])

    def _refresh_devices(self):
        for child in self.devices_frame.winfo_children():
            child.destroy()

        sessions = (self.server.pairing.list_sessions()
                    if self.server.running else [])

        if not sessions:
            tk.Label(self.devices_frame,
                     text="Nothing connected yet.\n"
                          "Open the link on your iPhone and enter the code.",
                     bg=SURFACE, fg=DIM, font=(FONT, 8), justify="left"
                     ).pack(anchor="w", pady=S(4))
            self.disconnect_all_btn.set_enabled(False)
            return

        self.disconnect_all_btn.set_enabled(True)
        for info in sorted(sessions, key=lambda s: s["created"]):
            self._device_row(info)

    def _refresh_trusted(self):
        for child in self.trusted_frame.winfo_children():
            child.destroy()

        devices = self.server.trust.list_devices()
        if not self.server.config.get("allow_trusted", True):
            tk.Label(self.trusted_frame,
                     text="Turned off in Settings — every device "
                          "must enter the pairing code each time.",
                     bg=SURFACE, fg=DIM, font=(FONT, 8), justify="left"
                     ).pack(anchor="w", pady=S(4))
            self.forget_all_btn.set_enabled(bool(devices))
            return

        if not devices:
            tk.Label(self.trusted_frame,
                     text="None yet. Tick “Remember this iPhone” on the "
                          "phone when you enter the code, and it "
                          "will not ask again.",
                     bg=SURFACE, fg=DIM, font=(FONT, 8), justify="left"
                     ).pack(anchor="w", pady=S(4))
            self.forget_all_btn.set_enabled(False)
            return

        self.forget_all_btn.set_enabled(True)
        for device in sorted(devices, key=lambda d: d.get("created", 0)):
            self._trusted_row(device)

    def _trusted_row(self, device):
        row = tk.Frame(self.trusted_frame, bg=SURFACE_2,
                       highlightbackground=LINE, highlightthickness=1)
        row.pack(fill="x", pady=S(2))

        left = tk.Frame(row, bg=SURFACE_2)
        left.pack(side="left", padx=S(10), pady=S(7))
        tk.Label(left, text="✓  " + device.get("label", "Device"),
                 bg=SURFACE_2, fg=TEXT,
                 font=(FONT, 9, "bold")).pack(anchor="w")
        tk.Label(left, text="%s · last used %s"
                 % (self._shown(device.get("address", "?")),
                    _ago(device.get("last_seen", 0))),
                 bg=SURFACE_2, fg=DIM, font=(FONT, 8)).pack(anchor="w")

        Button(row, "Forget",
               lambda d=device: self._forget(d), kind="danger",
               pad=(10, 6), font_size=8).pack(side="right", padx=S(8))

    def _forget(self, device):
        self.server.trust.forget(device["id"])
        self._append_log("info", "Forgot %s — it will need the code again"
                         % device.get("label", "device"))

    def _forget_all(self):
        count = self.server.trust.count()
        if not count:
            return
        if not messagebox.askyesno(
                "PC Remote",
                "Forget %d trusted device(s)? They will have to enter "
                "the pairing code next time."
                % count, parent=self.root):
            return
        self.server.trust.forget_all()
        self._append_log("info", "Forgot %d trusted device(s)" % count)

    def _device_row(self, info):
        row = tk.Frame(self.devices_frame, bg=SURFACE_2,
                       highlightbackground=LINE, highlightthickness=1)
        row.pack(fill="x", pady=S(2))

        left = tk.Frame(row, bg=SURFACE_2)
        left.pack(side="left", padx=S(10), pady=S(7))

        dot = "●" if info["live"] else "○"
        tk.Label(left, text="%s  %s" % (dot, info["label"]), bg=SURFACE_2,
                 fg=OK if info["live"] else DIM,
                 font=(FONT, 9, "bold")).pack(anchor="w")
        tk.Label(left, text="%s · %s" % (self._shown(info["address"]),
                                         "active" if info["live"] else "idle"),
                 bg=SURFACE_2, fg=DIM, font=(FONT, 8)).pack(anchor="w")

        Button(row, "Disconnect",
               lambda t=info["token"], n=info["label"]: self._disconnect(t, n),
               kind="danger", pad=(10, 6), font_size=8
               ).pack(side="right", padx=S(8))

    # -- dialogs --------------------------------------------------------

    def _modal(self, title, width, height):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        w, h = S(width), S(height)
        self.root.update_idletasks()
        x = self.root.winfo_x() + (self.root.winfo_width() - w) // 2
        y = self.root.winfo_y() + (self.root.winfo_height() - h) // 3
        win.geometry("%dx%d+%d+%d" % (w, h, max(x, 0), max(y, 0)))
        win.grab_set()
        return win

    def _qr_canvas(self, parent, text, target_px):
        """A scannable QR code for text, drawn as squares on a white field."""
        matrix = qrgen.encode(text)
        quiet = 4                       # light border scanners need
        cells = len(matrix) + quiet * 2
        cell = max(2, S(target_px) // cells)
        side = cells * cell
        canvas = tk.Canvas(parent, width=side, height=side, bg="#ffffff",
                           highlightthickness=0, bd=0)
        for y, row in enumerate(matrix):
            for x, dark in enumerate(row):
                if dark:
                    x0, y0 = (x + quiet) * cell, (y + quiet) * cell
                    canvas.create_rectangle(x0, y0, x0 + cell, y0 + cell,
                                            fill="#000000", width=0)
        return canvas

    def _show_qr(self):
        url = self.server.primary_url()
        if not url:
            messagebox.showinfo("PC Remote", "Start the server first.",
                                parent=self.root)
            return
        win = self._modal("Scan to connect", 380, 470)

        tk.Label(win, text="Scan with your phone's camera", bg=BG, fg=TEXT,
                 font=(FONT, 12, "bold")).pack(pady=(S(18), S(3)))
        tk.Label(win, text="Then tap the link that appears to open PC Remote.",
                 bg=BG, fg=DIM, font=(FONT, 8)).pack()

        self._qr_canvas(win, url, 290).pack(pady=(S(14), S(10)))
        url_label = tk.Label(win, text="", bg=BG, fg=ACCENT, font=(MONO, 10))
        url_label.pack()
        self._on_reveal_change(
            win, lambda: url_label.configure(text=self._shown(url)))

        Button(win, "Done", win.destroy, kind="primary").pack(
            side="bottom", pady=S(16))

    def _show_cert_help(self):
        url = self.server.cert_url()
        if not url:
            return
        win = self._modal("Set up certificate", 470, 400)

        tk.Label(win, text="Remove the Safari warning", bg=BG, fg=TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w", padx=S(20),
                                               pady=(S(18), S(3)))
        tk.Label(win, text="Optional, and only needed once per iPhone.",
                 bg=BG, fg=DIM, font=(FONT, 8)).pack(anchor="w", padx=S(20))

        tk.Label(win, text="On your iPhone, open this address:", bg=BG,
                 fg=TEXT, font=(FONT, 9)).pack(anchor="w", padx=S(20),
                                               pady=(S(16), S(5)))

        entry = tk.Entry(win, bg=SURFACE_2, fg=ACCENT, font=(MONO, 12),
                         relief="flat", readonlybackground=SURFACE_2,
                         highlightthickness=1, highlightbackground=LINE)
        entry.pack(fill="x", padx=S(20), ipady=S(7))
        entry.bind("<Button-1>", lambda _e: self._set_revealed(True))

        def show_url():
            entry.configure(state="normal")
            entry.delete(0, "end")
            entry.insert(0, self._shown(url))
            entry.configure(state="readonly")

        self._on_reveal_change(win, show_url)

        tk.Label(win,
                 text="That page walks you through installing and trusting "
                      "the certificate. It is served without encryption on "
                      "purpose — it only hands out the public certificate, "
                      "never the pairing code.",
                 bg=BG, fg=DIM, font=(FONT, 8), wraplength=S(420),
                 justify="left").pack(anchor="w", padx=S(20), pady=(S(12), 0))

        tk.Label(win,
                 text="Prefer to skip it? Just tap Show Details → "
                      "Visit this website in Safari. The connection is "
                      "encrypted either way.",
                 bg=BG, fg=DIM, font=(FONT, 8), wraplength=S(420),
                 justify="left").pack(anchor="w", padx=S(20), pady=(S(8), 0))

        row = tk.Frame(win, bg=BG)
        row.pack(side="bottom", fill="x", padx=S(20), pady=S(16))

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(url)

        Button(row, "Copy address", copy).pack(side="left")
        Button(row, "Open here", lambda: webbrowser.open(url),
               kind="ghost").pack(side="left", padx=(S(6), 0))
        Button(row, "Done", win.destroy, kind="primary").pack(side="right")

    def _show_settings(self):
        win = self._modal("Settings", 430, 695)
        cfg = self.server.config

        tk.Label(win, text="Settings", bg=BG, fg=TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w", padx=S(20),
                                               pady=(S(18), S(12)))

        port_var = tk.StringVar(value=str(cfg.get("port", 8787)))
        tls_var = tk.BooleanVar(value=bool(cfg.get("use_tls", True)))
        natural_var = tk.BooleanVar(value=bool(cfg.get("natural_scroll", True)))
        power_var = tk.BooleanVar(value=bool(cfg.get("allow_power", True)))
        trusted_var = tk.BooleanVar(value=bool(cfg.get("allow_trusted", True)))
        startup_var = tk.BooleanVar(value=server_module.autostart_enabled())
        speed_var = tk.DoubleVar(value=float(cfg.get("pointer_speed", 1.0)))
        check_var = tk.BooleanVar(value=bool(cfg.get("check_updates", True)))
        auto_var = tk.BooleanVar(value=bool(cfg.get("auto_update", False)))

        box = tk.Frame(win, bg=BG)
        box.pack(fill="x", padx=S(20))

        tk.Label(box, text="Port", bg=BG, fg=DIM,
                 font=(FONT, 8)).pack(anchor="w")
        tk.Entry(box, textvariable=port_var, bg=SURFACE_2, fg=TEXT,
                 font=(MONO, 10), relief="flat", width=10,
                 insertbackground=TEXT, highlightthickness=1,
                 highlightbackground=LINE).pack(anchor="w", ipady=S(4),
                                                pady=(S(2), S(12)))

        def checkbox(label, var, note=None):
            tk.Checkbutton(box, text=label, variable=var, bg=BG, fg=TEXT,
                           selectcolor=SURFACE_2, activebackground=BG,
                           activeforeground=TEXT, font=(FONT, 9),
                           highlightthickness=0, borderwidth=0,
                           anchor="w").pack(anchor="w", fill="x")
            if note:
                tk.Label(box, text=note, bg=BG, fg=DIM, font=(FONT, 8),
                         wraplength=S(360), justify="left").pack(
                             anchor="w", padx=(S(22), 0), pady=(0, S(6)))

        checkbox("Encrypt with TLS", tls_var,
                 "Turning this off sends everything in the clear.")
        checkbox("Natural scrolling", natural_var,
                 "Content follows your fingers, like on the phone.")
        checkbox("Allow sleep, restart and shut down", power_var)
        checkbox("Let devices stay trusted", trusted_var,
                 "Off means every phone types the code every time.")
        checkbox("Start with Windows", startup_var,
                 "So the phone can reach the PC without you opening this first.")

        tk.Label(box, text="Pointer speed", bg=BG, fg=DIM,
                 font=(FONT, 8)).pack(anchor="w", pady=(S(6), 0))
        tk.Scale(box, from_=0.3, to=3.0, resolution=0.1, orient="horizontal",
                 variable=speed_var, bg=BG, fg=TEXT, troughcolor=SURFACE_2,
                 highlightthickness=0, borderwidth=0, sliderrelief="flat",
                 activebackground=ACCENT, font=(FONT, 7)).pack(fill="x")

        def save():
            try:
                port = int(port_var.get())
                if not 1024 <= port <= 65534:
                    raise ValueError
            except ValueError:
                messagebox.showerror(
                    "PC Remote",
                    "Port must be a number between 1024 and 65534.", parent=win)
                return

            needs_restart = (port != cfg.get("port")
                             or tls_var.get() != cfg.get("use_tls"))
            cfg.update({
                "port": port,
                "use_tls": tls_var.get(),
                "natural_scroll": natural_var.get(),
                "allow_power": power_var.get(),
                "allow_trusted": trusted_var.get(),
                "pointer_speed": round(speed_var.get(), 2),
                "check_updates": check_var.get(),
                "auto_update": auto_var.get(),
            })
            server_module.save_config(cfg)

            if startup_var.get() != server_module.autostart_enabled():
                ok_start, msg = server_module.set_autostart(startup_var.get())
                self._append_log("good" if ok_start else "warn", msg)

            win.destroy()
            if auto_var.get() and self._update_release:
                self._start_download(auto=True)

            if needs_restart and self.server.running:
                self._append_log("info", "Restarting to apply settings…")
                self.server.stop()
                self._start_server()
            else:
                self._refresh_state()

        tk.Label(box, text="Desktop shortcut", bg=BG, fg=DIM,
                 font=(FONT, 8)).pack(anchor="w", pady=(S(10), S(3)))
        Button(box, "Add to Desktop", self._make_shortcut,
               pad=(12, 7), font_size=9).pack(anchor="w")

        tk.Label(box, text="Updates  ·  you have v%s" % version.DISPLAY,
                 bg=BG, fg=DIM, font=(FONT, 8)).pack(anchor="w",
                                                    pady=(S(14), S(3)))
        official = tk.Label(box, text="Official download: "
                            + version.REPO_URL.replace("https://", ""),
                            bg=BG, fg=ACCENT, font=(FONT, 8, "underline"),
                            cursor="hand2")
        official.pack(anchor="w", pady=(0, S(4)))
        official.bind("<Button-1>",
                      lambda _e: webbrowser.open(version.REPO_URL))
        checkbox("Check for updates automatically", check_var)
        checkbox("Install updates automatically", auto_var,
                 "Downloads in the background and installs when no phone is "
                 "connected. The app restarts itself afterwards.")
        Button(box, "Check now", lambda: self._check_updates(manual=True),
               pad=(12, 7), font_size=9).pack(anchor="w", pady=(S(4), 0))

        row = tk.Frame(win, bg=BG)
        row.pack(side="bottom", fill="x", padx=S(20), pady=S(16))
        Button(row, "Cancel", win.destroy, kind="ghost").pack(side="left")
        Button(row, "Save", save, kind="primary").pack(side="right")

    # -- updates --------------------------------------------------------

    def _scheduled_update_check(self):
        if self.server.config.get("check_updates", True):
            self._check_updates(manual=False)
        self.root.after(UPDATE_INTERVAL_MS, self._scheduled_update_check)

    def _check_updates(self, manual):
        if self._update_busy:
            return
        self._update_busy = True
        if manual:
            self._append_log("info", "Checking for updates…")

        def work():
            try:
                release, token = updater.check(self._update_token)
                error = None
            except updater.UpdateError as exc:
                release, token, error = None, None, str(exc)
            except Exception as exc:          # never let a check kill the app
                release, token, error = None, None, "Update check failed: %s" % exc
            self._ui(lambda: self._on_checked(release, token, error, manual))

        threading.Thread(target=work, daemon=True).start()

    def _on_checked(self, release, token, error, manual):
        self._update_busy = False
        if error:
            # A background check failing (offline, not signed in) isn't news.
            if manual:
                self._append_log("warn", error)
                messagebox.showwarning("PC Remote", error, parent=self.root)
            return
        self._update_token = token
        if not release:
            if manual:
                self._append_log("good", "You have the latest version (v%s)"
                                 % version.DISPLAY)
                messagebox.showinfo("PC Remote", "You're up to date (v%s)."
                                    % version.DISPLAY, parent=self.root)
            return

        known = self._update_release
        self._update_release = release
        if not known or known.tag != release.tag:
            self._update_file = None
            self._append_log("info", "Version %s is available" % version.display(release.version))

        if not updater.can_apply():
            self._show_update_banner(
                "Version %s is available" % version.display(release.version),
                "You're running from source. Pull the latest code with git "
                "to update.", button=False)
        elif self.server.config.get("auto_update", False):
            self._start_download(auto=True)
        else:
            self._show_update_banner(
                "Version %s is available" % version.display(release.version),
                "You have v%s. Installing restarts PC Remote, which briefly "
                "disconnects any phone." % version.DISPLAY)

    def _open_release_page(self):
        if self._update_release and self._update_release.page_url:
            webbrowser.open(self._update_release.page_url)

    def _install_update(self):
        if not self._update_release:
            return
        count = len(self.server.pairing.list_sessions())
        if count and not messagebox.askyesno(
                "PC Remote",
                "Installing restarts PC Remote and disconnects %d device(s). "
                "Continue?" % count, parent=self.root):
            return
        self._start_download(auto=False)

    def _start_download(self, auto):
        release = self._update_release
        if not release or not updater.can_apply():
            return
        if self._update_file and os.path.exists(self._update_file):
            self._apply_when_ready(auto)
            return
        if self._update_busy:
            return
        self._update_busy = True
        installed = paths.is_installed()
        self._show_update_banner("Downloading version %s…" % version.display(release.version),
                                 "Starting…", button=False)

        def progress(done, total):
            if total:
                text = "%.1f of %.1f MB" % (done / 1048576, total / 1048576)
            else:
                text = "%.1f MB" % (done / 1048576)
            self._ui(lambda: self.update_detail.configure(text=text))

        def work():
            try:
                path = updater.download(release, self._update_token,
                                        installed, progress)
                error = None
            except updater.UpdateError as exc:
                path, error = None, str(exc)
            except Exception as exc:
                path, error = None, "Download failed: %s" % exc
            self._ui(lambda: self._on_downloaded(path, error, auto))

        threading.Thread(target=work, daemon=True).start()

    def _on_downloaded(self, path, error, auto):
        self._update_busy = False
        release = self._update_release
        if error:
            self._append_log("warn", error)
            self._show_update_banner(
                "Version %s is available" % version.display(release.version),
                "The last attempt failed: %s" % error)
            return
        self._update_file = path
        self._append_log("good", "Version %s downloaded and verified"
                         % version.display(release.version))
        self._apply_when_ready(auto)

    def _apply_when_ready(self, auto):
        """Auto-updates wait until no phone is connected; manual ones don't."""
        if self._quitting:
            return
        release = self._update_release
        if auto and self.server.pairing.list_sessions():
            self._show_update_banner(
                "Version %s is ready" % version.display(release.version),
                "It will install by itself once no phone is connected, or "
                "install it now.")
            self.root.after(INSTALL_RETRY_MS,
                            lambda: self._apply_when_ready(True))
            return
        self._apply_update()

    def _apply_update(self):
        release = self._update_release
        self._append_log("info", "Installing version %s…" % version.display(release.version))
        # Free the port and the exe before the new version takes over.
        self.server.stop()
        try:
            updater.apply(self._update_file, paths.is_installed())
        except Exception as exc:
            message = str(exc) if isinstance(exc, updater.UpdateError) else (
                "Couldn't start the update: %s" % exc)
            updater.log("apply failed: %r" % exc)
            self._append_log("warn", message)
            messagebox.showerror("PC Remote", message, parent=self.root)
            self._start_server()
            return
        self._quitting = True
        self.root.destroy()

    # -- lifecycle ------------------------------------------------------

    def _on_close(self):
        if self.server.running and self.server.pairing.list_sessions():
            if not messagebox.askyesno(
                    "PC Remote", "Quit and disconnect every device?",
                    parent=self.root):
                return
        self.server.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


_instance_mutex = None


def main():
    if os.name != "nt":
        print("PC Remote controls Windows, so it needs to run on Windows.")
        return 1
    _enable_dpi_awareness()
    # Lets the installer see that the app is running and wait for it to close.
    global _instance_mutex
    try:
        _instance_mutex = ctypes.windll.kernel32.CreateMutexW(
            None, False, "PCRemote.AppMutex")
    except Exception:
        _instance_mutex = None
    App().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
