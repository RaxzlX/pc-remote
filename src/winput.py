"""
Windows input synthesis via ctypes / SendInput.

Zero third-party dependencies. Everything here talks straight to user32.dll,
which gives us lower latency and better game/RDP compatibility than the
higher-level automation packages.
"""

import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------------------------------------------------------------------------
# DPI awareness
#
# Without this, GetSystemMetrics lies to us on scaled displays and absolute
# cursor positioning lands in the wrong place.
# ---------------------------------------------------------------------------

def _make_dpi_aware():
    try:
        # PER_MONITOR_AWARE_V2
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


_make_dpi_aware()

# ---------------------------------------------------------------------------
# SendInput plumbing
# ---------------------------------------------------------------------------

if ctypes.sizeof(ctypes.c_void_p) == 8:
    ULONG_PTR = ctypes.c_ulonglong
else:
    ULONG_PTR = ctypes.c_ulong

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

XBUTTON1 = 0x0001
XBUTTON2 = 0x0002

WHEEL_DELTA = 120


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTunion(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTunion)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT


def _send(*inputs):
    n = len(inputs)
    arr = (INPUT * n)(*inputs)
    return user32.SendInput(n, arr, ctypes.sizeof(INPUT))


def _mouse_input(dx=0, dy=0, data=0, flags=0):
    return INPUT(type=INPUT_MOUSE,
                 mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0))


def _key_input(vk=0, scan=0, flags=0):
    return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, scan, flags, 0, 0))


# ---------------------------------------------------------------------------
# Screen geometry
# ---------------------------------------------------------------------------

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


def virtual_screen():
    """Bounding box of all monitors: (left, top, width, height)."""
    g = user32.GetSystemMetrics
    return (g(SM_XVIRTUALSCREEN), g(SM_YVIRTUALSCREEN),
            g(SM_CXVIRTUALSCREEN), g(SM_CYVIRTUALSCREEN))


def cursor_pos():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


# ---------------------------------------------------------------------------
# Mouse
# ---------------------------------------------------------------------------

def move_relative(dx, dy):
    """Nudge the cursor by a pixel delta. This is what the trackpad uses."""
    dx = int(round(dx))
    dy = int(round(dy))
    if dx == 0 and dy == 0:
        return
    _send(_mouse_input(dx=dx, dy=dy, flags=MOUSEEVENTF_MOVE))


def move_absolute(nx, ny):
    """Jump the cursor to a normalised (0..1, 0..1) point on the virtual desktop."""
    nx = min(max(nx, 0.0), 1.0)
    ny = min(max(ny, 0.0), 1.0)
    # SendInput's absolute space is a fixed 0..65535 grid, independent of pixels.
    ax = int(nx * 65535)
    ay = int(ny * 65535)
    _send(_mouse_input(dx=ax, dy=ay,
                       flags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE
                             | MOUSEEVENTF_VIRTUALDESK))


_BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0),
    "back": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON1),
    "forward": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON2),
}


def mouse_down(button="left"):
    down, _up, data = _BUTTON_FLAGS.get(button, _BUTTON_FLAGS["left"])
    _send(_mouse_input(data=data, flags=down))


def mouse_up(button="left"):
    _down, up, data = _BUTTON_FLAGS.get(button, _BUTTON_FLAGS["left"])
    _send(_mouse_input(data=data, flags=up))


def click(button="left", count=1):
    down, up, data = _BUTTON_FLAGS.get(button, _BUTTON_FLAGS["left"])
    events = []
    for _ in range(count):
        events.append(_mouse_input(data=data, flags=down))
        events.append(_mouse_input(data=data, flags=up))
    _send(*events)


def scroll(dy=0, dx=0):
    """Positive dy scrolls up, positive dx scrolls right. Units are wheel notches."""
    events = []
    if dy:
        events.append(_mouse_input(data=int(dy * WHEEL_DELTA),
                                   flags=MOUSEEVENTF_WHEEL))
    if dx:
        events.append(_mouse_input(data=int(dx * WHEEL_DELTA),
                                   flags=MOUSEEVENTF_HWHEEL))
    if events:
        _send(*events)


def zoom(steps):
    """Ctrl + wheel: positive zooms in. What a touchpad pinch does on Windows."""
    steps = max(-10, min(10, int(steps)))
    if not steps:
        return
    ctrl = 0x11
    _send(_key_input(vk=ctrl),
          _mouse_input(data=steps * WHEEL_DELTA, flags=MOUSEEVENTF_WHEEL),
          _key_input(vk=ctrl, flags=KEYEVENTF_KEYUP))


# ---------------------------------------------------------------------------
# Keyboard
# ---------------------------------------------------------------------------

VK = {
    "backspace": 0x08, "tab": 0x09, "clear": 0x0C, "enter": 0x0D,
    "shift": 0x10, "ctrl": 0x11, "alt": 0x12, "pause": 0x13, "capslock": 0x14,
    "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "insert": 0x2D, "delete": 0x2E,
    "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C, "apps": 0x5D, "menu": 0x5D,
    "numlock": 0x90, "scrolllock": 0x91,
    "lshift": 0xA0, "rshift": 0xA1, "lctrl": 0xA2, "rctrl": 0xA3,
    "lalt": 0xA4, "ralt": 0xA5,
    # Browser / media / volume
    "browser_back": 0xA6, "browser_forward": 0xA7, "browser_refresh": 0xA8,
    "browser_home": 0xAC, "browser_search": 0xAA,
    "mute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
    "nexttrack": 0xB0, "prevtrack": 0xB1, "stop": 0xB2, "playpause": 0xB3,
}
for _i in range(1, 25):
    VK["f%d" % _i] = 0x6F + _i  # F1 == 0x70
for _i in range(10):
    VK["num%d" % _i] = 0x60 + _i
VK.update({"num*": 0x6A, "num+": 0x6B, "num-": 0x6D,
           "num.": 0x6E, "num/": 0x6F})
for _c in "0123456789":
    VK[_c] = ord(_c)
for _c in "abcdefghijklmnopqrstuvwxyz":
    VK[_c] = ord(_c.upper())

# Keys that live on the extended half of the keyboard and need the extended
# flag, or Windows routes them to the numpad equivalent instead.
_EXTENDED = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E,
    0x5B, 0x5C, 0x5D, 0xA3, 0xA5, 0x90, 0x6F,
    0xA6, 0xA7, 0xA8, 0xAC, 0xAA, 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3,
}


def _vk_of(name):
    key = str(name).strip().lower()
    if key in VK:
        return VK[key]
    if len(key) == 1:
        # Let the current layout decide which key produces this character.
        res = user32.VkKeyScanW(ctypes.c_wchar(key))
        if res != -1:
            return res & 0xFF
    return None


def key_down(name):
    vk = _vk_of(name)
    if vk is None:
        return False
    flags = KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED else 0
    _send(_key_input(vk=vk, flags=flags))
    return True


def key_up(name):
    vk = _vk_of(name)
    if vk is None:
        return False
    flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED else 0)
    _send(_key_input(vk=vk, flags=flags))
    return True


def tap(name):
    vk = _vk_of(name)
    if vk is None:
        return False
    ext = KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED else 0
    _send(_key_input(vk=vk, flags=ext),
          _key_input(vk=vk, flags=ext | KEYEVENTF_KEYUP))
    return True


def hotkey(*names):
    """Press modifiers in order, tap the last key, release in reverse."""
    names = [n for n in names if n]
    if not names:
        return False
    vks = [_vk_of(n) for n in names]
    if any(v is None for v in vks):
        return False
    events = []
    for vk in vks:
        ext = KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED else 0
        events.append(_key_input(vk=vk, flags=ext))
    for vk in reversed(vks):
        ext = KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED else 0
        events.append(_key_input(vk=vk, flags=ext | KEYEVENTF_KEYUP))
    _send(*events)
    return True


# ---------------------------------------------------------------------------
# Game controller
# ---------------------------------------------------------------------------
#
# Games read the keyboard through DirectInput / Raw Input, which look at the
# hardware scan code and ignore the virtual-key code most apps use. So game
# keys go out as scan codes, exactly like a physical keyboard would send them.

MAPVK_VK_TO_VSC = 0
user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
user32.MapVirtualKeyW.restype = wintypes.UINT

# Mouse buttons and wheel steps a controller button can be mapped to.
GAME_MOUSE = {"lmb": "left", "rmb": "right", "mmb": "middle",
              "mb4": "back", "mb5": "forward"}
GAME_WHEEL = {"wheelup": 1, "wheeldown": -1}


def game_key(name, down):
    """Press or release one controller-mapped key. Returns False if unknown."""
    name = str(name).strip().lower()
    if name in GAME_MOUSE:
        (mouse_down if down else mouse_up)(GAME_MOUSE[name])
        return True
    if name in GAME_WHEEL:
        if down:
            scroll(GAME_WHEEL[name])
        return True
    vk = _vk_of(name)
    if vk is None:
        return False
    scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
    if not scan:
        return key_down(name) if down else key_up(name)
    flags = KEYEVENTF_SCANCODE
    if vk in _EXTENDED:
        flags |= KEYEVENTF_EXTENDEDKEY
    if not down:
        flags |= KEYEVENTF_KEYUP
    _send(_key_input(vk=vk, scan=scan, flags=flags))
    return True


class GamePad:
    """What one phone's controller is holding down right now.

    Every key the phone presses is remembered so it can be let go of when the
    phone says so, disconnects, or the session ends. A stuck W key in a game
    is the one thing this must never leave behind.
    """

    MAX_HELD = 32

    def __init__(self, press=None):
        self._press = press or game_key
        self.held = set()
        self._lock = threading.Lock()

    def set(self, name, down):
        name = str(name).strip().lower()
        if not name:
            return False
        with self._lock:
            if down:
                if name in self.held or len(self.held) >= self.MAX_HELD:
                    return False
                if not self._press(name, True):
                    return False
                if name not in GAME_WHEEL:
                    self.held.add(name)
                return True
            if name not in self.held:
                return False
            self.held.discard(name)
            self._press(name, False)
            return True

    def release_all(self):
        with self._lock:
            held, self.held = self.held, set()
            for name in held:
                try:
                    self._press(name, False)
                except Exception:
                    pass


def type_text(text):
    """
    Type a string as literal Unicode.

    KEYEVENTF_UNICODE sidesteps the keyboard layout entirely, so accented
    characters and emoji arrive intact regardless of what layout Windows is on.
    """
    events = []
    for ch in text:
        for unit in ch.encode("utf-16-le").decode("utf-16-le"):
            code = ord(unit)
            if code > 0xFFFF:
                # Outside the BMP: send the surrogate pair.
                code -= 0x10000
                units = [0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)]
            else:
                units = [code]
            for u in units:
                events.append(_key_input(scan=u, flags=KEYEVENTF_UNICODE))
                events.append(_key_input(
                    scan=u, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        # SendInput caps out on very long batches; flush periodically.
        if len(events) >= 200:
            _send(*events)
            events = []
    if events:
        _send(*events)


# ---------------------------------------------------------------------------
# System actions
# ---------------------------------------------------------------------------

HWND_BROADCAST = 0xFFFF
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170


def lock_workstation():
    user32.LockWorkStation()


def monitor_off():
    user32.SendMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)


def monitor_on():
    # Waking the panel needs real input; a 1px jiggle is the reliable trick.
    user32.SendMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, -1)
    move_relative(1, 0)
    time.sleep(0.05)
    move_relative(-1, 0)


def sleep_pc():
    powrprof = ctypes.WinDLL("powrprof")
    # (Hibernate=False, ForceCritical=False, DisableWakeEvent=False)
    powrprof.SetSuspendState(0, 0, 0)


def _run(args):
    subprocess.Popen(args, shell=False,
                     creationflags=0x08000000)  # CREATE_NO_WINDOW


def shutdown(delay=5):
    _run(["shutdown", "/s", "/t", str(delay)])


def restart(delay=5):
    _run(["shutdown", "/r", "/t", str(delay)])


def cancel_shutdown():
    _run(["shutdown", "/a"])


def sign_out():
    _run(["shutdown", "/l"])


def open_target(target):
    """Launch a URL, file, or app the way Explorer would."""
    user32_shell = ctypes.WinDLL("shell32")
    user32_shell.ShellExecuteW(None, "open", target, None, None, 1)


# ---------------------------------------------------------------------------
# Master volume (Core Audio via COM, no external packages)
# ---------------------------------------------------------------------------

class _VolumeControl:
    """
    Talks to IAudioEndpointVolume through raw COM vtable calls.

    This gives us an exact 0-100 level and mute state, which the VK_VOLUME_*
    keys cannot report back. If anything here fails we fall back to media keys.
    """

    def __init__(self):
        self._ptr = None
        try:
            self._connect()
        except Exception:
            self._ptr = None

    @staticmethod
    def _guid(s):
        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                        ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]
        g = GUID()
        ole32 = ctypes.WinDLL("ole32")
        if ole32.CLSIDFromString(ctypes.c_wchar_p(s), ctypes.byref(g)) != 0:
            raise OSError("bad guid")
        return g

    def _connect(self):
        ole32 = ctypes.WinDLL("ole32")
        # COINIT_MULTITHREADED: the interface pointer gets used from the
        # WebSocket handler threads, not just the one that created it.
        ole32.CoInitializeEx(None, 0x0)

        clsid_enumerator = self._guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
        iid_enumerator = self._guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        iid_endpoint_vol = self._guid("{5CDF2C82-841E-4546-9722-0CF74078229A}")

        enumerator = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(ctypes.byref(clsid_enumerator), None, 1,
                                    ctypes.byref(iid_enumerator),
                                    ctypes.byref(enumerator))
        if hr != 0:
            raise OSError("CoCreateInstance failed")

        # IMMDeviceEnumerator::GetDefaultAudioEndpoint is vtable slot 4.
        device = ctypes.c_void_p()
        get_default = self._vfunc(enumerator, 4,
                                  ctypes.c_int, ctypes.c_int,
                                  ctypes.POINTER(ctypes.c_void_p))
        if get_default(enumerator, 0, 1, ctypes.byref(device)) != 0:  # eRender, eMultimedia
            raise OSError("no default endpoint")

        # IMMDevice::Activate is vtable slot 3.
        vol = ctypes.c_void_p()
        activate = self._vfunc(device, 3,
                               ctypes.c_void_p, ctypes.c_ulong,
                               ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        if activate(device, ctypes.byref(iid_endpoint_vol), 1, None,
                    ctypes.byref(vol)) != 0:
            raise OSError("activate failed")

        self._ptr = vol

    @staticmethod
    def _vfunc(iface, index, *argtypes):
        vtable = ctypes.cast(iface, ctypes.POINTER(ctypes.c_void_p))[0]
        addr = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[index]
        proto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)
        return proto(addr)

    @property
    def available(self):
        return self._ptr is not None

    def get(self):
        """Return (level_0_to_100, muted) or None."""
        if not self._ptr:
            return None
        try:
            level = ctypes.c_float()
            # GetMasterVolumeLevelScalar == slot 9
            fn = self._vfunc(self._ptr, 9, ctypes.POINTER(ctypes.c_float))
            if fn(self._ptr, ctypes.byref(level)) != 0:
                return None
            muted = ctypes.c_int()
            # GetMute == slot 15
            fn2 = self._vfunc(self._ptr, 15, ctypes.POINTER(ctypes.c_int))
            if fn2(self._ptr, ctypes.byref(muted)) != 0:
                return None
            return round(level.value * 100), bool(muted.value)
        except Exception:
            return None

    def set(self, percent):
        if not self._ptr:
            return False
        try:
            percent = min(max(float(percent), 0.0), 100.0)
            # SetMasterVolumeLevelScalar == slot 7
            fn = self._vfunc(self._ptr, 7, ctypes.c_float, ctypes.c_void_p)
            return fn(self._ptr, ctypes.c_float(percent / 100.0), None) == 0
        except Exception:
            return False

    def set_mute(self, muted):
        if not self._ptr:
            return False
        try:
            # SetMute == slot 14
            fn = self._vfunc(self._ptr, 14, ctypes.c_int, ctypes.c_void_p)
            return fn(self._ptr, 1 if muted else 0, None) == 0
        except Exception:
            return False


_volume = None


def volume():
    global _volume
    if _volume is None:
        _volume = _VolumeControl()
    return _volume


def get_volume():
    v = volume().get()
    if v is None:
        return {"level": None, "muted": None}
    return {"level": v[0], "muted": v[1]}


def set_volume(percent):
    if not volume().set(percent):
        # Fall back to stepping with media keys.
        tap("volumeup")
        return False
    return True


def toggle_mute():
    v = volume()
    cur = v.get()
    if cur is None:
        tap("mute")
        return None
    v.set_mute(not cur[1])
    return not cur[1]


# ---------------------------------------------------------------------------
# Window / process info for the status readout
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Window management
#
# On a single-monitor setup the phone is the only place to see what is running
# without disturbing the screen, so this powers the window switcher.
# ---------------------------------------------------------------------------

GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
DWMWA_CLOAKED = 14

SW_HIDE = 0
SW_MAXIMIZE = 3
SW_MINIMIZE = 6
SW_RESTORE = 9

WM_CLOSE = 0x0010

user32.GetWindowLongW.restype = wintypes.LONG
user32.GetWindow.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND

_ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _is_cloaked(hwnd):
    """UWP apps leave invisible ghost windows behind; DWM knows about them."""
    try:
        dwm = ctypes.WinDLL("dwmapi")
        cloaked = ctypes.c_int(0)
        dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), DWMWA_CLOAKED,
                                  ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return bool(cloaked.value)
    except Exception:
        return False


def _process_name(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf,
                                               ctypes.byref(size)):
            return os.path.basename(buf.value)
    except Exception:
        pass
    finally:
        kernel32.CloseHandle(handle)
    return ""


def list_windows(limit=40):
    """Visible, switchable top-level windows, most recently used first."""
    found = []

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if user32.GetWindow(hwnd, GW_OWNER):
            return True
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex_style & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        if _is_cloaked(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        found.append({
            "id": int(hwnd),
            "title": title[:80],
            "app": _process_name(hwnd),
            "min": bool(user32.IsIconic(hwnd)),
        })
        return len(found) < limit

    # EnumWindows walks in z-order, so the list already reads top-down.
    user32.EnumWindows(_ENUM_PROC(callback), 0)

    active = int(user32.GetForegroundWindow() or 0)
    for item in found:
        item["active"] = item["id"] == active
    return found


def focus_window(hwnd):
    """
    Bring a window to the front.

    Windows refuses SetForegroundWindow from a process that owns no recent
    input, so nudge the input queue with a stray Alt tap first -- the same
    trick the shell itself relies on.
    """
    hwnd = wintypes.HWND(int(hwnd))
    if not user32.IsWindow(hwnd):
        return False

    _send(_key_input(vk=VK["alt"]),
          _key_input(vk=VK["alt"], flags=KEYEVENTF_KEYUP))

    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)

    ok = bool(user32.SetForegroundWindow(hwnd))
    if not ok:
        # Fall back to borrowing the current foreground thread's input state.
        target = user32.GetWindowThreadProcessId(hwnd, None)
        current = kernel32.GetCurrentThreadId()
        user32.AttachThreadInput(current, target, True)
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
        user32.AttachThreadInput(current, target, False)
    return ok


def close_window(hwnd):
    hwnd = wintypes.HWND(int(hwnd))
    if not user32.IsWindow(hwnd):
        return False
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    return True


def window_action(action, hwnd=None):
    """Snap or resize a window. Snapping goes through the shell's own hotkeys
    so Snap Layouts and Snap Assist behave exactly as they would by hand."""
    if hwnd:
        target = wintypes.HWND(int(hwnd))
        if user32.IsWindow(target):
            focus_window(hwnd)

    if action == "left":
        return hotkey("win", "left")
    if action == "right":
        return hotkey("win", "right")
    if action == "maximize":
        return hotkey("win", "up")
    if action == "minimize":
        return hotkey("win", "down")
    if action == "restore":
        handle = wintypes.HWND(int(hwnd)) if hwnd else user32.GetForegroundWindow()
        user32.ShowWindow(handle, SW_RESTORE)
        return True
    if action == "minimize_all":
        return hotkey("win", "m")
    if action == "topmost":
        handle = wintypes.HWND(int(hwnd)) if hwnd else user32.GetForegroundWindow()
        # HWND_TOPMOST = -1, SWP_NOMOVE|SWP_NOSIZE = 0x0003
        user32.SetWindowPos(handle, wintypes.HWND(-1), 0, 0, 0, 0, 0x0003)
        return True
    if action == "untopmost":
        handle = wintypes.HWND(int(hwnd)) if hwnd else user32.GetForegroundWindow()
        user32.SetWindowPos(handle, wintypes.HWND(-2), 0, 0, 0, 0, 0x0003)
        return True
    return False


def virtual_desktop(action):
    """Virtual desktops are the closest thing to a second monitor."""
    return {
        "prev": lambda: hotkey("win", "ctrl", "left"),
        "next": lambda: hotkey("win", "ctrl", "right"),
        "new": lambda: hotkey("win", "ctrl", "d"),
        "close": lambda: hotkey("win", "ctrl", "f4"),
        "taskview": lambda: hotkey("win", "tab"),
    }.get(action, lambda: False)()


# ---------------------------------------------------------------------------
# Keep awake
# ---------------------------------------------------------------------------

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

_awake_thread = None
_awake_stop = None


def set_keep_awake(enabled):
    """
    Hold off sleep and the screensaver.

    SetThreadExecutionState only applies to the calling thread and lapses when
    it exits, so the flag is held by a dedicated thread for as long as it is on.
    """
    global _awake_thread, _awake_stop

    if not enabled:
        if _awake_stop:
            _awake_stop.set()
        _awake_thread = None
        _awake_stop = None
        kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        return False

    if _awake_thread and _awake_thread.is_alive():
        return True

    stop = threading.Event()

    def hold():
        kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
        while not stop.wait(30):
            kernel32.SetThreadExecutionState(
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
        kernel32.SetThreadExecutionState(ES_CONTINUOUS)

    _awake_stop = stop
    _awake_thread = threading.Thread(target=hold, daemon=True)
    _awake_thread.start()
    return True


def keep_awake_on():
    return bool(_awake_thread and _awake_thread.is_alive())


# ---------------------------------------------------------------------------
# System stats
# ---------------------------------------------------------------------------

class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_byte),
                ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte),
                ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", wintypes.DWORD),
                ("BatteryFullLifeTime", wintypes.DWORD)]


_cpu_prev = None


def _file_time(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def cpu_percent():
    """Busy percentage since the previous call; None on the first one."""
    global _cpu_prev
    idle, kern, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern),
                                   ctypes.byref(user)):
        return None
    idle_t, kern_t, user_t = _file_time(idle), _file_time(kern), _file_time(user)
    # Kernel time already includes idle time.
    total = kern_t + user_t
    if _cpu_prev is None:
        _cpu_prev = (idle_t, total)
        return None
    d_idle = idle_t - _cpu_prev[0]
    d_total = total - _cpu_prev[1]
    _cpu_prev = (idle_t, total)
    if d_total <= 0:
        return None
    return max(0, min(100, round((1.0 - d_idle / d_total) * 100)))


def system_stats():
    stats = {}
    try:
        mem = MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            gb = 1024.0 ** 3
            stats["ram"] = mem.dwMemoryLoad
            stats["ram_used"] = round((mem.ullTotalPhys - mem.ullAvailPhys) / gb, 1)
            stats["ram_total"] = round(mem.ullTotalPhys / gb, 1)
    except Exception:
        pass

    stats["cpu"] = cpu_percent()

    try:
        power = SYSTEM_POWER_STATUS()
        if user32.GetSystemPowerStatus(ctypes.byref(power)):
            pct = power.BatteryLifePercent
            if pct != 255:
                stats["battery"] = pct
                stats["charging"] = power.ACLineStatus == 1
    except Exception:
        pass

    try:
        stats["uptime"] = int(kernel32.GetTickCount64() // 1000)
    except Exception:
        pass
    return stats


CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

# Handles are pointer-sized. Without explicit restypes ctypes assumes int and
# silently truncates them on 64-bit, which makes every clipboard call fail.
user32.GetClipboardData.argtypes = (wintypes.UINT,)
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
user32.SetClipboardData.restype = wintypes.HANDLE
user32.OpenClipboard.argtypes = (wintypes.HWND,)
user32.OpenClipboard.restype = wintypes.BOOL
kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalFree.restype = wintypes.HGLOBAL


def get_clipboard():
    """Read Unicode text off the Windows clipboard, or '' if it holds nothing."""
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.cast(ptr, ctypes.c_wchar_p).value or ""
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception:
        return ""
    finally:
        user32.CloseClipboard()


def set_clipboard(text):
    """Replace the clipboard contents with `text`."""
    text = str(text)
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        buf = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(buf)
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(ptr, ctypes.byref(buf), size)
        kernel32.GlobalUnlock(handle)
        # Ownership of the handle passes to the clipboard on success.
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        return True
    finally:
        user32.CloseClipboard()


def foreground_window_title():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value
