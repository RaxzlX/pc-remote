"""
Virtual Xbox 360 controller, through the ViGEmBus driver.

Windows has no built-in way for an app to create a game controller, so this
talks to ViGEmBus (https://github.com/nefarius/ViGEmBus), the driver most
controller tools use. Games then see an ordinary wired Xbox 360 controller.

No extra DLL is needed: the driver's interface is a handful of DeviceIoControl
calls, made here with ctypes. The virtual pad belongs to the open handle, so
if the app ever dies without cleaning up, Windows closes the handle and the
driver unplugs the pad by itself.
"""

import ctypes
import struct
import threading
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
cfgmgr32 = ctypes.WinDLL("cfgmgr32")

DRIVER_URL = "https://github.com/nefarius/ViGEmBus/releases/latest"

# Buttons, as XInput numbers them.
BUTTONS = {
    "dup": 0x0001, "ddown": 0x0002, "dleft": 0x0004, "dright": 0x0008,
    "start": 0x0010, "back": 0x0020, "l3": 0x0040, "r3": 0x0080,
    "lb": 0x0100, "rb": 0x0200, "guide": 0x0400,
    "a": 0x1000, "b": 0x2000, "x": 0x4000, "y": 0x8000,
}


def _ctl_code(function, access):
    file_device_bus_extender = 0x2A
    method_buffered = 0
    return (file_device_bus_extender << 16) | (access << 14) | (function << 2) | method_buffered


_FILE_WRITE_DATA = 0x2
IOCTL_PLUGIN_TARGET = _ctl_code(0x801, _FILE_WRITE_DATA)
IOCTL_UNPLUG_TARGET = _ctl_code(0x802, _FILE_WRITE_DATA)
IOCTL_CHECK_VERSION = _ctl_code(0x803, _FILE_WRITE_DATA)
IOCTL_WAIT_DEVICE_READY = _ctl_code(0x804, _FILE_WRITE_DATA)
IOCTL_XUSB_SUBMIT_REPORT = _ctl_code(0xA02, _FILE_WRITE_DATA)

VIGEM_COMMON_VERSION = 0x0001
TARGET_XBOX360_WIRED = 0
XBOX360_VENDOR, XBOX360_PRODUCT = 0x045E, 0x028E
MAX_PADS = 16


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


# {96E42B22-F5E9-42F8-B043-ED0F932F014F}: the bus driver's device interface.
GUID_DEVINTERFACE_BUSENUM_VIGEM = GUID(
    0x96E42B22, 0xF5E9, 0x42F8,
    (ctypes.c_ubyte * 8)(0xB0, 0x43, 0xED, 0x0F, 0x93, 0x2F, 0x01, 0x4F))

CR_SUCCESS = 0
CM_GET_DEVICE_INTERFACE_LIST_PRESENT = 0
cfgmgr32.CM_Get_Device_Interface_List_SizeW.argtypes = (
    ctypes.POINTER(wintypes.ULONG), ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.ULONG)
cfgmgr32.CM_Get_Device_Interface_ListW.argtypes = (
    ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.ULONG, wintypes.ULONG)

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 0x1, 0x2
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

kernel32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.HANDLE)
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.DeviceIoControl.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID)
kernel32.DeviceIoControl.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)


class XboxPadError(Exception):
    pass


def _bus_paths():
    size = wintypes.ULONG(0)
    guid = GUID_DEVINTERFACE_BUSENUM_VIGEM
    if cfgmgr32.CM_Get_Device_Interface_List_SizeW(
            ctypes.byref(size), ctypes.byref(guid), None,
            CM_GET_DEVICE_INTERFACE_LIST_PRESENT) != CR_SUCCESS or size.value <= 1:
        return []
    buf = ctypes.create_unicode_buffer(size.value)
    if cfgmgr32.CM_Get_Device_Interface_ListW(
            ctypes.byref(guid), None, buf, size.value,
            CM_GET_DEVICE_INTERFACE_LIST_PRESENT) != CR_SUCCESS:
        return []
    return [p for p in buf[:size.value].split("\0") if p]


def driver_installed():
    return bool(_bus_paths())


def _clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def pack_report(buttons=0, lt=0, rt=0, lx=0, ly=0, rx=0, ry=0):
    """XUSB_REPORT: what one Xbox 360 controller reports, 12 bytes."""
    return struct.pack("<HBBhhhh",
                       int(buttons) & 0xFFFF,
                       _clamp(int(lt), 0, 255), _clamp(int(rt), 0, 255),
                       _clamp(int(lx), -32768, 32767), _clamp(int(ly), -32768, 32767),
                       _clamp(int(rx), -32768, 32767), _clamp(int(ry), -32768, 32767))


class XboxPad:
    """One virtual Xbox 360 controller, plugged in for as long as it lives."""

    def __init__(self):
        self._lock = threading.Lock()
        self._handle = None
        self.serial = None
        paths = _bus_paths()
        if not paths:
            raise XboxPadError("driver")
        handle = kernel32.CreateFileW(paths[0], GENERIC_READ | GENERIC_WRITE,
                                      FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                                      OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
        if not handle or handle == INVALID_HANDLE_VALUE:
            raise XboxPadError("open")
        self._handle = handle
        try:
            if not self._ioctl(IOCTL_CHECK_VERSION,
                               struct.pack("<II", 8, VIGEM_COMMON_VERSION)):
                raise XboxPadError("version")
            for serial in range(1, MAX_PADS + 1):
                req = struct.pack("<IIIHH", 16, serial, TARGET_XBOX360_WIRED,
                                  XBOX360_VENDOR, XBOX360_PRODUCT)
                if self._ioctl(IOCTL_PLUGIN_TARGET, req):
                    self.serial = serial
                    break
            if self.serial is None:
                raise XboxPadError("full")
            # Wait until Windows has finished setting the new pad up.
            self._ioctl(IOCTL_WAIT_DEVICE_READY, struct.pack("<II", 8, self.serial))
            # The driver skips a report identical to the last one, so a plain
            # "all centred" would be dropped and Windows would keep whatever
            # it starts with. Nudge, then centre, so the pad starts at rest.
            self.update(lx=1)
            self.update()
        except Exception:
            self.close()
            raise

    def _ioctl(self, code, data):
        buf = ctypes.create_string_buffer(data, len(data))
        returned = wintypes.DWORD(0)
        return bool(kernel32.DeviceIoControl(self._handle, code, buf, len(data),
                                             None, 0, ctypes.byref(returned), None))

    @property
    def plugged(self):
        return self._handle is not None and self.serial is not None

    def update(self, buttons=0, lt=0, rt=0, lx=0, ly=0, rx=0, ry=0):
        with self._lock:
            if not self.plugged:
                return False
            report = pack_report(buttons, lt, rt, lx, ly, rx, ry)
            return self._ioctl(IOCTL_XUSB_SUBMIT_REPORT,
                               struct.pack("<II", 20, self.serial) + report)

    def close(self):
        with self._lock:
            if self._handle is None:
                return
            if self.serial is not None:
                # Let go of everything before unplugging, then unplug.
                self._ioctl(IOCTL_XUSB_SUBMIT_REPORT,
                            struct.pack("<II", 20, self.serial) + pack_report())
                self._ioctl(IOCTL_UNPLUG_TARGET, struct.pack("<II", 8, self.serial))
            kernel32.CloseHandle(self._handle)
            self._handle = None
            self.serial = None
