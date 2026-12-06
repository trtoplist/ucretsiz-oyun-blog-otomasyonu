"""Put the store's badge on a corner of the cover image for Telegram posts.

The badge is drawn with Pillow (brand colour + store name), so no logo files or image hosting
are needed. To use a real logo instead, drop a transparent PNG at assets/store-logos/<key>.png
(e.g. steam.png); it is used automatically when present. New stores (e.g. Prime Gaming) only
need an entry in STORE_BADGES.
"""
from __future__ import annotations

import io
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

from .common import USER_AGENT

LOGO_DIR = Path(__file__).resolve().parents[1] / "assets" / "store-logos"
MAX_DOWNLOAD = 10 * 1024 * 1024
MAX_WIDTH = 1280

# store name (as in Offer.store) -> (file key, badge text, background colour, text colour)
STORE_BADGES: dict[str, tuple[str, str, str, str]] = {
    "steam": ("steam", "STEAM", "#1b2838", "#66c0f4"),
    "epic games": ("epic", "EPIC GAMES", "#121212", "#ffffff"),
    "gog": ("gog", "GOG", "#86328a", "#ffffff"),
    "prime gaming": ("prime", "PRIME GAMING", "#00a8e1", "#ffffff"),
}


def badge_for(store: str) -> tuple[str, str, str, str] | None:
    return STORE_BADGES.get(store.strip().lower())


def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=size)  # Pillow's bundled scalable font
    except TypeError:  # very old Pillow without sized default font
        return ImageFont.load_default()


def draw_badge(cover: Image.Image, store: str) -> Image.Image:
    spec = badge_for(store)
    if spec is None:
        return cover
    key, text, background, foreground = spec
    image = cover.convert("RGBA")
    width, height = image.size
    margin = max(10, width // 40)
    logo_path = LOGO_DIR / f"{key}.png"
    if logo_path.is_file():
        logo = Image.open(logo_path).convert("RGBA")
        target_h = max(24, height // 7)
        logo = logo.resize((max(1, logo.width * target_h // logo.height), target_h), Image.LANCZOS)
        pad = target_h // 5
        plate = Image.new("RGBA", (logo.width + 2 * pad, logo.height + 2 * pad), (0, 0, 0, 0))
        ImageDraw.Draw(plate).rounded_rectangle((0, 0, plate.width - 1, plate.height - 1),
                                                radius=pad * 2, fill=background)
        plate.alpha_composite(logo, (pad, pad))
    else:
        font = _font(max(16, height // 10))
        left, top, right, bottom = ImageDraw.Draw(image).textbbox((0, 0), text, font=font)
        pad_x, pad_y = (bottom - top) // 2 + 4, (bottom - top) // 3 + 3
        plate = Image.new("RGBA", (right - left + 2 * pad_x, bottom - top + 2 * pad_y), (0, 0, 0, 0))
        draw = ImageDraw.Draw(plate)
        draw.rounded_rectangle((0, 0, plate.width - 1, plate.height - 1), radius=plate.height // 3,
                               fill=background, outline="#ffffff", width=max(1, plate.height // 18))
        draw.text((pad_x - left, pad_y - top), text, font=font, fill=foreground)
    image.alpha_composite(plate, (margin, height - plate.height - margin))  # bottom-left corner
    return image.convert("RGB")


def cover_with_badge(image_url: str, store: str) -> bytes | None:
    """Download the cover and return JPEG bytes with the store badge, or None to send the URL as is."""
    if not image_url or badge_for(store) is None:
        return None
    try:
        response = requests.get(image_url, timeout=30, headers={"User-Agent": USER_AGENT}, stream=True)
        response.raise_for_status()
        data = response.raw.read(MAX_DOWNLOAD + 1, decode_content=True)
        if len(data) > MAX_DOWNLOAD:
            return None
        cover = Image.open(io.BytesIO(data))
        cover.load()
    except (requests.RequestException, UnidentifiedImageError, OSError, ValueError):
        return None
    if cover.width > MAX_WIDTH:
        cover = cover.resize((MAX_WIDTH, cover.height * MAX_WIDTH // cover.width), Image.LANCZOS)
    out = io.BytesIO()
    draw_badge(cover, store).save(out, format="JPEG", quality=88)
    return out.getvalue()
