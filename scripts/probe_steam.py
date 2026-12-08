"""Read-only probe of Steam's free-game search (maxprice=free)."""
import re
from src import common
from src.sources import steam

total = []
for page in range(1, 9):
    html = common.get_text(steam.STEAM_SEARCH_URL, params={"category1": "998", "maxprice": "free", "sort_by": "Released_DESC",
                                                         "cc": "tr", "l": "english", "page": page})
    p = steam.SteamResultParser(); p.feed(html)
    dates = re.findall(r'class="search_released[^"]*">\s*([^<]*?)\s*<', html)
    revs = re.findall(r'of the ([\d,]+) user reviews', html)
    print(f"sayfa {page}: {len(p.ids)} id, tarih ilk/son={dates[:1]} {dates[-1:]}, inceleme bilgisi olan satır={len(revs)}")
    total += p.ids
print("toplam", len(total), "tekil", len(set(total)))
rows = re.split(r'<a href="https://store.steampowered.com/app/', html)
