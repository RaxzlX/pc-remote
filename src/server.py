"""
iPhone -> Windows remote control server.

Exposes RemoteServer, which the desktop app starts and stops. Transport is
HTTPS with a locally generated certificate; access requires the pairing code
shown in the desktop window, which is regenerated every launch.
"""

import base64
import ctypes
import hashlib
import json
import os
import socket
import ssl
import struct
import subprocess
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import paths
import security
import tlscert
import winput
import wscreen
import xpad

HERE = os.path.dirname(os.path.abspath(__file__))
WWW = paths.resource("www")
CERT_DIR = paths.data("certs")
CONFIG_PATH = paths.data("config.json")
DEVICES_PATH = paths.data("devices.json")

WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

DEFAULT_CONFIG = {
    "port": 8787,
    "use_tls": True,
    "pointer_speed": 1.0,
    "scroll_speed": 1.0,
    "natural_scroll": True,
    "allow_power": True,
    "allow_trusted": True,
    "check_updates": True,
    "auto_update": False,
}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                stored = json.load(fh)
            cfg.update({k: v for k, v in stored.items() if k in DEFAULT_CONFIG})
        except Exception:
            pass
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump({k: cfg.get(k, v) for k, v in DEFAULT_CONFIG.items()},
                      fh, indent=2)
    except Exception:
        pass


FIREWALL_RULE = "PC Remote (iPhone)"


def _no_window():
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return startup


def firewall_rule_ok(port):
    """
    True when an inbound rule already covers our ports.

    Windows silently drops connections from the phone until one exists, which
    is far and away the most common reason this app appears not to work.
    """
    try:
        result = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule",
             "name=%s" % FIREWALL_RULE],
            capture_output=True, text=True, timeout=10,
            startupinfo=_no_window())
    except Exception:
        return True         # can't tell; don't nag the user
    if result.returncode != 0:
        return False
    # The rule can linger from an older port; make sure it still matches.
    return str(port) in (result.stdout or "")


def request_firewall_rule(port):
    """
    Ask Windows for the rule, elevating via UAC.

    Returns (ok, message). The user sees a consent prompt; declining is a
    normal outcome, not an error worth shouting about.
    """
    ports = "%d,%d" % (port, port + 1)
    command = (
        'netsh advfirewall firewall delete rule name="{name}" >nul 2>&1 & '
        'netsh advfirewall firewall add rule name="{name}" dir=in '
        'action=allow protocol=TCP localport={ports} profile=private'
    ).format(name=FIREWALL_RULE, ports=ports)

    try:
        shell32 = ctypes.WinDLL("shell32")
        shell32.ShellExecuteW.restype = ctypes.c_void_p
        result = shell32.ShellExecuteW(
            None, "runas", "cmd.exe", "/c " + command, None, 0)
    except Exception as exc:
        return False, "Could not run the firewall command: %s" % exc

    # ShellExecuteW returns >32 on success; 5 means the user said no.
    code = int(result or 0)
    if code == 5:
        return False, "Firewall change was declined"
    if code <= 32:
        return False, "Windows refused to run the firewall command (%d)" % code
    return True, "Firewall rule added for ports %s" % ports


def _startup_shortcut_path():
    appdata = os.environ.get("APPDATA") or os.path.expanduser(r"~\AppData\Roaming")
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu",
                        "Programs", "Startup", "PC Remote.lnk")


def autostart_enabled():
    return os.path.exists(_startup_shortcut_path())


def set_autostart(enabled):
    """
    Put a shortcut in the Startup folder, or take it away.

    The Startup folder is used rather than a registry Run key because the user
    can see it, and remove it themselves without going near regedit.
    """
    link = _startup_shortcut_path()
    if not enabled:
        try:
            if os.path.exists(link):
                os.remove(link)
            return True, "PC Remote will no longer start with Windows"
        except Exception as exc:
            return False, "Could not remove the startup entry: %s" % exc

    ok, message = create_shortcut(link)
    if not ok:
        return False, "Could not create the startup entry: %s" % message
    return True, "PC Remote will start with Windows"


def create_shortcut(link):
    """Write a .lnk at `link` that launches this app, frozen or not."""
    target, args = paths.launcher_target()
    icon = paths.resource("icon.ico")

    def quote(text):
        return "'%s'" % text.replace("'", "''")

    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut(%s);"
        "$s.TargetPath = %s;"
        "%s"
        "$s.WorkingDirectory = %s;"
        "%s"
        "$s.Description = 'Control this PC from your iPhone';"
        "$s.Save()"
    ) % (quote(link), quote(target),
         ("$s.Arguments = %s;" % quote(args)) if args else "",
         quote(paths.app_dir()),
         # A frozen exe carries its own icon; the bundled .ico lives in a
         # temp folder that disappears, so only point at it from source.
         ("$s.IconLocation = %s;" % quote(icon))
         if os.path.exists(icon) and not paths.is_frozen() else "")

    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=25,
            startupinfo=_no_window())
    except Exception as exc:
        return False, str(exc)
    if result.returncode != 0:
        return False, (result.stderr or "").strip()[:120]
    return True, "Shortcut created"


def lan_addresses():
    """Best-guess list of addresses the phone can reach, most likely first."""
    found = []
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        found.append(sock.getsockname()[0])
    except Exception:
        pass
    finally:
        sock.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None,
                                       socket.AF_INET):
            addr = info[4][0]
            if addr not in found and not addr.startswith("127."):
                found.append(addr)
    except Exception:
        pass
    return found


# ── WebSocket framing ───────────────────────────────────────────────────

OP_CONT, OP_TEXT, OP_BIN, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class WSClosed(Exception):
    pass


class WebSocket:
    def __init__(self, rfile, wfile):
        self.rfile = rfile
        self.wfile = wfile
        self._wlock = threading.Lock()
        self.closed = False

    def _read_exact(self, n):
        data = self.rfile.read(n)
        if data is None or len(data) < n:
            raise WSClosed()
        return data

    def _read_frame(self):
        b1, b2 = self._read_exact(2)
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._read_exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._read_exact(8))[0]
        if length > 8 * 1024 * 1024:
            raise WSClosed()
        mask = self._read_exact(4) if masked else None
        payload = self._read_exact(length) if length else b""
        if mask:
            payload = bytes(payload[i] ^ mask[i % 4] for i in range(len(payload)))
        return fin, opcode, payload

    def receive(self):
        while True:
            fin, opcode, payload = self._read_frame()
            if opcode == OP_CLOSE:
                raise WSClosed()
            if opcode == OP_PING:
                self._send_frame(OP_PONG, payload)
                continue
            if opcode == OP_PONG:
                continue
            if fin:
                return opcode, payload

            first_op = opcode
            chunks = [payload]
            while True:
                fin2, op2, pay2 = self._read_frame()
                if op2 == OP_CLOSE:
                    raise WSClosed()
                if op2 in (OP_PING, OP_PONG):
                    if op2 == OP_PING:
                        self._send_frame(OP_PONG, pay2)
                    continue
                if op2 != OP_CONT:
                    raise WSClosed()
                chunks.append(pay2)
                if fin2:
                    return first_op, b"".join(chunks)

    def _send_frame(self, opcode, payload):
        if self.closed:
            return
        n = len(payload)
        if n < 126:
            header = struct.pack("!BB", 0x80 | opcode, n)
        elif n < 65536:
            header = struct.pack("!BBH", 0x80 | opcode, 126, n)
        else:
            header = struct.pack("!BBQ", 0x80 | opcode, 127, n)
        with self._wlock:
            if self.closed:
                return
            try:
                self.wfile.write(header + payload)
                self.wfile.flush()
            except Exception:
                self.closed = True
                raise WSClosed()

    def send_text(self, text):
        self._send_frame(OP_TEXT, text.encode("utf-8"))

    def send_binary(self, data):
        self._send_frame(OP_BIN, data)

    def close(self):
        try:
            self._send_frame(OP_CLOSE, b"")
        except Exception:
            pass
        self.closed = True


# ── Per-connection controller ───────────────────────────────────────────

SYS_ACTIONS = {
    "lock": winput.lock_workstation,
    "sleep": winput.sleep_pc,
    "monitor_off": winput.monitor_off,
    "monitor_on": winput.monitor_on,
    "signout": winput.sign_out,
    "shutdown": lambda: winput.shutdown(10),
    "restart": lambda: winput.restart(10),
    "cancel": winput.cancel_shutdown,
}


class Controller:
    """Handles one phone's command stream."""

    def __init__(self, ws, app, token):
        self.ws = ws
        self.app = app
        self.token = token
        self.alive = True
        self.stream_on = False
        self.stream_width = 1100
        self.stream_quality = 50
        self.stream_fps = 12
        self.grabber = None
        self.wants_disconnect = False
        # Zoomed-in view the phone is looking at, normalised to the desktop.
        self.region = (0.0, 0.0, 1.0, 1.0)
        # Flow control: the phone acks each frame it has drawn. Only a couple
        # are allowed in flight, so frames never pile up in socket buffers
        # and the picture stays live instead of drifting seconds behind.
        self.credits = 2
        self.credit_event = threading.Event()
        # Keys and buttons the Game controller is holding down.
        self.gamepad = winput.GamePad()
        # Virtual Xbox controller, plugged in while the phone is in Xbox mode.
        self.xbox = None
        self.xbox_lock = threading.Lock()

    @property
    def config(self):
        return self.app.config

    def handle(self, message):
        parts = message.split("|")
        cmd = parts[0]

        def num(i, default=0.0):
            try:
                return float(parts[i])
            except (IndexError, ValueError):
                return default

        if cmd == "m":
            speed = self.config.get("pointer_speed", 1.0)
            winput.move_relative(num(1) * speed, num(2) * speed)

        elif cmd == "a":
            winput.move_absolute(num(1), num(2))

        elif cmd == "md":
            winput.mouse_down(parts[1] if len(parts) > 1 else "left")

        elif cmd == "mu":
            winput.mouse_up(parts[1] if len(parts) > 1 else "left")

        elif cmd == "mc":
            winput.click(parts[1] if len(parts) > 1 else "left",
                         int(num(2, 1)) or 1)

        elif cmd == "sc":
            # The phone sends raw finger deltas: positive means the finger
            # moved down / right. Windows' two wheel axes disagree about
            # sign -- a positive WHEEL scrolls up (content moves down) while
            # a positive HWHEEL scrolls right (content moves left) -- so
            # "content follows the finger" needs a flip on X but not on Y.
            speed = self.config.get("scroll_speed", 1.0)
            dy = num(1) * speed
            dx = num(2) * speed
            if self.config.get("natural_scroll", True):
                dx = -dx
            else:
                dy = -dy
            winput.scroll(dy, dx)

        elif cmd == "zm":
            winput.zoom(num(1))

        elif cmd == "kt":
            winput.tap(parts[1])

        elif cmd == "kd":
            winput.key_down(parts[1])

        elif cmd == "ku":
            winput.key_up(parts[1])

        elif cmd == "gk":
            # Game controller button: gk|<key>|1 presses, gk|<key>|0 lets go.
            self.gamepad.set(parts[1] if len(parts) > 1 else "", num(2) > 0)

        elif cmd == "gku":
            self.gamepad.release_all()

        elif cmd == "xp":
            # xp|on plugs a virtual Xbox controller in, xp|off unplugs it.
            on = len(parts) > 1 and parts[1] == "on"
            threading.Thread(target=self._set_xbox, args=(on,), daemon=True).start()

        elif cmd == "xs":
            # Full controller state: buttons, triggers 0..255, sticks -32768..32767.
            pad = self.xbox
            if pad is not None:
                pad.update(*(int(num(i)) for i in range(1, 8)))

        elif cmd == "gl":
            # Game look: raw mouse movement, already scaled on the phone.
            dx = min(max(num(1), -2000.0), 2000.0)
            dy = min(max(num(2), -2000.0), 2000.0)
            winput.move_relative(dx, dy)

        elif cmd == "hk":
            winput.hotkey(*[k for k in parts[1].split(",") if k])

        elif cmd == "tx":
            # Text may legitimately contain '|', so rejoin everything after
            # the command instead of trusting the split.
            winput.type_text(message.split("|", 1)[1])

        elif cmd == "bs":
            for _ in range(min(int(num(1, 1)), 200)):
                winput.tap("backspace")

        elif cmd == "sys":
            action = SYS_ACTIONS.get(parts[1] if len(parts) > 1 else "")
            if action and self.config.get("allow_power", True):
                threading.Thread(target=self._safe, args=(action,),
                                 daemon=True).start()

        elif cmd == "vol":
            winput.set_volume(num(1))

        elif cmd == "mute":
            winput.toggle_mute()

        elif cmd == "run":
            winput.open_target(message.split("|", 1)[1])

        elif cmd == "clipset":
            winput.set_clipboard(message.split("|", 1)[1])

        elif cmd == "clipget":
            self.ws.send_text("clip|" + winput.get_clipboard())

        elif cmd == "sv":
            self.set_stream(num(1) > 0)

        elif cmd == "svq":
            self.stream_width = int(min(max(num(1, 1100), 320), 2560))
            self.stream_quality = int(min(max(num(2, 50), 15), 90))
            self.stream_fps = int(min(max(num(3, 12), 1), 30))

        elif cmd == "svr":
            x0, y0, x1, y1 = (min(max(num(i), 0.0), 1.0) for i in (1, 2, 3, 4))
            if x1 - x0 < 0.01 or y1 - y0 < 0.01:
                x0, y0, x1, y1 = 0.0, 0.0, 1.0, 1.0
            self.region = (x0, y0, x1, y1)

        elif cmd == "fa":
            self.credits = min(self.credits + 1, 2)
            self.credit_event.set()

        elif cmd == "wins":
            self.ws.send_text("wins|" + json.dumps(winput.list_windows()))

        elif cmd == "winfocus":
            winput.focus_window(int(num(1)))

        elif cmd == "winclose":
            winput.close_window(int(num(1)))

        elif cmd == "snap":
            winput.window_action(parts[1] if len(parts) > 1 else "",
                                 int(num(2)) or None)

        elif cmd == "vd":
            winput.virtual_desktop(parts[1] if len(parts) > 1 else "")

        elif cmd == "awake":
            winput.set_keep_awake(num(1) > 0)

        elif cmd == "p":
            self.ws.send_text("p|" + (parts[1] if len(parts) > 1 else ""))

        elif cmd == "bye":
            # Phone tapped Disconnect: drop the session, not just the socket.
            self.wants_disconnect = True
            self.alive = False
            raise WSClosed()

    @staticmethod
    def _safe(fn):
        try:
            fn()
        except Exception:
            traceback.print_exc()

    def status_loop(self):
        while self.alive:
            try:
                vol = winput.get_volume()
                payload = {
                    "vol": vol["level"],
                    "muted": vol["muted"],
                    "win": winput.foreground_window_title()[:70],
                    "pil": wscreen.HAVE_PIL,
                    "awake": winput.keep_awake_on(),
                }
                payload.update(winput.system_stats())
                self.ws.send_text("st|" + json.dumps(payload))
            except WSClosed:
                self.alive = False
                return
            except Exception:
                pass
            for _ in range(15):
                if not self.alive:
                    return
                time.sleep(0.1)

    def set_stream(self, on):
        if on and not self.stream_on:
            self.stream_on = True
            self.credits = 2
            threading.Thread(target=self.stream_loop, daemon=True).start()
            threading.Thread(target=self.cursor_loop, daemon=True).start()
        elif not on:
            self.stream_on = False
            self.credit_event.set()

    @staticmethod
    def _cursor_norm():
        vx, vy, vw, vh = winput.virtual_screen()
        cx, cy = winput.cursor_pos()
        nx = min(max((cx - vx) / float(max(vw, 1)), 0.0), 1.0)
        ny = min(max((cy - vy) / float(max(vh, 1)), 0.0), 1.0)
        return nx, ny

    def cursor_loop(self):
        """Report the pointer ~30x a second so the phone can draw it live."""
        last = None
        while self.alive and self.stream_on:
            try:
                pos = self._cursor_norm()
                if pos != last:
                    last = pos
                    self.ws.send_text("cur|%.5f|%.5f" % pos)
            except WSClosed:
                return
            except Exception:
                pass
            time.sleep(0.033)

    def stream_loop(self):
        full = wscreen.Grabber()
        detail = wscreen.Grabber()
        self.grabber = full
        count = 0
        try:
            while self.alive and self.stream_on:
                # Wait for the phone to catch up before sending more.
                while self.credits <= 0 and self.alive and self.stream_on:
                    self.credit_event.clear()
                    if not self.credit_event.wait(1.5):
                        self.credits = 1          # an ack got lost; carry on
                if not (self.alive and self.stream_on):
                    return
                self.credits -= 1

                start = time.time()
                try:
                    region = self.region
                    zoomed = region != (0.0, 0.0, 1.0, 1.0)
                    # When zoomed, mostly send the visible area at full
                    # sharpness, with a whole-desktop frame every so often
                    # so panning around never reveals a stale picture.
                    send_full = (not zoomed) or count % 4 == 0
                    count += 1
                    if not wscreen.HAVE_PIL:
                        send_full, width = True, 640
                    elif send_full and zoomed:
                        width = min(self.stream_width, 1280)
                    else:
                        width = self.stream_width
                    if send_full:
                        region = (0.0, 0.0, 1.0, 1.0)
                    data, mime, w, h = wscreen.capture(
                        full if send_full else detail, width,
                        self.stream_quality, region)
                    nx, ny = self._cursor_norm()
                    q = lambda v: int(round(v * 65535))
                    header = struct.pack(
                        "!BHHBHHHHHH", 2, w, h,
                        1 if mime == "image/jpeg" else 2,
                        q(region[0]), q(region[1]), q(region[2]), q(region[3]),
                        q(nx), q(ny))
                    self.ws.send_binary(header + data)
                except WSClosed:
                    return
                except Exception:
                    traceback.print_exc()
                    time.sleep(0.5)
                    continue
                target = 1.0 / (self.stream_fps if wscreen.HAVE_PIL else 2)
                delay = target - (time.time() - start)
                if delay > 0:
                    time.sleep(delay)
        finally:
            full.close()
            detail.close()
            self.grabber = None

    def _set_xbox(self, on):
        with self.xbox_lock:
            if not on:
                self._set_xbox_off_locked()
                return
            if self.xbox is None:
                try:
                    self.xbox = xpad.XboxPad()
                except xpad.XboxPadError as exc:
                    self._reply("xp|err|%s" % exc)
                    return
                except Exception:
                    traceback.print_exc()
                    self._reply("xp|err|failed")
                    return
            if self.alive:
                self._reply("xp|ok")
            else:
                self._set_xbox_off_locked()

    def _set_xbox_off_locked(self):
        pad, self.xbox = self.xbox, None
        if pad is not None:
            pad.close()

    def _reply(self, text):
        try:
            self.ws.send_text(text)
        except Exception:
            pass

    def stop(self):
        self.alive = False
        self.stream_on = False
        self.gamepad.release_all()
        with self.xbox_lock:
            self._set_xbox_off_locked()
        self.credit_event.set()


# ── HTTP handler ────────────────────────────────────────────────────────

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".webmanifest": "application/manifest+json",
    ".json": "application/json",
}

# Served without a session, because the phone needs them before it can pair.
PUBLIC_FILES = {"/index.html", "/app.js", "/style.css",
                "/manifest.webmanifest", "/icon-180.png", "/icon-512.png"}


class Handler(BaseHTTPRequestHandler):
    server_version = "PCRemote/2.0"
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    @property
    def app(self):
        return self.server.app

    def log_message(self, fmt, *args):
        pass

    def handle_one_request(self):
        # A browser that rejects the certificate, or an http:// probe against
        # the TLS port, shows up as a handshake/reset error rather than a
        # request. Those are routine here, so keep them out of the log.
        try:
            super().handle_one_request()
        except (ssl.SSLError, ConnectionResetError, ConnectionAbortedError,
                socket.timeout, TimeoutError):
            self.close_connection = True

    # -- helpers --------------------------------------------------------

    def _client_address(self):
        return self.client_address[0]

    def _session_from_request(self, query):
        token = (query.get("t") or [None])[0]
        if not token:
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                token = auth[7:]
        return self.app.pairing.validate(token), token

    def _send(self, code, body=b"", ctype="text/plain; charset=utf-8",
              extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, code, payload):
        self._send(code, json.dumps(payload), "application/json")

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if length <= 0 or length > 64 * 1024:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    # -- routes ---------------------------------------------------------

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        path = urlparse(self.path).path

        if path == "/pair":
            body = self._read_json()
            agent = self.headers.get("User-Agent", "")
            address = self._client_address()
            token, error, wait = self.app.pairing.try_pair(
                body.get("code"), address, agent)
            if not token:
                self._send_json(401, {"ok": False, "error": error,
                                      "wait": int(wait)})
                return

            reply = {"ok": True, "token": token}
            if body.get("remember") and self.app.config.get("allow_trusted", True):
                label = security.describe_agent(agent)
                reply["device"] = self.app.trust.remember(label, address)
                self.app.on_event("good", "%s is now a trusted device" % label)
            self._send_json(200, reply)
            return

        if path == "/trust":
            # A remembered device swapping its long-lived token for a session.
            if not self.app.config.get("allow_trusted", True):
                self._send_json(403, {"ok": False,
                                      "error": "Trusted devices are turned off."})
                return

            address = self._client_address()
            wait = self.app.pairing.lockout_remaining(address)
            if wait > 0:
                self._send_json(429, {"ok": False, "wait": int(wait),
                                      "error": "Too many attempts."})
                return

            body = self._read_json()
            device = self.app.trust.verify(body.get("device"))
            if not device:
                # Treat a bad device token like a bad code so the same
                # lockout covers both doors.
                self.app.pairing._register_failure(address)
                self._send_json(401, {"ok": False,
                                      "error": "This device is no longer trusted."})
                return

            agent = self.headers.get("User-Agent", "")
            token = self.app.pairing.create_session(address, agent,
                                                    device.get("label"))
            self.app.on_event("good", "%s reconnected as a trusted device"
                              % device.get("label", "Device"))
            self._send_json(200, {"ok": True, "token": token})
            return

        if path == "/untrust":
            body = self._read_json()
            if body.get("device"):
                self.app.trust.forget_token(body["device"])
            self._send_json(200, {"ok": True})
            return

        if path == "/unpair":
            _session, token = self._session_from_request(
                parse_qs(urlparse(self.path).query))
            body = self._read_json()
            if token:
                self.app.pairing.revoke(token, "disconnected from the phone")
            # Hanging up from the phone is a full sign-out: drop the trust too,
            # otherwise the app would silently let itself straight back in.
            if body.get("device"):
                self.app.trust.forget_token(body["device"])
            self._send_json(200, {"ok": True})
            return

        self._send(404, "not found")

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/ws":
            session, token = self._session_from_request(query)
            if not session:
                self._send(401, "not paired")
                return
            self._do_websocket(token)
            return

        # Trust bootstrap: these must be reachable before pairing.
        if path == "/ca.crt":
            self._send(200, self.app.certs.ca_der(),
                       "application/x-x509-ca-cert",
                       {"Content-Disposition": 'attachment; filename="pcremote-ca.crt"'})
            return

        if path == "/cert.mobileconfig":
            self._send(200, self.app.certs.mobileconfig(),
                       "application/x-apple-aspen-config",
                       {"Content-Disposition": 'attachment; filename="pcremote.mobileconfig"'})
            return

        if path == "/session":
            session, _ = self._session_from_request(query)
            self._send_json(200 if session else 401, {"paired": bool(session)})
            return

        if path == "/":
            path = "/index.html"

        if path not in PUBLIC_FILES:
            self._send(404, "not found")
            return

        target = os.path.normpath(os.path.join(WWW, path.lstrip("/")))
        if not target.startswith(WWW) or not os.path.isfile(target):
            self._send(404, "not found")
            return

        with open(target, "rb") as fh:
            body = fh.read()
        ext = os.path.splitext(target)[1].lower()
        self._send(200, body, MIME.get(ext, "application/octet-stream"))

    # -- websocket ------------------------------------------------------

    def _do_websocket(self, token):
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or (self.headers.get("Upgrade") or "").lower() != "websocket":
            self._send(400, "expected websocket upgrade")
            return

        accept = base64.b64encode(
            hashlib.sha1(key.encode() + WS_GUID).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()

        self.close_connection = True
        try:
            self.connection.settimeout(90)
        except Exception:
            pass

        ws = WebSocket(self.rfile, self.wfile)
        controller = Controller(ws, self.app, token)

        def hang_up():
            controller.stop()
            ws.close()
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass

        self.app.pairing.attach(token, hang_up)
        threading.Thread(target=controller.status_loop, daemon=True).start()

        try:
            while True:
                opcode, payload = ws.receive()
                if opcode != OP_TEXT:
                    continue
                try:
                    controller.handle(payload.decode("utf-8", "replace"))
                except WSClosed:
                    raise
                except Exception:
                    traceback.print_exc()
        except (WSClosed, OSError, socket.timeout, ValueError):
            pass
        finally:
            controller.stop()
            ws.close()
            if controller.wants_disconnect:
                self.app.pairing.revoke(token, "disconnected from the phone")
            else:
                self.app.pairing.detach(token)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, app, ssl_context):
        self.app = app
        self.ssl_context = ssl_context
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = self.socket.accept()
        if self.ssl_context:
            # Cap the handshake so a stalled client cannot wedge the accept
            # loop; the timeout is cleared again for the request itself.
            sock.settimeout(15)
            try:
                sock = self.ssl_context.wrap_socket(sock, server_side=True)
            except (ssl.SSLError, OSError) as exc:
                try:
                    sock.close()
                except Exception:
                    pass
                raise OSError("tls handshake failed") from exc
            sock.settimeout(None)
        return sock, addr

    def handle_error(self, request, client_address):
        pass


# ── Certificate helper (plain HTTP) ─────────────────────────────────────
#
# Fetching the trust profile over HTTPS would trip the very warning the
# profile exists to remove, so this second listener serves it unencrypted.
# It only ever exposes the public CA certificate, which is not a secret --
# no control endpoints and no pairing state live here.

CERT_PAGE = """<!DOCTYPE html>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trust PC Remote</title>
<style>
 body{margin:0;padding:32px 22px;background:#000;color:#f2f2f7;
      font:16px/1.5 -apple-system,system-ui,sans-serif}
 h1{font-size:22px;margin:0 0 6px}
 p{color:#8e8e93;margin:0 0 22px}
 a.btn{display:block;background:#0a84ff;color:#fff;text-decoration:none;
       text-align:center;padding:16px;border-radius:13px;font-weight:600;
       margin-bottom:26px}
 ol{padding-left:22px;margin:0} li{margin-bottom:12px}
 b{color:#f2f2f7} code{background:#212329;padding:2px 6px;border-radius:5px;
   font-size:14px}
 .done{margin-top:26px;padding:14px;background:#16171c;border-radius:12px;
       font-size:14px;color:#8e8e93}
</style>
<h1>Trust this PC</h1>
<p>One-time setup so your iPhone accepts the encrypted connection
   without warnings.</p>
<a class="btn" href="/cert.mobileconfig">Download the profile</a>
<ol>
 <li>Tap <b>Download the profile</b>, then <b>Allow</b>.</li>
 <li>Open <b>Settings</b>. Near the top, tap
     <b>Profile Downloaded</b>, then <b>Install</b> (top right)
     and enter your passcode.</li>
 <li>Go to <b>Settings &rsaquo; General &rsaquo; About &rsaquo;
     Certificate Trust Settings</b>.</li>
 <li>Turn <b>on</b> the switch next to <code>PC Remote Local CA</code>.</li>
</ol>
<div class="done">Now open <b>__URL__</b> in Safari and enter the pairing
 code shown on your PC.</div>
"""


class _CertHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlparse(self.path).path
        certs = self.server.certs

        if path == "/cert.mobileconfig":
            self._send(200, certs.mobileconfig(),
                       "application/x-apple-aspen-config",
                       {"Content-Disposition":
                        'attachment; filename="pcremote.mobileconfig"'})
        elif path == "/ca.crt":
            self._send(200, certs.ca_der(), "application/x-x509-ca-cert",
                       {"Content-Disposition":
                        'attachment; filename="pcremote-ca.crt"'})
        elif path == "/":
            page = CERT_PAGE.replace("__URL__", self.server.main_url)
            self._send(200, page, "text/html; charset=utf-8")
        else:
            self._send(404, "not found", "text/plain")


class _CertServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, certs, main_url):
        self.certs = certs
        self.main_url = main_url
        super().__init__(addr, _CertHandler)

    def handle_error(self, request, client_address):
        pass


# ── Public facade ───────────────────────────────────────────────────────

class RemoteServer:
    def __init__(self, on_event=None, on_sessions_changed=None):
        self.config = load_config()
        self.on_event = on_event or (lambda level, msg: None)
        self.pairing = security.PairingManager(
            on_change=on_sessions_changed or (lambda: None),
            on_event=self.on_event)
        self.trust = security.TrustStore(
            DEVICES_PATH, on_change=on_sessions_changed or (lambda: None))
        self.certs = tlscert.CertBundle(CERT_DIR)
        self._httpd = None
        self._thread = None
        self._cert_httpd = None
        self._cert_thread = None
        self.addresses = []
        self.tls_enabled = False

    @property
    def running(self):
        return self._httpd is not None

    @property
    def port(self):
        return int(self.config.get("port", 8787))

    @property
    def cert_port(self):
        return self.port + 1

    def urls(self):
        scheme = "https" if self.tls_enabled else "http"
        return ["%s://%s:%d/" % (scheme, addr, self.port)
                for addr in self.addresses]

    def primary_url(self):
        urls = self.urls()
        return urls[0] if urls else ""

    def cert_url(self):
        if not self.addresses or not self.tls_enabled:
            return ""
        return "http://%s:%d/" % (self.addresses[0], self.cert_port)

    def _start_cert_helper(self):
        if self._cert_httpd or not self.tls_enabled:
            return
        try:
            self._cert_httpd = _CertServer(("0.0.0.0", self.cert_port),
                                           self.certs, self.primary_url())
        except OSError:
            # Non-fatal: the profile is still reachable over HTTPS after
            # tapping through the warning once.
            self._cert_httpd = None
            self.on_event("warn", "Certificate helper port %d unavailable"
                          % self.cert_port)
            return
        self._cert_thread = threading.Thread(
            target=self._cert_httpd.serve_forever,
            kwargs={"poll_interval": 0.3}, daemon=True)
        self._cert_thread.start()

    def _stop_cert_helper(self):
        httpd, self._cert_httpd = self._cert_httpd, None
        if httpd:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:
                pass
        if self._cert_thread:
            self._cert_thread.join(timeout=3)
            self._cert_thread = None

    def start(self):
        """Returns (ok, message). Safe to call when already running."""
        if self.running:
            return True, "already running"

        self.addresses = lan_addresses()
        if not self.addresses:
            self.on_event("warn", "No LAN address found - is Wi-Fi connected?")

        ssl_context = None
        if self.config.get("use_tls", True):
            try:
                cert_path, key_path, regenerated = self.certs.ensure(
                    self.addresses + ["127.0.0.1"], ["localhost"],
                    on_progress=lambda m: self.on_event("info", m))
                ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ssl_context.load_cert_chain(cert_path, key_path)
                ssl_context.minimum_version = ssl.TLSVersion.TLSv1_2
                self.tls_enabled = True
                if regenerated:
                    self.on_event(
                        "info", "New certificate issued for this network")
            except Exception as exc:
                self.tls_enabled = False
                return False, "Certificate setup failed: %s" % exc
        else:
            self.tls_enabled = False
            self.on_event("warn", "TLS is OFF - traffic is unencrypted")

        try:
            self._httpd = _Server(("0.0.0.0", self.port), Handler, self,
                                  ssl_context)
        except OSError as exc:
            self._httpd = None
            return False, "Port %d unavailable: %s" % (self.port, exc)

        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        kwargs={"poll_interval": 0.3},
                                        daemon=True)
        self._thread.start()
        self._start_cert_helper()
        self.on_event("good", "Listening on port %d (%s)"
                      % (self.port, "TLS" if self.tls_enabled else "no TLS"))
        return True, "started"

    def stop(self):
        if not self.running:
            return
        self.pairing.revoke_all("disconnected because the server stopped")
        # Don't leave the machine unable to sleep after we've stopped serving.
        winput.set_keep_awake(False)
        self._stop_cert_helper()
        httpd, self._httpd = self._httpd, None
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass
        if self._thread:
            self._thread.join(timeout=3)
            self._thread = None
        self.on_event("info", "Server stopped")

    def restart(self):
        was_running = self.running
        self.stop()
        if was_running:
            return self.start()
        return True, "stopped"
