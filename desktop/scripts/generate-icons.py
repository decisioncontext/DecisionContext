#!/usr/bin/env python3
"""Generate DecisionContext desktop icons (.png, .ico, .icns, and tray icons) using Pillow."""

from __future__ import annotations

import io
import math
import os
import struct
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
ICONS_DIR = BUILD_DIR / "icons"
ASSETS_DIR = ROOT / "assets"


def draw_brand_mark(draw: ImageDraw.ImageDraw, size: int, color: tuple[int, int, int, int], pad_ratio: float = 0.2) -> None:
    """Draw the DecisionContext BrandMark scaled from its 16x16 viewBox onto a square canvas."""
    inner = size * (1.0 - 2.0 * pad_ratio)
    ox = size * pad_ratio
    oy = size * pad_ratio

    def pt(x: float, y: float) -> tuple[float, float]:
        return (ox + (x / 16.0) * inner, oy + (y / 16.0) * inner)

    stroke_w = max(1.0, (1.75 / 16.0) * inner)
    # The D: down the stem, then the half circle back up. Dots along the path give round corners.
    path = [(3.5, 2.75 + 10.5 * i / 200) for i in range(201)]
    path += [(3.5 + 3.75 * i / 100, y) for y in (2.75, 13.25) for i in range(101)]
    path += [(7.25 + 5.25 * math.cos(a), 8 + 5.25 * math.sin(a)) for a in (math.pi * (i / 400 - 0.5) for i in range(401))]
    r = stroke_w / 2.0
    for x, y in (pt(*p) for p in path):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=color)

    # The point it holds
    cx, cy = pt(7.25, 8.0)
    cr = (1.75 / 16.0) * inner
    draw.ellipse((cx - cr, cy - cr, cx + cr, cy + cr), fill=color)


def render_app_icon(size: int) -> Image.Image:
    """Render the rounded-square Spruce app icon at `size`x`size` with 4x supersampling."""
    scale = 4
    hi = size * scale

    # Subtle vertical Spruce gradient (#158074 -> #0D574F)
    grad = Image.new("RGBA", (hi, hi))
    grad_px = grad.load()
    top = (0x15, 0x80, 0x74)
    bot = (0x0D, 0x57, 0x4F)
    for y in range(hi):
        t = y / max(1, hi - 1)
        r = int(round(top[0] + (bot[0] - top[0]) * t))
        g = int(round(top[1] + (bot[1] - top[1]) * t))
        b = int(round(top[2] + (bot[2] - top[2]) * t))
        for x in range(hi):
            grad_px[x, y] = (r, g, b, 255)

    # Rounded square alpha mask (~22% corner radius)
    margin = int(round(hi * 0.04))
    radius = int(round((hi - 2 * margin) * 0.22))
    mask = Image.new("L", (hi, hi), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle(
        (margin, margin, hi - margin - 1, hi - margin - 1),
        radius=radius,
        fill=255,
    )

    canvas = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    canvas.paste(grad, (0, 0), mask)

    # Subtle top inner highlight ring
    ring_draw = ImageDraw.Draw(canvas)
    ring_draw.rounded_rectangle(
        (margin, margin, hi - margin - 1, hi - margin - 1),
        radius=radius,
        outline=(255, 255, 255, 36),
        width=max(2, scale),
    )

    # Crisp white BrandMark
    draw_brand_mark(ring_draw, hi, (255, 255, 255, 255), pad_ratio=0.19)

    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def render_tray_template(size: int) -> Image.Image:
    """Render monochrome black-on-transparent mark for macOS menu bar templates."""
    scale = 4
    hi = size * scale
    canvas = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw_brand_mark(draw, hi, (0, 0, 0, 255), pad_ratio=0.12)
    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def write_icns(path: Path, images_by_type: list[tuple[bytes, int]]) -> None:
    """Write a modern PNG-backed Apple ICNS file."""
    chunks = bytearray()
    for ostype, size in images_by_type:
        data = png_bytes(render_app_icon(size))
        chunks.extend(ostype)
        chunks.extend(struct.pack(">I", len(data) + 8))
        chunks.extend(data)

    total_len = 8 + len(chunks)
    with open(path, "wb") as f:
        f.write(b"icns")
        f.write(struct.pack(">I", total_len))
        f.write(chunks)


def main() -> None:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    # Linux / electron-builder icon set
    png_sizes = [16, 32, 48, 64, 128, 256, 512]
    rendered: dict[int, Image.Image] = {}
    for sz in png_sizes:
        img = render_app_icon(sz)
        rendered[sz] = img
        img.save(ICONS_DIR / f"{sz}x{sz}.png", format="PNG")

    rendered[512].save(BUILD_DIR / "icon.png", format="PNG")
    rendered[256].save(ASSETS_DIR / "icon.png", format="PNG")

    # Windows multi-resolution ICO
    ico_sizes = [16, 24, 32, 48, 64, 128, 256]
    base_ico = render_app_icon(256)
    base_ico.save(
        BUILD_DIR / "icon.ico",
        format="ICO",
        sizes=[(s, s) for s in ico_sizes],
    )

    # macOS ICNS
    icns_entries = [
        (b"icp4", 16),
        (b"icp5", 32),
        (b"icp6", 64),
        (b"ic07", 128),
        (b"ic08", 256),
        (b"ic09", 512),
        (b"ic10", 1024),
    ]
    write_icns(BUILD_DIR / "icon.icns", icns_entries)

    # System tray icons
    rendered[32].save(ASSETS_DIR / "tray.png", format="PNG")
    render_tray_template(18).save(ASSETS_DIR / "trayTemplate.png", format="PNG")
    render_tray_template(36).save(ASSETS_DIR / "trayTemplate@2x.png", format="PNG")

    print(f"Generated desktop icons in {BUILD_DIR} and {ASSETS_DIR}")


if __name__ == "__main__":
    main()
