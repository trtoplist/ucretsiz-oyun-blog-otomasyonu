"""Short vertical video (Reel) for the Facebook Page, built from the story image's pieces.

9 seconds, 1080x1920, 30 fps, H.264 + AAC 48 kHz: what Meta asks for Reels. The cover grows in and
then zooms slowly, the store logo and title come in, "ÜCRETSİZ" pops, then the old price, the last
day and the "link is in the first comment" note (a Reel cannot carry a link; the Page comments it). The sound is generated
here by ffmpeg (a soft chord and a chime), so there is no music and no copyright question.

Frames are drawn with Pillow and piped to ffmpeg, which must be on PATH (it is on GitHub's
ubuntu runners; the workflow installs it if not).
"""
from __future__ import annotations

import io
import math
import shutil
import sys
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .facebook_story import (GREEN, GREY, H, RED, SUPPORTED, W, WHITE, YELLOW, background, end_text,
                             fit_title, font, rounded, tr_upper)
from .facebook_voice import narrate, wav_seconds
from .store_badge import LOGO_DIR, badge_for, download_image

FPS = 30
DURATION = 9.0
BG = (8, 10, 18)
# soft A-major chord with a slow swell, a chime when "ÜCRETSİZ" pops and a lighter one for the link note
AUDIO = ("aevalsrc='0.05*(sin(2*PI*220*t)+0.7*sin(2*PI*277.18*t)+0.6*sin(2*PI*329.63*t))"
         "*(0.6+0.4*sin(2*PI*0.25*t))*min(1,t/1.0)*min(1,(9-t)/0.6)"
         "+if(gte(t,2.2),0.32*exp(-(t-2.2)*4)*(sin(2*PI*1318.5*(t-2.2))+0.5*sin(2*PI*1975.5*(t-2.2))),0)"
         "+if(gte(t,4.6),0.18*exp(-(t-4.6)*5)*sin(2*PI*1760*(t-4.6)),0)':s=48000:d=9")
# with narration: only the two chimes, quietly, under the voice
CHIMES = ("aevalsrc='if(gte(t,2.2),0.16*exp(-(t-2.2)*4)*(sin(2*PI*1318.5*(t-2.2))+0.5*sin(2*PI*1975.5*(t-2.2))),0)"
          "+if(gte(t,4.6),0.09*exp(-(t-4.6)*5)*sin(2*PI*1760*(t-4.6)),0)':s=48000:d={d}")
VOICE_START = 0.4   # seconds of picture before the voice starts
VOICE_TAIL = 1.2    # seconds after it ends
MAX_DURATION = 89.0  # Facebook Reels: at most 90 seconds


def _ease(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return 1 - (1 - x) ** 3


def _pop(x: float) -> float:
    """Ease with a small overshoot."""
    x = min(max(x, 0.0), 1.0)
    return 1 + 2.9 * (x - 1) ** 3 + 1.9 * (x - 1) ** 2


def _text(text: str, fnt, fill) -> Image.Image:
    left, top, right, bottom = ImageDraw.Draw(Image.new("RGBA", (1, 1))).textbbox((0, 0), text, font=fnt)
    im = Image.new("RGBA", (right - left + 8, bottom - top + 8), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((4 - left, 4 - top), text, font=fnt, fill=fill)
    return im


def _pill(text: str, fnt, fill, color, pad_x: int = 44, pad_y: int = 22) -> Image.Image:
    left, top, right, bottom = ImageDraw.Draw(Image.new("RGBA", (1, 1))).textbbox((0, 0), text, font=fnt)
    w, h = right - left + 2 * pad_x, bottom - top + 2 * pad_y
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=fill)
    draw.text((pad_x - left, pad_y - top), text, font=fnt, fill=color)
    return im


def _put(frame: Image.Image, im: Image.Image, cx: float, cy: float, alpha: float = 1.0,
         scale: float = 1.0, dy: float = 0.0) -> None:
    if alpha <= 0:
        return
    if scale != 1.0:
        im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    if alpha < 1:
        im = im.copy()
        im.putalpha(im.getchannel("A").point(lambda v: int(v * alpha)))
    frame.alpha_composite(im, (int(cx - im.width / 2), int(cy - im.height / 2 + dy)))


POSTER_T = 6.5  # everything is on screen by then

# On-screen words for each Page: the Turkish "Bedava Oyun Alarmı" and the English "Free Game Alarm".
LABELS = {
    "tr": {"header": "BEDAVA OYUN ALARMI", "free": "ÜCRETSİZ", "price": "Normal fiyatı {}",
           "note": "LİNK İLK YORUMDA", "url": "facebook.com/BedavaOyunAlarmi",
           "weekend": "BEDAVA OYNA", "weekend_note": "Hediye değil · %{} indirimde", "weekend_plain": "Hediye değil, geçici"},
    "en": {"header": "FREE GAME ALARM", "free": "FREE", "price": "Regular price {}",
           "note": "LINK IN FIRST COMMENT", "url": "facebook.com/FreeGameAlarm",
           "weekend": "PLAY FREE", "weekend_note": "Not a giveaway · {}% off", "weekend_plain": "Not a giveaway, temporary"},
}
EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def en_end_text(end: datetime | None, free_to_play: bool) -> str:
    if end is not None:
        utc = end.astimezone(timezone.utc)
        return f"Ends {EN_MONTHS[utc.month - 1]} {utc.day}, {utc:%H:%M} UTC"
    return "Free to Play" if free_to_play else "Limited time!"


def scene(cover: Image.Image, info: dict[str, str], end: datetime | None = None,
          note_text: str | None = None, lang: str = "tr", duration: float = DURATION):
    """A function that draws the video's RGB frame at time t (seconds)."""
    words = LABELS["en" if lang == "en" else "tr"]
    cover = cover.convert("RGB")
    bg = background(cover)
    header = _pill(words["header"], font("InterDisplay-Black.otf", 56), RED, WHITE)

    scale = min(960 / cover.width, 560 / cover.height)
    cw, ch = max(1, int(cover.width * scale)), max(1, int(cover.height * scale))
    cover_top = 250 + header.height + 60
    shadow = Image.new("RGBA", (cw + 80, ch + 80), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((40, 50, cw + 40, ch + 50), radius=28, fill=(0, 0, 0, 170))
    shadow = shadow.filter(ImageFilter.GaussianBlur(18))

    # same column as the story image: store, title, ÜCRETSİZ, old price, last day
    items: list[tuple[Image.Image, float, float]] = []  # (layer, centre y, start time)
    y = cover_top + ch + 34
    spec = badge_for(info.get("store", ""))
    logo_path = LOGO_DIR / f"{spec[0]}.png" if spec else None
    if logo_path is not None and logo_path.is_file():
        logo = Image.open(logo_path).convert("RGBA")
        logo = logo.resize((logo.width * 96 // logo.height, 96), Image.LANCZOS)
        items.append((logo, y + 48, 0.9))
        y += 96 + 40
    elif info.get("store"):
        badge = _pill(info["store"].upper() if lang == "en" else tr_upper(info["store"]), font("Inter-Bold.otf", 44), (30, 34, 46), WHITE)
        items.append((badge, y + 16 + badge.height / 2, 0.9))
        y += 16 + badge.height + 30
    title = info.get("title", "") if SUPPORTED.fullmatch(info.get("title", "")) else ""
    if title:
        lines, title_font = fit_title(ImageDraw.Draw(Image.new("RGBA", (1, 1))), title, 960)
        for i, line in enumerate(lines):
            im = _text(line, title_font, WHITE)
            items.append((im, y + im.height / 2, 1.3 + 0.12 * i))
            y += im.height + 10
    y += 26
    weekend = info.get("kind") == "free_weekend"
    free = _text(words["weekend" if weekend else "free"], font("InterDisplay-Black.otf", 150 if not weekend else 128), GREEN)
    free_y = y + free.height / 2
    y += free.height + 14
    free_to_play = info.get("timed") == "0"
    if weekend:
        line = words["weekend_note"].format(info["discount"]) if info.get("discount") else words["weekend_plain"]
        price = _text(line, font("Inter-Bold.otf", 50), GREY)
        items.append((price, y + price.height / 2, 3.1))
        y += price.height + 24
    elif info.get("price") and not free_to_play:
        price = _text(words["price"].format(info["price"]), font("Inter-Bold.otf", 50), GREY)
        items.append((price, y + price.height / 2, 3.1))
        y += price.height + 24
    last = _text((en_end_text if lang == "en" else end_text)(end, free_to_play), font("Inter-Bold.otf", 56), YELLOW)
    items.append((last, y + last.height / 2, 3.6))
    note = _pill(note_text or words["note"], font("InterDisplay-Black.otf", 46), WHITE, (12, 14, 22))
    url = _text(words["url"], font("Inter-SemiBold.otf", 38), GREY)

    dark = Image.new("RGBA", (W, H), (*BG, 255))

    def draw(t: float) -> Image.Image:
        frame = bg.copy()
        k = _ease(t / 0.5)
        _put(frame, header, W / 2, 250 + header.height / 2, k, dy=-60 * (1 - k))
        k = _ease((t - 0.15) / 0.7)
        if k > 0:
            # slow zoom inside the card over the whole clip
            z = 1.0 + 0.12 * t / duration
            sw, sh = cover.width / z, cover.height / z
            x0, y0 = (cover.width - sw) / 2, (cover.height - sh) * 0.45
            art = rounded(cover.resize((cw, ch), Image.LANCZOS, box=(x0, y0, x0 + sw, y0 + sh)), 28)
            s = 0.85 + 0.15 * k
            _put(frame, shadow, W / 2, cover_top + ch / 2 + 10, k, scale=s)
            _put(frame, art, W / 2, cover_top + ch / 2, k, scale=s)
        for layer, cy, start in items:
            k = _ease((t - start) / 0.5)
            _put(frame, layer, W / 2, cy, k, dy=30 * (1 - k))
        if t >= 2.2:
            s = 0.3 + 0.7 * _pop((t - 2.2) / 0.45)
            if t > 3.0:
                s *= 1 + 0.035 * math.sin((t - 3.0) * 2 * math.pi / 1.4)
            _put(frame, free, W / 2, free_y, min(1.0, (t - 2.2) / 0.2), scale=s)
        k = _ease((t - 4.6) / 0.6)
        _put(frame, note, W / 2, 1590 + note.height / 2, k, dy=120 * (1 - k))
        _put(frame, url, W / 2, 1718 + url.height / 2, _ease((t - 5.0) / 0.5))
        fade = max(0.0, (t - (duration - 0.4)) / 0.4)
        if fade:
            frame = Image.blend(frame, dark, fade * 0.85)
        return frame.convert("RGB")

    return draw


def frames(cover: Image.Image, info: dict[str, str], end: datetime | None = None,
           note_text: str | None = None, lang: str = "tr", duration: float = DURATION):
    """Yield the video's RGB frames. The first frame is the finished picture, so that whatever Facebook
    picks as the cover (the story preview uses the first frame) shows the whole offer, not a blur."""
    draw = scene(cover, info, end, note_text, lang, duration)
    yield draw(POSTER_T)
    for n in range(1, int(FPS * duration)):
        yield draw(n / FPS)


def poster(cover: Image.Image, info: dict[str, str], end: datetime | None = None, lang: str = "tr") -> bytes:
    """JPEG of the finished picture, uploaded as the Reel's cover (thumbnail)."""
    out = io.BytesIO()
    scene(cover, info, end, lang=lang)(POSTER_T).save(out, format="JPEG", quality=90)
    return out.getvalue()



def render_reel(cover: Image.Image, info: dict[str, str], end: datetime | None = None, lang: str = "tr",
                narration: bytes | None = None) -> bytes:
    """MP4 bytes of the Reel for one offer. With narration (WAV bytes) the video lasts as long as the
    voice; without it, 9 seconds with the generated sound. Raises RuntimeError when ffmpeg fails."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg yok")
    duration = DURATION
    if narration:
        duration = min(MAX_DURATION, max(DURATION, VOICE_START + wav_seconds(narration) + VOICE_TAIL))
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "reel.mp4"
        if narration:
            voice = Path(tmp) / "voice.wav"
            voice.write_bytes(narration)
            delay = int(VOICE_START * 1000)
            audio_in = ["-f", "lavfi", "-i", CHIMES.format(d=f"{duration:.2f}"), "-i", str(voice),
                        "-filter_complex",
                        f"[2:a]aresample=48000,pan=stereo|c0=c0|c1=c0,adelay={delay}|{delay},"
                        f"apad,atrim=0:{duration:.2f}[v];[1:a]pan=stereo|c0=c0|c1=c0[c];"
                        "[v][c]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]",
                        "-map", "0:v", "-map", "[a]"]
        else:
            audio_in = ["-f", "lavfi", "-i", AUDIO]
        cmd = [ffmpeg, "-y", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
               *audio_in,
               "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
               "-profile:v", "high", "-g", str(FPS * 2), "-keyint_min", str(FPS * 2), "-sc_threshold", "0",
               "-flags", "+cgop", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
               "-movflags", "+faststart", "-shortest", str(out)]
        log = Path(tmp) / "ffmpeg.log"
        with log.open("wb") as err_file:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err_file)
            assert proc.stdin is not None
            try:
                for frame in frames(cover, info, end, lang=lang, duration=duration):
                    proc.stdin.write(frame.tobytes())
            except BrokenPipeError:
                pass
            finally:
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass
            proc.wait(timeout=300)
        if proc.returncode != 0 or not out.is_file():
            raise RuntimeError(f"ffmpeg hatası: {log.read_text(errors='replace')[-300:]}")
        return out.read_bytes()


def reel_video(info: dict[str, str], end: datetime | None = None, lang: str = "tr",
               start: datetime | None = None) -> tuple[bytes, bytes] | None:
    """Download the offer's cover and make the Reel (MP4, cover JPEG), or None when not possible."""
    cover = download_image(info.get("image", ""))
    if cover is None:
        print("Reels: kapak indirilemedi", file=sys.stderr)
        return None
    try:
        narration = narrate(info, end, lang, start)
        return render_reel(cover, info, end, lang, narration), poster(cover, info, end, lang)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"Reels: video üretilemedi: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None
