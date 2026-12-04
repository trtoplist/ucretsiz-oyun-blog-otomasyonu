#!/usr/bin/env python3
"""Build a Blogger theme candidate by adding presentation-only CSS to an exported XML."""

from __future__ import annotations

import argparse
import re
import xml.etree.ElementTree as ET
from pathlib import Path

PUBLISHER = "ca-pub-8645351946396122"
REQUIRED_AD_MARKERS = (
    "adsbygoogle.js?client=ca-pub-8645351946396122",
    "id='AdSense1'",
    "id='AdSense2'",
    "gamekit.com/quests?reflink=fbd0-108807768",
)
WIDGET_NS = "{http://www.google.com/2005/gml/b}"


def widget_signature(text: str) -> list[tuple[str, str, str]]:
    root = ET.fromstring(text)
    return [
        (node.attrib.get("id", ""), node.attrib.get("type", ""), node.attrib.get("visible", ""))
        for node in root.iter(f"{WIDGET_NS}widget")
    ]


def build(source: Path, css_path: Path, output: Path) -> None:
    original = source.read_text(encoding="utf-8")
    css = css_path.read_text(encoding="utf-8").strip()
    normalized_original = re.sub(r"\s+", " ", original)
    if "</b:skin>" not in original:
        raise SystemExit("Kaynakta Blogger b:skin alanı bulunamadı.")
    missing = [marker for marker in REQUIRED_AD_MARKERS if marker not in normalized_original]
    if missing:
        raise SystemExit("Yedekte beklenen reklam/affiliate işareti yok: " + ", ".join(missing))
    if "FSA-GAMER-SEO-OVERRIDES" in original:
        raise SystemExit("Kaynakta tema CSS'i zaten var; yinelemeli ekleme durduruldu.")

    # b:skin is CDATA. Add CSS inside that block so Blogger's XML template remains valid.
    candidate, count = re.subn(
        r"\]\]></b:skin>",
        "\n/* FSA-GAMER-SEO-OVERRIDES */\n" + css + "\n]]></b:skin>",
        original,
        count=1,
    )
    if count != 1:
        raise SystemExit("Tema CSS'i güvenli biçimde eklenemedi.")
    ET.fromstring(candidate)
    if widget_signature(candidate) != widget_signature(original):
        raise SystemExit("Gadget kimlikleri/türleri görünürlükleri değişti; çıktı yazılmadı.")
    for marker in REQUIRED_AD_MARKERS:
        if re.sub(r"\s+", " ", candidate).count(marker) != normalized_original.count(marker):
            raise SystemExit(f"Reklam/affiliate kodu değişti: {marker}")
    if PUBLISHER not in candidate:
        raise SystemExit("AdSense yayıncı kimliği kayboldu; çıktı yazılmadı.")

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(candidate, encoding="utf-8")
    print(f"Blogger tema adayı hazır: {output}")
    print(f"Gadget sayısı ve reklam işaretleri kaynak XML ile aynı: {len(widget_signature(candidate))} gadget")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="Blogger'dan indirilen yedek XML")
    parser.add_argument("--css", type=Path, default=Path("themes/gamer-seo-overrides.css"))
    parser.add_argument("--output", required=True, type=Path, help="Yeni tema adayı XML yolu")
    args = parser.parse_args()
    build(args.source, args.css, args.output)


if __name__ == "__main__":
    main()

