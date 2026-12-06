"""GOG: time-limited giveaways from the official GOG store.

GOG runs its giveaways ("claim it for free on the homepage") through a GIVEAWAY_SECTION on
the gog.com homepage, served by sections.gog.com (the JSON API the homepage itself uses; no
key needed). The giveaway game keeps its normal price in the store catalog, so the old
catalog-only check (price 0 + discounted) never saw one: e.g. "Overclocked: A History of
Violence" (3-5 Dec 2026) was missed. The homepage section is therefore the primary source
and carries the end date. The catalog check is kept as a second path for the rarer
"100% discount in the store" campaigns. api.gog.com supplies the description.
Permanently free items (base price 0) are ignored.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

import requests

from .. import common
from ..common import Offer, clean_store_description, is_https_url, parse_date
from .registry import Source, register

GOG_CATALOG_URL = "https://catalog.gog.com/v1/catalog"
# "2f" is the homepage ("/") page id the gog.com store itself requests.
GOG_HOME_SECTIONS_URL = "https://sections.gog.com/v1/pages/2f"
GOG_SECTION_URL = "https://sections.gog.com/v1/pages/2f/sections/{section_id}"
SECTIONS_PARAMS = {"countryCode": "TR", "locale": "en-US", "currencyCode": "USD"}
GIVEAWAY_SECTION = "GIVEAWAY_SECTION"
SECTION_ID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")
GOG_DETAILS_URL = "https://api.gog.com/products/{product_id}"
# Public examples of this API use locales such as en-US; tr-TR is not among them and is the
# suspected reason a live dry run got no products (unverified: the sandbox cannot reach GOG).
# diagnose() probes the variants, so the next dry run shows what GOG actually accepts.
# Prices stay Turkey-specific via countryCode/currencyCode; the English description is
# translated to Turkish by the pipeline.
CATALOG_BASE = {"order": "desc:trending", "productType": "in:game",
                "countryCode": "TR", "locale": "en-US", "currencyCode": "TRY"}
GOG_HOME_URL = "https://www.gog.com/en/"
GOG_URL_HOSTS = frozenset({"www.gog.com"})
GOG_IMAGE_HOSTS = frozenset({"gog-statics.com"})  # matches images.gog-statics.com etc.
MAX_CANDIDATES = 20
SLUG_RE = re.compile(r"^[a-z0-9_]+$")


def _amount(money: Any) -> Decimal | None:
    value = (money or {}).get("amount") if isinstance(money, dict) else None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        return None


def base_price_text(product: dict[str, Any]) -> str:
    """Normal (pre-giveaway) price as text, e.g. "₺299.00"; "" when the catalog does not give one."""
    price = product.get("price") if isinstance(product.get("price"), dict) else {}
    money = price.get("baseMoney")
    base = _amount(money)
    if base is None or base <= 0:
        return ""
    currency = str((money or {}).get("currency") or "").upper()
    symbol = {"TRY": "₺", "USD": "$", "EUR": "€"}.get(currency, f"{currency} " if currency.isalpha() else "")
    return f"{symbol}{base:.2f}"


def is_giveaway(product: dict[str, Any]) -> bool:
    price = product.get("price") or {}
    final, base = _amount(price.get("finalMoney")), _amount(price.get("baseMoney"))
    return final is not None and base is not None and final == 0 and base > 0


def product_url(product: dict[str, Any]) -> str:
    """Canonical https://www.gog.com/<lang>/game/<slug> URL, or '' if it cannot be trusted."""
    link = str(product.get("storeLink") or "")
    if is_https_url(link, GOG_URL_HOSTS):
        path = urlparse(link).path
        if re.fullmatch(r"(/[a-z]{2})?/game/[a-z0-9_]+/?", path):
            return f"https://www.gog.com{path}"
    slug = str(product.get("slug") or "")
    return f"https://www.gog.com/en/game/{slug}" if SLUG_RE.match(slug) else ""


def _genre_names(product: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for genre in product.get("genres") or []:
        name = genre.get("name") if isinstance(genre, dict) else genre
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return names[:3]


def _language_support(details: dict[str, Any]) -> str:
    languages = details.get("languages")
    if isinstance(languages, dict) and languages:
        if "tr" in languages:
            return "GOG mağaza verisinde Türkçe dil desteği listeleniyor. Ayrıntıları ürün sayfasında kontrol edin."
        return "GOG mağaza verisinde Türkçe dil desteği listelenmiyor."
    return "Mağaza kaynağında doğrulanmadı."


def _details(product_id: str) -> dict[str, Any]:
    details = common.get_json(GOG_DETAILS_URL.format(product_id=product_id),
                              params={"expand": "description", "locale": "en-US"})
    return details if isinstance(details, dict) else {}


def _description(details: dict[str, Any]) -> str:
    description_obj = details.get("description") if isinstance(details.get("description"), dict) else {}
    return clean_store_description(description_obj.get("lead") or description_obj.get("full"))


def _safe_image(*candidates: Any) -> str:
    for candidate in candidates:
        image = str(candidate or "")
        if image.startswith("//"):
            image = "https:" + image
        if is_https_url(image, GOG_IMAGE_HOSTS):
            return image
    return ""


def homepage_giveaways(problems: list[str] | None = None) -> list[dict[str, Any]]:
    """GIVEAWAY_SECTION configs on the gog.com homepage: [{"product": {...}, "endDate": ...}]."""
    def note(text: str) -> None:
        if problems is not None:
            problems.append(text)
    try:
        page = common.get_json(GOG_HOME_SECTIONS_URL, params=SECTIONS_PARAMS)
    except (requests.RequestException, ValueError) as exc:
        note(f"GOG ana sayfa bölümleri: {type(exc).__name__}")
        return []
    sections = page.get("sections") if isinstance(page, dict) else None
    found: list[dict[str, Any]] = []
    for section in sections if isinstance(sections, list) else []:
        if not isinstance(section, dict) or section.get("sectionType") != GIVEAWAY_SECTION:
            continue
        section_id = str(section.get("sectionId") or "")
        if not SECTION_ID_RE.match(section_id):
            continue
        try:
            config = common.get_json(GOG_SECTION_URL.format(section_id=section_id), params=SECTIONS_PARAMS)
        except (requests.RequestException, ValueError) as exc:
            note(f"GOG hediye bölümü: {type(exc).__name__}")
            continue
        props = config.get("properties") if isinstance(config, dict) else None
        if isinstance(props, dict) and isinstance(props.get("product"), dict):
            found.append(props)
    return found


def _resolve_product_id(product: dict[str, Any]) -> str:
    """Giveaway sections normally carry the product id; fall back to a catalog lookup by slug."""
    product_id = str(product.get("id") or "")
    if product_id.isascii() and product_id.isdigit():
        return product_id
    slug, title = str(product.get("slug") or ""), str(product.get("title") or "").strip()
    if not SLUG_RE.match(slug) or not title:
        return ""
    try:
        payload = common.get_json(GOG_CATALOG_URL, params={**CATALOG_BASE, "limit": 10, "query": f"like:{title}"})
    except (requests.RequestException, ValueError):
        return ""
    items = payload.get("products") if isinstance(payload, dict) else None
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and item.get("slug") == slug:
            candidate = str(item.get("id") or "")
            return candidate if candidate.isascii() and candidate.isdigit() else ""
    return ""


def source_gog_homepage(seen: dict[str, Any], problems: list[str]) -> list[Offer]:
    now = datetime.now(timezone.utc)
    found: list[Offer] = []
    for props in homepage_giveaways(problems):
        product = props["product"]
        end = parse_date(props.get("endDate"))
        if end is not None and end <= now:
            continue
        title = str(product.get("title") or "").strip()
        product_id = _resolve_product_id(product)
        url = product_url(product)
        if title and common.EXCLUDED_RE.search(title):
            continue
        if not product_id or not title or not url:
            problems.append(f"GOG hediyesi okunamadı ({title or 'başlıksız'}): ürün kimliği/bağlantısı yok")
            continue
        oid = f"gog:{product_id}"
        if oid in seen:
            continue
        try:
            details = _details(product_id)
        except (requests.RequestException, ValueError) as exc:
            problems.append(f"GOG ürün {product_id}: {type(exc).__name__}")
            continue
        description = _description(details)
        if not description:
            problems.append(f"GOG hediyesi {title}: mağaza açıklaması okunamadı")
            continue
        images = details.get("images") if isinstance(details.get("images"), dict) else {}
        image = _safe_image(product.get("coverHorizontal"), images.get("background"), images.get("logo2x"))
        found.append(Offer(
            oid, title, description, "GOG", url, image, _genre_names(product), "",
            "Süreli ücretsiz kampanya (GOG hediyesi)", end,
            "GOG resmî ana sayfa hediye kampanyası · ana sayfadaki hediye bandından alınır (GOG hesabı gerekir)",
            language_support=_language_support(details), is_timed=True, claim_url=GOG_HOME_URL,
            original_price=base_price_text(product),
        ))
    return found


def source_gog(seen: dict[str, Any], problems: list[str]) -> list[Offer]:
    found = source_gog_homepage(seen, problems)
    known = {offer.id for offer in found}
    return found + [offer for offer in source_gog_catalog(seen, problems) if offer.id not in known]


def source_gog_catalog(seen: dict[str, Any], problems: list[str]) -> list[Offer]:
    try:
        payload = common.get_json(GOG_CATALOG_URL, params={
            **CATALOG_BASE, "limit": 48, "price": "between:0,0", "discounted": "eq:true",
        })
    except (requests.RequestException, ValueError) as exc:
        problems.append(f"GOG: {type(exc).__name__}")
        return []
    products = (payload or {}).get("products") if isinstance(payload, dict) else None
    found: list[Offer] = []
    for product in (products if isinstance(products, list) else [])[:MAX_CANDIDATES]:
        if not isinstance(product, dict) or not is_giveaway(product):
            continue
        product_id = str(product.get("id") or "")
        if not (product_id.isascii() and product_id.isdigit()):
            continue
        oid = f"gog:{product_id}"
        title = str(product.get("title") or "").strip()
        url = product_url(product)
        if oid in seen or not title or not url or common.EXCLUDED_RE.search(title):
            continue
        try:
            details = _details(product_id)
        except (requests.RequestException, ValueError) as exc:
            problems.append(f"GOG ürün {product_id}: {type(exc).__name__}")
            continue
        description = _description(details)
        if not description:
            continue
        image = _safe_image(product.get("coverHorizontal") or product.get("coverVertical"))
        found.append(Offer(
            oid, title, description, "GOG", url, image, _genre_names(product), "",
            "Süreli ücretsiz kampanya (GOG hediyesi)", None,
            "GOG resmî mağaza kataloğu · %100 indirim (GOG hesabı gerekir)",
            language_support=_language_support(details), is_timed=True,
            original_price=base_price_text(product),
        ))
    return found


def _probe(params: dict[str, Any]) -> tuple[str, list[Any] | None]:
    """One catalog request -> (short description of what came back, products list if non-empty)."""
    try:
        payload = common.get_json(GOG_CATALOG_URL, params=params)
    except requests.HTTPError as exc:
        return f"HTTP {getattr(exc.response, 'status_code', '?')}", None
    except (requests.RequestException, ValueError) as exc:
        return f"erişilemedi ({type(exc).__name__})", None
    if not isinstance(payload, dict):
        return f"yanıt türü {type(payload).__name__}", None
    keys = ",".join(sorted(str(k) for k in payload)[:8])
    products = payload.get("products")
    count = len(products) if isinstance(products, list) else None
    return (f"yanıt anahtarları=[{keys}] products={'yok' if count is None else count}",
            products if count else None)


def diagnose() -> list[str]:
    """Dry-run health check: does the live GOG API still look like what the parser expects?"""
    base_params = {**CATALOG_BASE, "limit": 5}
    out: list[str] = []
    section_problems: list[str] = []
    home_giveaways = homepage_giveaways(section_problems)
    if section_problems:
        out.append("GOG tanılama: ana sayfa bölüm servisi okunamadı (" + "; ".join(section_problems) + ")")
    elif not home_giveaways:
        out.append("GOG tanılama: ana sayfada hediye bölümü (GIVEAWAY_SECTION) yok: şu an ana sayfa hediyesi yok")
    for props in home_giveaways:
        product = props["product"]
        end = parse_date(props.get("endDate"))
        out.append(f"GOG tanılama: ana sayfa hediyesi: {str(product.get('title') or '?')[:80]} · "
                   f"kimlik={_resolve_product_id(product) or 'BULUNAMADI'} · "
                   f"bitiş={end.isoformat() if end else 'yok'} · bağlantı={product_url(product) or 'ÜRETİLEMİYOR'}")
    status, products = _probe(base_params)
    if products is None or not isinstance(products[0], dict):
        out.append(f"GOG tanılama: katalog yanıtında 'products' listesi yok ya da boş; API biçimi değişmiş olabilir ({status})")
        if status.startswith("erişilemedi"):
            return out
        variants = {
            "eski ayar locale=tr-TR": {**base_params, "locale": "tr-TR"},
            "locale=en-US, US/USD": {**base_params, "countryCode": "US", "currencyCode": "USD"},
            "productType olmadan": {k: v for k, v in base_params.items() if k != "productType"},
            "sade (yalnızca limit ve order)": {"limit": 5, "order": "desc:trending"},
        }
        for label, params in variants.items():
            out.append(f"GOG tanılama:   deneme [{label}] -> {_probe(params)[0]}")
        return out
    sample = products[0]
    price = sample.get("price") or {}
    price_ok = _amount(price.get("finalMoney")) is not None and _amount(price.get("baseMoney")) is not None
    out.append(f"GOG tanılama: katalog yanıt veriyor ({len(products)} örnek ürün); fiyat alanları "
               + ("okunabiliyor" if price_ok else "OKUNAMIYOR (finalMoney/baseMoney bekleniyordu)"))
    out.append("GOG tanılama: ürün bağlantısı " + ("üretilebiliyor" if product_url(sample) else "ÜRETİLEMİYOR (storeLink/slug)"))
    # The homepage giveaway may carry no product id; prove the slug lookup fallback finds a known product.
    if sample.get("id") and sample.get("slug"):
        resolved = _resolve_product_id({"title": sample.get("title"), "slug": sample.get("slug")})
        out.append("GOG tanılama: kimliksiz hediye için slug ile ürün arama "
                   + ("çalışıyor" if resolved == str(sample.get("id")) else "ÇALIŞMIYOR (katalog 'query' araması)"))
    product_id = str(sample.get("id") or "")
    if product_id.isascii() and product_id.isdigit():
        try:
            details = common.get_json(GOG_DETAILS_URL.format(product_id=product_id),
                                      params={"expand": "description", "locale": "en-US"})
            description = details.get("description") if isinstance(details, dict) else None
            has_text = isinstance(description, dict) and bool(clean_store_description(description.get("lead") or description.get("full")))
            out.append("GOG tanılama: ürün açıklaması " + ("okunabiliyor" if has_text else "OKUNAMIYOR (description.lead/full bekleniyordu)"))
        except (requests.RequestException, ValueError) as exc:
            out.append(f"GOG tanılama: ürün servisine erişilemedi ({type(exc).__name__})")
    else:
        out.append("GOG tanılama: örnek ürünün kimliği beklenen biçimde değil")
    def query(extra: dict[str, Any]) -> tuple[list[dict[str, Any]] | None, str]:
        try:
            data = common.get_json(GOG_CATALOG_URL, params={**base_params, "limit": 48, **extra})
        except (requests.RequestException, ValueError) as exc:
            return None, type(exc).__name__
        items = data.get("products") if isinstance(data, dict) else None
        return ([item for item in items if isinstance(item, dict)] if isinstance(items, list) else []), ""

    combined, error = query({"price": "between:0,0", "discounted": "eq:true"})
    if combined is None:
        out.append(f"GOG tanılama: filtreli sorgu başarısız ({error})")
        return out
    giveaways = sum(1 for item in combined if is_giveaway(item))
    out.append(f"GOG tanılama: filtreli sorgu {len(combined)} ürün döndürdü; {giveaways} tanesi hediye ölçütünü karşılıyor")
    # Prove each server-side filter works on its own, so "0 giveaways" can be trusted.
    discounted, _ = query({"discounted": "eq:true"})
    free, _ = query({"price": "between:0,0"})

    def amounts(item: dict[str, Any]) -> tuple[Decimal | None, Decimal | None]:
        price = item.get("price") or {}
        return _amount(price.get("finalMoney")), _amount(price.get("baseMoney"))

    discounted = discounted or []
    free = free or []
    discounted_ok = bool(discounted) and all(f is not None and b is not None and f < b for f, b in map(amounts, discounted))
    free_ok = bool(free) and all(f is not None and f == 0 for f, _ in map(amounts, free))
    out.append("GOG tanılama: 'indirimli' filtresi "
               + (f"çalışıyor ({len(discounted)} ürün)" if discounted_ok
                  else f"DOĞRULANAMADI ({len(discounted)} ürün; GOG'da normalde her zaman indirimli ürün vardır)"))
    out.append("GOG tanılama: 'fiyat 0' filtresi "
               + (f"çalışıyor ({len(free)} ürün, süresiz ücretsiz olanlar dahil)" if free_ok
                  else f"DOĞRULANAMADI ({len(free)} ürün)"))
    local_giveaways = sum(1 for item in discounted if is_giveaway(item))
    if not combined and local_giveaways:
        out.append(f"GOG tanılama: UYARI: birleşik filtre boş döndü ama indirimli listede {local_giveaways} hediye var; filtre ifadesi hediyeyi kaçırıyor")
    elif not combined and discounted_ok and free_ok:
        out.append("GOG tanılama: iki filtre de çalışıyor ve birleşimleri boş: katalogda şu an %100 indirimli oyun yok")
    elif not combined:
        out.append("GOG tanılama: filtreler doğrulanamadığı için 'hediye yok' sonucuna güvenilmemeli")
    return out


def fetch(seen: dict[str, Any], problems: list[str], config: dict[str, Any]) -> list[Offer]:
    return source_gog(seen, problems)


register(Source("gog", "GOG", GOG_URL_HOSTS, GOG_IMAGE_HOSTS, fetch, order=20, diagnose=diagnose))
