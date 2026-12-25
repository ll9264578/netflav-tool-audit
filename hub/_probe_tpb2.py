# -*- coding: utf-8 -*-
import re
import requests

P = {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}
s = requests.Session()
s.proxies = P
s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"})

for q in ["JUR-098", "ZZZZ-999999", "ASDF-000000", "JUR-001"]:
    try:
        r = s.get("https://tpb.party/search/" + requests.utils.quote(q) + "/0/99/0", timeout=20)
        h = r.text or ""
        dets = re.findall(r'class="detLink"[^>]*>([^<]+)', h)
        titles = [re.sub(r"<.*?>", "", x).strip()[:45] for x in dets[:3]]
        print("%-14s %d字 magnet=%d detLink=%d" % (
            q, len(h), len(re.findall("magnet:", h)), len(dets)))
        print("   前3标题:", titles)
    except Exception as e:
        print(q, "ERR", str(e)[:55])
