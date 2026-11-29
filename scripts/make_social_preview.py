#!/usr/bin/env python3
"""Generate the repository's social preview image (1280 x 640 PNG).

    pip install "pillow>=10.1"
    python scripts/make_social_preview.py            # writes docs/social-preview.png

GitHub has no API for social previews: upload the PNG once under
Settings > General > Social preview.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "social-preview.png"
W, H, PAD = 1280, 640, 80
NAVY, WHITE, SLATE, AMBER = "#0F4C81", "#FFFFFF", "#C9D6E3", "#D3831A"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    names = ["Inter-SemiBold.otf", "DejaVuSans-Bold.ttf"] if bold else ["Inter-Regular.otf", "DejaVuSans.ttf"]
    for name in names:
        for base in ("/usr/share/fonts/opentype/inter", "/usr/share/fonts/truetype/dejavu", "/Library/Fonts", ""):
            try:
                return ImageFont.truetype(str(Path(base) / name) if base else name, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def main() -> None:
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    d.rectangle((PAD, PAD, PAD + 96, PAD + 8), fill=AMBER)
    d.text((PAD, PAD + 36), "Engineering notes", font=font(80, bold=True), fill=WHITE)
    d.text((PAD, PAD + 136), "from KRISEVA AI", font=font(44), fill=SLATE)
    lines = [
        "Audit logs enforced in PostgreSQL, and the gaps a review found",
        "A deterministic tender pipeline with named failure states",
        "Every snippet re-written for these pages and tested in CI",
    ]
    y = 330
    for line in lines:
        d.rectangle((PAD, y + 14, PAD + 10, y + 24), fill=AMBER)
        d.text((PAD + 28, y), line, font=font(30), fill=WHITE)
        y += 56
    foot = font(24)
    d.text((PAD, H - 56), "github.com/aloo7/kriseva-engineering", font=foot, fill=SLATE)
    d.text((W - PAD, H - 56), "Ayush Tiwary", font=foot, fill=SLATE, anchor="ra")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT, optimize=True)
    print(f"wrote {OUT.relative_to(ROOT)} ({W}x{H})")


if __name__ == "__main__":
    main()
