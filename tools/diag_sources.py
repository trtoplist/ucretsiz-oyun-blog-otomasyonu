import requests
from src.common import USER_AGENT
for q in ["A cozy puzzle game about sorting things together with friends.", "Hello world, this is a test sentence."]:
    try:
        r = requests.get("https://api.mymemory.translated.net/get", params={"q": q, "langpair": "autodetect|tr", "mt": "1"}, timeout=30, headers={"User-Agent": USER_AGENT})
        print(r.status_code, r.headers.get("content-type"), r.text[:400])
    except Exception as e:
        print("EXC", type(e).__name__, e)
    r = requests.get("https://api.mymemory.translated.net/get", params={"q": q, "langpair": "en|tr"}, timeout=30)
    print("en|tr:", r.status_code, r.text[:300])
