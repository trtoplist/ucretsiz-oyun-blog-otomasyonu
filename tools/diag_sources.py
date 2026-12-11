import os, requests
email = os.environ.get("MYMEMORY_EMAIL", "").strip()
print("MYMEMORY_EMAIL secret var mı:", bool(email))
params = {"q": "A cozy puzzle game about sorting things together with friends.", "langpair": "en|tr", "mt": "1"}
for label, extra in (("e-postasız", {}), ("e-postalı", {"de": email} if email else None)):
    if extra is None:
        continue
    r = requests.get("https://api.mymemory.translated.net/get", params={**params, **extra}, timeout=30)
    data = r.json()
    print(label, r.status_code, data.get("responseStatus"), str((data.get("responseData") or {}).get("translatedText"))[:120])
