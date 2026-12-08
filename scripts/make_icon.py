"""
Generates the Home Screen app icons.

Writes PNGs by hand with zlib so the project keeps its no-dependency promise.
Run once; the results land in src/www/ and src/icon.ico and are committed alongside the rest.
"""

import os
import struct
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
WWW = os.path.join(SRC, "www")

# Classic arrow cursor, traced in a unit square (y grows downward).
CURSOR = [
    (0.00, 0.00), (0.00, 0.76), (0.20, 0.57), (0.32, 0.88),
    (0.47, 0.82), (0.35, 0.52), (0.60, 0.50),
]

SS = 3  # supersampling factor, for smooth edges


def point_in_poly(x, y, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y):
            if x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
        j = i
    return inside


def build(size):
    # Scale and centre the cursor inside the icon.
    span = size * 0.52
    ox = size * 0.30
    oy = size * 0.22
    poly = [(ox + px * span, oy + py * span) for px, py in CURSOR]

    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    bx0, bx1 = int(min(xs)) - 2, int(max(xs)) + 2
    by0, by1 = int(min(ys)) - 2, int(max(ys)) + 2

    # Shadow is the same shape, nudged down-right and blurred by the supersampler.
    shadow = [(x + size * 0.018, y + size * 0.022) for x, y in poly]

    rows = []
    inv = 1.0 / (SS * SS)
    for y in range(size):
        row = bytearray()
        for x in range(size):
            # Diagonal gradient background with a soft blue bloom top-left.
            t = (x + y) / (2.0 * size)
            r = int(18 + 26 * (1 - t))
            g = int(30 + 48 * (1 - t))
            b = int(58 + 96 * (1 - t))

            dx = (x - size * 0.30) / (size * 0.62)
            dy = (y - size * 0.26) / (size * 0.62)
            bloom = max(0.0, 1.0 - (dx * dx + dy * dy))
            r = min(255, int(r + 40 * bloom))
            g = min(255, int(g + 70 * bloom))
            b = min(255, int(b + 130 * bloom))

            if bx0 <= x <= bx1 and by0 <= y <= by1:
                hits = 0
                shade = 0
                for sy in range(SS):
                    py = y + (sy + 0.5) / SS
                    for sx in range(SS):
                        px = x + (sx + 0.5) / SS
                        if point_in_poly(px, py, poly):
                            hits += 1
                        elif point_in_poly(px, py, shadow):
                            shade += 1
                if shade:
                    k = shade * inv * 0.45
                    r = int(r * (1 - k))
                    g = int(g * (1 - k))
                    b = int(b * (1 - k))
                if hits:
                    a = hits * inv
                    r = int(r * (1 - a) + 255 * a)
                    g = int(g * (1 - a) + 255 * a)
                    b = int(b * (1 - a) + 255 * a)

            row += bytes((r, g, b, 255))
        rows.append(bytes(row))
    return rows


def write_png(path, size, rows):
    raw = b"".join(b"\x00" + row for row in rows)

    def chunk(tag, data):
        body = tag + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")

    with open(path, "wb") as fh:
        fh.write(png)
    return len(png)


def png_bytes(size, rows):
    raw = b"".join(b"\x00" + row for row in rows)

    def chunk(tag, data):
        body = tag + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def write_ico(path, images):
    """
    Windows .ico for the desktop shortcut and window frame.

    Vista and later accept PNG-compressed entries, so each size goes in as the
    PNG we already generated instead of a raw DIB.
    """
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries, blobs = b"", b""
    for size, data in images:
        entries += struct.pack("<BBBBHHII",
                               0 if size >= 256 else size,
                               0 if size >= 256 else size,
                               0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    with open(path, "wb") as fh:
        fh.write(header + entries + blobs)
    return 6 + 16 * count + len(blobs)


def main():
    os.makedirs(WWW, exist_ok=True)
    cache = {}
    for size, name in ((180, "icon-180.png"), (512, "icon-512.png")):
        rows = build(size)
        cache[size] = rows
        path = os.path.join(WWW, name)
        written = write_png(path, size, rows)
        print("wrote %s (%d bytes)" % (name, written))

    ico_images = []
    for size in (48, 256):
        rows = cache.get(size) or build(size)
        ico_images.append((size, png_bytes(size, rows)))
    ico_path = os.path.join(SRC, "icon.ico")
    print("wrote icon.ico (%d bytes)" % write_ico(ico_path, ico_images))


if __name__ == "__main__":
    main()
