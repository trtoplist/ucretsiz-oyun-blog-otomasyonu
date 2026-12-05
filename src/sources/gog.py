"""GOG: giveaways, i.e. full games discounted 100% in the public store catalog.

Uses catalog.gog.com (the JSON API the GOG website itself uses; no key needed) for the
candidate list and api.gog.com for the description. The catalog carries no giveaway end
time, so offers are time-limited with an unknown end. Permanently free items (base price
0) are ignored: a giveaway needs a real original price and a final price of exactly 0.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

import requests

from .. import common
from ..common import Offer, clean_store_description, is_https_url
from .registry import Source, register

GOG_CATALOG_URL = "https://catalog.gog.com/v1/catalog"
GOG_DETAILS_URL = "https://api.gog.com/products/{product_id}"
# Public examples of this API use locales such as en-US; tr-TR is not among them and is the
# suspected reason a live dry run got no products (unverified: the sandbox cannot reach GOG).
# diagnose() probes the variants, so the next dry run shows what GOG actually accepts.
# Prices stay Turkey-specific via countryCode/currencyCode; the English description is
# translated to Turkish by the pipeline.
CATALOG_BASE = {"order": "desc:trending", "productType": "in:game",
                "countryCode": "TR", "locale": "en-US", "currencyCode": "TRY"}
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


def source_gog(seen: dict[str, Any], problems: list[str]) -> list[Offer]:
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
            details = common.get_json(GOG_DETAILS_URL.format(product_id=product_id),
                                      params={"expand": "description", "locale": "en-US"})
        except (requests.RequestException, ValueError) as exc:
            problems.append(f"GOG ürün {product_id}: {type(exc).__name__}")
            continue
        details = details if isinstance(details, dict) else {}
        description_obj = details.get("description") if isinstance(details.get("description"), dict) else {}
        description = clean_store_description(description_obj.get("lead") or description_obj.get("full"))
        if not description:
            continue
        image = str(product.get("coverHorizontal") or product.get("coverVertical") or "")
        if not is_https_url(image, GOG_IMAGE_HOSTS):
            image = ""
        found.append(Offer(
            oid, title, description, "GOG", url, image, _genre_names(product), "",
            "Süreli ücretsiz kampanya (GOG hediyesi)", None,
            "GOG resmî mağaza kataloğu · %100 indirim (GOG hesabı gerekir)",
            language_support=_language_support(details), is_timed=True,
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
        out.append("GOG tanılama: iki filtre de çalışıyor ve birleşimleri boş: şu an aktif GOG hediyesi yok")
    elif not combined:
        out.append("GOG tanılama: filtreler doğrulanamadığı için 'hediye yok' sonucuna güvenilmemeli")
    return out


def fetch(seen: dict[str, Any], problems: list[str], config: dict[str, Any]) -> list[Offer]:
    return source_gog(seen, problems)


register(Source("gog", "GOG", GOG_URL_HOSTS, GOG_IMAGE_HOSTS, fetch, order=20, diagnose=diagnose))
