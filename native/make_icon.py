#!/usr/bin/env python3
"""Generate a clean multi-size PNG-backed Windows .ico icon using only Python stdlib."""

from __future__ import annotations

import os
import struct
import zlib


def _make_png(size: int) -> bytes:
    """Draw a crisp rounded gradient badge with an open-book glyph."""
    rows = bytearray()
    cx = (size - 1) / 2.0
    cy = (size - 1) / 2.0
    radius = size * 0.22

    for y in range(size):
        rows.append(0)  # filter type 0
        for x in range(size):
            # Rounded-rect signed distance check
            dx = max(abs(x - cx) - (size / 2.0 - radius - 1.0), 0.0)
            dy = max(abs(y - cy) - (size / 2.0 - radius - 1.0), 0.0)
            dist = (dx * dx + dy * dy) ** 0.5
            if dist > radius + 0.6:
                rows.extend((0, 0, 0, 0))
                continue

            alpha = 255
            if dist > radius - 0.6:
                alpha = int(max(0.0, min(1.0, (radius + 0.6 - dist) / 1.2)) * 255)

            # Deep blue -> indigo gradient
            t = (x + y) / (2.0 * size)
            r = int(42 + 48 * t)
            g = int(118 - 32 * t)
            b = int(238 - 18 * t)

            # Normalized coordinates [0, 1] for crisp white stylized "A" / book pages
            nx = x / size
            ny = y / size

            is_glyph = False
            # Open book left & right page outlines + spine
            if 0.24 <= ny <= 0.76:
                # Left page
                if 0.19 <= nx <= 0.48:
                    if (
                        abs(nx - 0.19) < 0.045
                        or abs(ny - 0.24) < 0.045
                        or abs(ny - 0.76) < 0.045
                        or (abs(ny - 0.39) < 0.03 and 0.25 <= nx <= 0.43)
                        or (abs(ny - 0.52) < 0.03 and 0.25 <= nx <= 0.43)
                        or (abs(ny - 0.64) < 0.03 and 0.25 <= nx <= 0.38)
                    ):
                        is_glyph = True
                # Center spine
                if abs(nx - 0.50) < 0.035:
                    is_glyph = True
                # Right page
                if 0.52 <= nx <= 0.81:
                    if (
                        abs(nx - 0.81) < 0.045
                        or abs(ny - 0.24) < 0.045
                        or abs(ny - 0.76) < 0.045
                        or (abs(ny - 0.39) < 0.03 and 0.57 <= nx <= 0.75)
                        or (abs(ny - 0.52) < 0.03 and 0.57 <= nx <= 0.75)
                        or (abs(ny - 0.64) < 0.03 and 0.57 <= nx <= 0.70)
                    ):
                        is_glyph = True

            if is_glyph:
                rows.extend((255, 255, 255, alpha))
            else:
                rows.extend((r, g, b, alpha))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(rows), level=9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def build_ico(out_path: str) -> None:
    sizes = [32, 64, 128]
    pngs = [_make_png(s) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = bytearray()
    for s, data in zip(sizes, pngs):
        w = 0 if s >= 256 else s
        entries.extend(struct.pack("<BBBBHHII", w, w, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    with open(out_path, "wb") as f:
        f.write(header)
        f.write(entries)
        for data in pngs:
            f.write(data)


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.join(here, "app_icon.ico")
    build_ico(out)
    print(f"Generated icon: {out}")
