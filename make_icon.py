"""Draw the app icon (a film frame filled with its film's colours) to icon.ico, or to the .icns file named for a Mac."""
import struct
import sys
import zlib
from pathlib import Path

# Where each stripe ends, and its colour. Same as the mark in installer/SetupWindow.xaml.
STRIPES = [(7, (51, 66, 122)), (12, (199, 91, 122)), (19, (242, 176, 94)), (22, (241, 234, 216)), (28, (60, 156, 142)), (32, (29, 77, 96))]


def rounded(x, y, left, top, right, bottom, r):
    if not (left <= x <= right and top <= y <= bottom):
        return False
    dx, dy = max(left + r - x, x - right + r, 0), max(top + r - y, y - bottom + r, 0)
    return dx * dx + dy * dy <= r * r


def colour(x, y):
    """Colour at a point in the unit square, or None outside the icon's shape."""
    if not rounded(x, y, 0.0, 0.125, 1.0, 0.875, 0.156):
        return None
    return next(colour for end, colour in STRIPES if x * 32 <= end)


def mac_colour(x, y):
    """The same on a Mac, whose icons are all rounded squares with room around them."""
    if not rounded(x, y, 0.1, 0.1, 0.9, 0.9, 0.18):
        return None
    return next(colour for end, colour in STRIPES if (x - 0.1) / 0.8 * 32 <= end + 1e-6)


def png(size, colour=colour):
    grid = 8 if size < 128 else 4 if size < 512 else 2  # samples per pixel side, for smooth edges
    rows = bytearray()
    for py in range(size):
        rows.append(0)
        for px in range(size):
            hits = [c for j in range(grid) for i in range(grid)
                    if (c := colour((px + (i + 0.5) / grid) / size, (py + (j + 0.5) / grid) / size))]
            rows += bytes(round(sum(c[k] for c in hits) / len(hits)) for k in range(3)) if hits else b"\0\0\0"
            rows.append(round(255 * len(hits) / grid ** 2))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


def mac_icon():
    pictures = {size: png(size, mac_colour) for size in (32, 64, 128, 256, 512, 1024)}
    names = (("ic11", 32), ("ic12", 64), ("ic07", 128), ("ic13", 256), ("ic08", 256), ("ic14", 512), ("ic09", 512), ("ic10", 1024))
    body = b"".join(name.encode() + struct.pack(">I", len(pictures[size]) + 8) + pictures[size] for name, size in names)
    return b"icns" + struct.pack(">I", len(body) + 8) + body


if __name__ == "__main__":
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_bytes(mac_icon())
        sys.exit()
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    images = [png(s) for s in sizes]
    offset, header = 6 + 16 * len(sizes), struct.pack("<HHH", 0, 1, len(sizes))
    for s, data in zip(sizes, images):
        header += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    Path(__file__).with_name("icon.ico").write_bytes(header + b"".join(images))
