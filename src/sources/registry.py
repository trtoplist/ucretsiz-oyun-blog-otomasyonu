"""Store-source registry.

To add a store: create ``src/sources/<name>.py`` with a function
``fetch(seen, problems, config) -> list[Offer]`` and call ``register(Source(...))``
at import time, then import the module in ``src/sources/__init__.py`` and add its
key to ``enabled_sources`` in config.json.

Rules every source must follow (the pipeline relies on them):
  * Use only the store's own public data; never third-party aggregators.
  * Return only full games that are verifiably free *right now* (price 0 with a real
    original price, or permanently free-to-play), never DLC/demo/bundle/sweepstakes.
  * Honour ``seen`` (skip ids already processed) and never mutate it except for
    documented id migrations.
  * Add problems (``problems.append``) instead of raising on network/parse errors.
  * Product and image URLs must be https and inside the hosts declared below.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..common import Offer

FetchFn = Callable[[dict[str, Any], list[str], dict[str, Any]], "list[Offer]"]


@dataclass(frozen=True)
class Source:
    key: str                      # name used in config.json "enabled_sources"
    store: str                    # label stored in Offer.store (shown in the post)
    url_hosts: frozenset[str]     # allowed hosts for Offer.url
    image_hosts: frozenset[str]   # allowed hosts for Offer.thumbnail
    fetch: FetchFn
    order: int = 100              # lower = checked earlier
    # Optional live health check, used only by dry runs: returns human-readable lines
    # that tell "no offers right now" apart from "the store's response format changed".
    diagnose: Callable[[], list[str]] | None = None


SOURCES: dict[str, Source] = {}


def register(source: Source) -> Source:
    if source.key in SOURCES:
        raise ValueError(f"Duplicate source key: {source.key}")
    SOURCES[source.key] = source
    return source


def supported_stores() -> set[str]:
    return {source.store for source in SOURCES.values()}


def store_hosts(store: str) -> tuple[frozenset[str], frozenset[str]]:
    """Union of URL/image hosts for every source that publishes under this store label."""
    url_hosts: set[str] = set()
    image_hosts: set[str] = set()
    for source in SOURCES.values():
        if source.store == store:
            url_hosts |= source.url_hosts
            image_hosts |= source.image_hosts
    return frozenset(url_hosts), frozenset(image_hosts)
