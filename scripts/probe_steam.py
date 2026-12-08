"""Read-only probe of Steam's free-game search (maxprice=free)."""
import re
from src import common

URL = "https://store.steampowered.com/search/results/"
start, rows_all = 0, []
for _ in range(20):
    data = common.get_json(URL, params={"category1": "998", "maxprice": "free", "sort_by": "Released_DESC", "cc": "tr",
                                        "l": "english", "start": start, "count": 100, "infinite": 1})
    html = data.get("results_html", "")
    rows = re.split(r'(?=<a href="https://store\.steampowered\.com/app/)', html)[1:]
    if not rows:
        break
    for r in rows:
        app = re.search(r'data-ds-appid="(\d+)"', r)
        title = re.search(r'class="title">([^<]*)<', r)
        date = re.search(r'class="search_released[^"]*">\s*([^<]*?)\s*<', r)
        rev = re.search(r'of the ([\d,]+) user reviews', r)
        rows_all.append((app and app.group(1), title and title.group(1), date and date.group(1), int(rev.group(1).replace(",", "")) if rev else 0))
    print(f"start={start}: {len(rows)} satır, total_count={data.get('total_count')}, son tarih={rows_all[-1][2]}")
    start += len(rows)
print("toplam satır", len(rows_all))
for row in rows_all:
    if row[3] >= 100:
        print("  >=100 inceleme:", row)
