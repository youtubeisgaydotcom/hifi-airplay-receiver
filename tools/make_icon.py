"""Generate high-resolution HF-AP1 app icons (PNG + multi-size ICO + favicon)."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
FRONTEND = ROOT / "frontend"


def draw_icon(size: int = 1024) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    pad = int(size * 0.04)
    # Outer metallic bezel
    d.ellipse((pad, pad, size - pad, size - pad), fill=(44, 47, 54, 255), outline=(130, 136, 146, 255), width=int(size * 0.022))

    # Inner dark brushed chassis
    in_pad = int(size * 0.085)
    d.ellipse((in_pad, in_pad, size - in_pad, size - in_pad), fill=(20, 22, 26, 255), outline=(16, 17, 20, 255), width=int(size * 0.01))

    # Subtle inner amber glow ring
    ring_pad = int(size * 0.14)
    d.ellipse((ring_pad, ring_pad, size - ring_pad, size - ring_pad), outline=(65, 48, 22, 255), width=int(size * 0.008))

    # AirPlay / Hi-Fi broadcast waves (warm amber)
    amber = (255, 181, 71, 255)
    amber_soft = (224, 145, 40, 255)
    for frac, color, w_frac in [(0.21, amber_soft, 0.045), (0.31, amber, 0.05)]:
        p = int(size * frac)
        d.arc((p, p, size - p, size - p), start=212, end=328, fill=color, width=int(size * w_frac))

    # Speaker driver / tweeter dome
    cx, cy = size // 2, int(size * 0.56)
    r_outer = int(size * 0.13)
    d.ellipse((cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer), fill=amber, outline=(255, 220, 140, 255), width=int(size * 0.012))

    # AirPlay base triangle (brushed aluminum)
    tri_top = int(size * 0.64)
    tri_bot = int(size * 0.80)
    tri_half_w = int(size * 0.15)
    d.polygon(
        [(cx, tri_top), (cx - tri_half_w, tri_bot), (cx + tri_half_w, tri_bot)],
        fill=(212, 215, 221, 255),
    )

    return img


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    FRONTEND.mkdir(parents=True, exist_ok=True)

    master = draw_icon(1024)
    png_256 = master.resize((256, 256), Image.Resampling.LANCZOS)
    png_256.save(ASSETS / "icon.png", format="PNG")

    ico_sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    master.save(ASSETS / "icon.ico", format="ICO", sizes=ico_sizes)
    master.save(FRONTEND / "favicon.ico", format="ICO", sizes=[(64, 64), (32, 32), (16, 16)])
    print("Generated assets/icon.png, assets/icon.ico, frontend/favicon.ico")


if __name__ == "__main__":
    main()
