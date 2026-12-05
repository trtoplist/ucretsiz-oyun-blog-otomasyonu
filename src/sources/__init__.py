from .registry import SOURCES, Source, register, store_hosts, supported_stores  # noqa: F401

# Importing the modules registers them.
from . import epic, gog, steam, steam_promo  # noqa: E402,F401
