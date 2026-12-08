"""
Screen capture for the live-view tab.

Grabs the virtual desktop with GDI and scales it down in the same BitBlt, so
we never move a full 4K frame through Python. Encodes to JPEG when Pillow is
present and falls back to a raw BMP otherwise -- the fallback works but eats
roughly 20x the bandwidth, so Pillow is worth installing.
"""

import ctypes
import io
import struct
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
DIB_RGB_COLORS = 0
HALFTONE = 4
BI_RGB = 0

try:
    from PIL import Image
    HAVE_PIL = True
except Exception:
    Image = None
    HAVE_PIL = False


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", wintypes.DWORD * 3)]


class Grabber:
    """Reusable capture surface. Recreated only when the target size changes."""

    def __init__(self):
        self._w = self._h = 0
        self._src_dc = None
        self._mem_dc = None
        self._bitmap = None
        self._bits = None
        self._old = None

    def _release(self):
        if self._mem_dc:
            if self._old:
                gdi32.SelectObject(self._mem_dc, self._old)
            gdi32.DeleteDC(self._mem_dc)
        if self._bitmap:
            gdi32.DeleteObject(self._bitmap)
        if self._src_dc:
            user32.ReleaseDC(None, self._src_dc)
        self._mem_dc = self._bitmap = self._src_dc = self._old = None

    def _ensure(self, w, h):
        if self._mem_dc and w == self._w and h == self._h:
            return
        self._release()
        self._w, self._h = w, h

        self._src_dc = user32.GetDC(None)
        self._mem_dc = gdi32.CreateCompatibleDC(self._src_dc)

        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = w
        info.bmiHeader.biHeight = -h          # negative == top-down rows
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = BI_RGB

        bits = ctypes.c_void_p()
        self._bitmap = gdi32.CreateDIBSection(
            self._mem_dc, ctypes.byref(info), DIB_RGB_COLORS,
            ctypes.byref(bits), None, 0)
        if not self._bitmap:
            raise OSError("CreateDIBSection failed")
        self._bits = bits
        self._old = gdi32.SelectObject(self._mem_dc, self._bitmap)
        gdi32.SetStretchBltMode(self._mem_dc, HALFTONE)
        gdi32.SetBrushOrgEx(self._mem_dc, 0, 0, None)

    def grab(self, max_width=1280, region=None):
        """
        Capture the virtual desktop, or a normalised sub-rectangle of it,
        scaled to fit `max_width`.

        `region` is (x0, y0, x1, y1) in 0..1 of the whole desktop. Cropping
        happens inside StretchBlt, so a zoomed-in view costs no more than a
        full one and arrives at full sharpness.

        Returns (bgra_bytes, width, height).
        """
        g = user32.GetSystemMetrics
        vx, vy = g(76), g(77)
        vw, vh = g(78), g(79)
        if vw <= 0 or vh <= 0:
            raise OSError("no screen")

        x0, y0, x1, y1 = region or (0.0, 0.0, 1.0, 1.0)
        sx = vx + int(round(x0 * vw))
        sy = vy + int(round(y0 * vh))
        sw = max(2, int(round((x1 - x0) * vw)))
        sh = max(2, int(round((y1 - y0) * vh)))

        scale = min(1.0, float(max_width) / sw)
        w = max(2, int(sw * scale) & ~1)      # keep dimensions even for JPEG
        h = max(2, int(sh * scale) & ~1)

        self._ensure(w, h)
        ok = gdi32.StretchBlt(self._mem_dc, 0, 0, w, h,
                              self._src_dc, sx, sy, sw, sh,
                              SRCCOPY | CAPTUREBLT)
        if not ok:
            # CAPTUREBLT fails against some protected/DRM surfaces.
            ok = gdi32.StretchBlt(self._mem_dc, 0, 0, w, h,
                                  self._src_dc, sx, sy, sw, sh, SRCCOPY)
            if not ok:
                raise OSError("StretchBlt failed")

        size = w * h * 4
        buf = ctypes.string_at(self._bits, size)
        return buf, w, h

    def close(self):
        self._release()


def encode_jpeg(bgra, w, h, quality=55):
    img = Image.frombuffer("RGBA", (w, h), bgra, "raw", "BGRA", 0, 1)
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=quality, optimize=False)
    return out.getvalue()


def encode_bmp(bgra, w, h):
    """32-bit top-down BMP. Every modern browser decodes this, Safari included."""
    header_size = 14 + 40
    file_size = header_size + len(bgra)
    fileheader = b"BM" + struct.pack("<IHHI", file_size, 0, 0, header_size)
    infoheader = struct.pack("<IiiHHIIiiII",
                             40, w, -h, 1, 32, BI_RGB, len(bgra),
                             2835, 2835, 0, 0)
    return fileheader + infoheader + bgra


def capture(grabber, max_width=1280, quality=55, region=None):
    """Return (bytes, mime, width, height) for one frame."""
    bgra, w, h = grabber.grab(max_width, region)
    if HAVE_PIL:
        return encode_jpeg(bgra, w, h, quality), "image/jpeg", w, h
    return encode_bmp(bgra, w, h), "image/bmp", w, h
