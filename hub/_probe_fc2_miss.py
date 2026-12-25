# -*- coding: utf-8 -*-
"""诊断：为什么有些 FC2 新作详情页拿不到販売日/封面"""
import json, os, re, gzip, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
op = urllib.request.build_opener(urllib.request.ProxyHandler(
    {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}))
op.addheaders = [("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"),
                 ("Accept-Encoding", "gzip"), ("Accept-Language", "ja")]


def get(u, t=30):
    r = op.open(u, timeout=t)
    raw = r.read()
    if r.headers.get("Content-Encoding") == "gzip":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", "replace")


done = set(json.load(open(os.path.join(HERE, "fc2_state.json"), encoding="utf-8"))["done"])
meta = json.load(open(os.path.join(HERE, "fc2_meta.json"), encoding="utf-8"))
miss = [k for k in done if k not in meta]
print("已抓但无元数据:", len(miss), miss[:5])

for k in miss[:3]:
    wid = re.search(r"(\d{6,9})", k).group(1)
    h = get("https://adult.contents.fc2.com/article/%s/" % wid)
    print("\n=== %s len=%d ===" % (wid, len(h)))
    print("  title:", (re.findall(r"<title>(.*?)</title>", h, re.S) or [""])[0][:70].replace("\n", " "))
    print("  含販売日:", "販売日" in h, "| 含 data-tag:", "data-tag" in h,
          "| thumbnail2:", "contents-thumbnail2" in h)
    for kw in ("販売日", "配信日", "公開日"):
        for m in re.finditer(kw, h):
            seg = re.sub(r"\s+", " ", h[m.start():m.start() + 160])
            print("   %s → %s" % (kw, seg[:150]))
            break
    i = h.find("contents-thumbnail2")
    print("  thumb 片段:", re.sub(r"\s+", " ", h[max(0, i - 120):i + 160])[:260] if i > 0 else "无")
