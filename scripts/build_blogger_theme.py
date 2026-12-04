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
SECTION_NS = "{http://www.google.com/2005/gml/b}"


def widget_signature(text: str) -> list[tuple[str, str, str]]:
    root = ET.fromstring(text)
    return sorted([
        (node.attrib.get("id", ""), node.attrib.get("type", ""), node.attrib.get("visible", ""))
        for node in root.iter(f"{WIDGET_NS}widget")
    ])


def widget_payload_signature(text: str) -> list[tuple[str, str]]:
    root = ET.fromstring(text)
    signatures: list[tuple[str, str]] = []
    for node in root.iter(f"{WIDGET_NS}widget"):
        widget_id = node.attrib.get("id", "")
        condition = node.attrib.pop("cond", None)
        payload = ET.tostring(node, encoding="unicode")
        if condition is not None:
            node.attrib["cond"] = condition
        signatures.append((widget_id, payload))
    return sorted(signatures)


def widget_pattern(widget_id: str) -> re.Pattern[str]:
    escaped_id = re.escape(widget_id)
    return re.compile(
        rf"<b:widget\b(?=[^>]*\bid=['\"]{escaped_id}['\"])[^>]*>[\s\S]*?</b:widget>"
    )


def set_widget_condition(widget: str, condition: str) -> str:
    opening = re.search(r"<b:widget\b[^>]*>", widget)
    if not opening:
        raise SystemExit("Gadget başlangıç etiketi bulunamadı.")
    tag = re.sub(r"\scond=(['\"]).*?\1", "", opening.group(0))
    updated = tag[:-1] + f" cond='{condition}'>"
    return widget[:opening.start()] + updated + widget[opening.end():]


def move_widget(text: str, widget_id: str, section_id: str, condition: str | None = None) -> str:
    pattern = widget_pattern(widget_id)
    matches = list(pattern.finditer(text))
    if len(matches) != 1:
        raise SystemExit(f"{widget_id} gadget'i tekil değil; düzenleme durduruldu.")
    widget = matches[0].group(0)
    if condition:
        widget = set_widget_condition(widget, condition)
    text = text[:matches[0].start()] + text[matches[0].end():]

    section_open = re.search(
        rf"<b:section\b(?=[^>]*\bid=['\"]{re.escape(section_id)}['\"])[^>]*>", text
    )
    if not section_open:
        raise SystemExit(f"{section_id} bölümü bulunamadı.")
    section_close = text.find("</b:section>", section_open.end())
    if section_close < 0:
        raise SystemExit(f"{section_id} bölümünün bitişi bulunamadı.")
    return text[:section_close] + "\n" + widget + "\n" + text[section_close:]


def section_placements(text: str) -> dict[str, str]:
    root = ET.fromstring(text)
    placements: dict[str, str] = {}
    for section in root.iter(f"{SECTION_NS}section"):
        section_id = section.attrib.get("id", "")
        for widget in section.findall(f"{WIDGET_NS}widget"):
            placements[widget.attrib.get("id", "")] = section_id
    return placements


def update_layout(text: str) -> str:
    for widget_id, destination, condition in (
        ("ContactForm1", "page_body", 'data:view.url == "https://freesteamkeyalma.blogspot.com/p/iletisim.html"'),
        ("PageList2", "footer", None),
        ("ReportAbuse1", "footer", None),
    ):
        text = move_widget(text, widget_id, destination, condition)
    for widget_id, condition in (
        ("FeaturedPost1", "data:view.isHomepage"),
        ("PopularPosts1", "data:view.isHomepage"),
    ):
        pattern = widget_pattern(widget_id)
        matches = list(pattern.finditer(text))
        if len(matches) != 1:
            raise SystemExit(f"{widget_id} gadget'i tekil değil; koşul eklenmedi.")
        text = text[:matches[0].start()] + set_widget_condition(matches[0].group(0), condition) + text[matches[0].end():]
    footer, count = re.subn(
        r"(<b:section\b(?=[^>]*\bid=['\"]footer['\"])[^>]*\bshowaddelement=)['\"]false['\"]",
        r"\1'true'",
        text,
        count=1,
    )
    if count != 1:
        raise SystemExit("Footer gadget alanı güncellenemedi.")
    placements = section_placements(footer)
    expected = {"ContactForm1": "page_body", "PageList2": "footer", "ReportAbuse1": "footer"}
    if any(placements.get(widget_id) != section_id for widget_id, section_id in expected.items()):
        raise SystemExit("İletişim veya footer gadget yerleşimi doğrulanamadı.")
    return footer


def build(source: Path, css_path: Path, output: Path) -> None:
    original = source.read_text(encoding="utf-8")
    css = css_path.read_text(encoding="utf-8").strip()
    normalized_original = re.sub(r"\s+", " ", original)
    if "</b:skin>" not in original:
        raise SystemExit("Kaynakta Blogger b:skin alanı bulunamadı.")
    missing = [marker for marker in REQUIRED_AD_MARKERS if marker not in normalized_original]
    if missing:
        raise SystemExit("Yedekte beklenen reklam/affiliate işareti yok: " + ", ".join(missing))
    marker = "/* FSA-GAMER-SEO-OVERRIDES */"
    if marker in original:
        candidate, count = re.subn(
            re.escape(marker) + r"[\s\S]*?(?=\]\]></b:skin>)",
            marker + "\n" + css + "\n",
            original,
            count=1,
        )
    else:
        # b:skin is CDATA. Add CSS inside that block so Blogger's XML template remains valid.
        candidate, count = re.subn(
            r"\]\]></b:skin>",
            "\n" + marker + "\n" + css + "\n]]></b:skin>",
            original,
            count=1,
        )
    if count != 1:
        raise SystemExit("Tema CSS'i güvenli biçimde eklenemedi veya güncellenemedi.")
    candidate = update_layout(candidate)
    ET.fromstring(candidate)
    if widget_signature(candidate) != widget_signature(original):
        raise SystemExit("Gadget kimlikleri/türleri görünürlükleri değişti; çıktı yazılmadı.")
    if widget_payload_signature(candidate) != widget_payload_signature(original):
        raise SystemExit("Gadget içerikleri değişti; çıktı yazılmadı.")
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


