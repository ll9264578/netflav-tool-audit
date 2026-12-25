# -*- coding: utf-8 -*-
import re
import requests

P = {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
s = requests.Session()
s.proxies = P
s.headers.update({"User-Agent": UA})

urls = [
    "https://thepiratebay.org/search/JUR-001/0/99/0",
    "https://thepiratebay.org/search.php?q=JUR-001",
    "https://thepiratebay.org/api.php?q=JUR-001",
    "https://tpb.party/search/JUR-001/0/99/0",
]
for u in urls:
    try:
        r = s.get(u, timeout=15)
        h = r.text or ""
        mags = re.findall(r"magnet:\?[^\"'< ]+", h)
        print("%-50s %d %6d字 magnet=%d" % (u[:50], r.status_code, len(h), len(mags)))
        if mags:
            print("   e.g.", mags[0][:90])
    except Exception as e:
        print(u[:50], "ERR", str(e)[:55])
