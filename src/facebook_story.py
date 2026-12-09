"""Vertical 1080x1920 story image for the Facebook Page (Turkish).

A Page story through the Graph API can only be a photo or a video: no link sticker and no
"share post to story". So the image itself tells the viewer that the game is free, where, until
when, and that the link is in the Page's post. The top and bottom ~13% stay free of text, because
Facebook draws its own bar and reply box there.
"""
from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .store_badge import LOGO_DIR, badge_for, download_image

FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
W, H = 1080, 1920
TR_TZ = ZoneInfo("Europe/Istanbul")
MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül",
          "Ekim", "Kasım", "Aralık"]
RED = (229, 57, 53)
GREEN = (46, 204, 113)
YELLOW = (255, 214, 0)
WHITE = (255, 255, 255)
GREY = (200, 205, 215)
SUPPORTED = re.compile(r"[\u0020-\u024F\u0370-\u04FF\u2010-\u2027\u2122]+")


def font(name: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(str(FONT_DIR / name), size)
    except OSError:
        return ImageFont.load_default(size=size)


def tr_upper(text: str) -> str:
    return text.replace("i", "İ").replace("ı", "I").upper()


def text_width(draw: ImageDraw.ImageDraw, text: str, fnt) -> int:
    left, _, right, _ = draw.textbbox((0, 0), text, font=fnt)
    return right - left


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        if lines and text_width(draw, f"{lines[-1]} {word}", fnt) <= max_width:
            lines[-1] = f"{lines[-1]} {word}"
        else:
            lines.append(word)
    return lines


def fit_title(draw: ImageDraw.ImageDraw, title: str, max_width: int) -> tuple[list[str], object]:
    """Largest size at which the title fits in at most 3 lines; a longer title is cut with "…"."""
    for size in (92, 84, 76, 68, 60, 54):
        fnt = font("InterDisplay-Black.otf", size)
        lines = wrap(draw, title, fnt, max_width)
        if len(lines) <= 3 and all(text_width(draw, line, fnt) <= max_width for line in lines):
            return lines, fnt
    lines = wrap(draw, title, fnt, max_width)[:3]
    while text_width(draw, lines[-1] + "…", fnt) > max_width and len(lines[-1]) > 1:
        lines[-1] = lines[-1][:-1]
    lines[-1] = lines[-1].rstrip() + "…"
    return lines, fnt


def center_text(draw: ImageDraw.ImageDraw, y: int, text: str, fnt, fill, stroke: int = 0) -> int:
    left, top, right, bottom = draw.textbbox((0, 0), text, font=fnt, stroke_width=stroke)
    draw.text(((W - (right - left)) // 2 - left, y - top), text, font=fnt, fill=fill,
              stroke_width=stroke, stroke_fill=(0, 0, 0))
    return y + (bottom - top)


def pill(draw: ImageDraw.ImageDraw, y: int, text: str, fnt, fill, color, pad_x: int = 44, pad_y: int = 22) -> int:
    left, top, right, bottom = draw.textbbox((0, 0), text, font=fnt)
    w, h = right - left + 2 * pad_x, bottom - top + 2 * pad_y
    x = (W - w) // 2
    draw.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=fill)
    draw.text((x + pad_x - left, y + pad_y - top), text, font=fnt, fill=color)
    return y + h


def rounded(image: Image.Image, radius: int) -> Image.Image:
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, image.width - 1, image.height - 1), radius=radius, fill=255)
    out = image.convert("RGBA")
    out.putalpha(mask)
    return out


def background(cover: Image.Image) -> Image.Image:
    bg = ImageOps.fit(cover.convert("RGB"), (W, H), Image.LANCZOS)
    bg = bg.filter(ImageFilter.GaussianBlur(40))
    shade = Image.new("RGB", (W, H), (8, 10, 18))
    bg = Image.blend(bg, shade, 0.62).convert("RGBA")
    # darker towards top and bottom, where the text sits
    grad = Image.new("L", (1, H))
    for y in range(H):
        edge = min(y, H - 1 - y) / (H / 2)
        grad.putpixel((0, y), int(150 * (1 - edge) ** 2))
    black = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    black.putalpha(grad.resize((W, H)))
    bg.alpha_composite(black)
    return bg


def end_text(end: datetime | None, free_to_play: bool) -> str:
    if end is not None:
        local = end.astimezone(TR_TZ)
        return f"Son gün: {local.day} {MONTHS[local.month - 1]}, {local:%H:%M}"
    return "Süresiz ücretsiz" if free_to_play else "Sınırlı süre!"


def render_story(cover: Image.Image, info: dict[str, str], end: datetime | None = None) -> bytes:
    """JPEG bytes of the story for one offer (info as parsed from a blog post)."""
    image = background(cover)
    draw = ImageDraw.Draw(image)

    # header, below Facebook's own top bar
    y = pill(draw, 250, "BEDAVA OYUN ALARMI", font("InterDisplay-Black.otf", 56), RED, WHITE)

    # the cover, as large as fits
    art = cover.convert("RGB")
    max_w, max_h = 960, 560
    scale = min(max_w / art.width, max_h / art.height)
    art = art.resize((max(1, int(art.width * scale)), max(1, int(art.height * scale))), Image.LANCZOS)
    art = rounded(art, 28)
    x, top = (W - art.width) // 2, y + 60
    shadow = Image.new("RGBA", (art.width + 80, art.height + 80), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((40, 50, art.width + 40, art.height + 50), radius=28, fill=(0, 0, 0, 170))
    image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18)), (x - 40, top - 40))
    image.alpha_composite(art, (x, top))
    y = top + art.height

    # store badge under the cover (not on it, so the game's logo stays readable)
    spec = badge_for(info.get("store", ""))
    logo = LOGO_DIR / f"{spec[0]}.png" if spec else None
    if logo is not None and logo.is_file():
        plate = Image.open(logo).convert("RGBA")
        plate = plate.resize((plate.width * 96 // plate.height, 96), Image.LANCZOS)
        image.alpha_composite(plate, ((W - plate.width) // 2, y + 34))
        y += 34 + 96 + 40
    else:
        y += 50
        if info.get("store"):
            y = pill(draw, y, tr_upper(info["store"]), font("Inter-Bold.otf", 44), (30, 34, 46), WHITE) + 30

    # title (the bundled font has Latin, Greek and Cyrillic; other scripts are left to the cover art)
    title = info.get("title", "") if SUPPORTED.fullmatch(info.get("title", "")) else ""
    lines, title_font = fit_title(draw, title, 960) if title else ([], None)
    for line in lines:
        y = center_text(draw, y, line, title_font, WHITE) + 18
    y += 26

    # free + old price
    free_to_play = info.get("timed") == "0"
    y = center_text(draw, y, "ÜCRETSİZ", font("InterDisplay-Black.otf", 150), GREEN) + 22
    if info.get("price") and not free_to_play:
        price_font = font("Inter-Bold.otf", 50)
        label = f"Normal fiyatı {info['price']}"
        y = center_text(draw, y, label, price_font, GREY) + 24
    y += 10
    center_text(draw, y, end_text(end, free_to_play), font("Inter-Bold.otf", 56), YELLOW)

    # link note, above Facebook's reply box
    note_font = font("InterDisplay-Black.otf", 46)
    bottom = 1590
    pill(draw, bottom, "LİNK SAYFADAKİ GÖNDERİDE", note_font, WHITE, (12, 14, 22))
    center_text(draw, bottom + 128, "facebook.com/BedavaOyunAlarmi", font("Inter-SemiBold.otf", 38), GREY)

    out = io.BytesIO()
    image.convert("RGB").save(out, format="JPEG", quality=90)
    return out.getvalue()


def story_image(info: dict[str, str], end: datetime | None = None) -> bytes | None:
    """Download the offer's cover and draw the story, or None when there is no usable cover."""
    cover = download_image(info.get("image", ""))
    if cover is None:
        return None
    try:
        return render_story(cover, info, end)
    except (OSError, ValueError):
        return None
