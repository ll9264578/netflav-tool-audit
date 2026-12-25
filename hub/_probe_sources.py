# -*- coding: utf-8 -*-
"""候选源可达性探测：只测能不能连、返回什么，不抓正文、不落库。

用法： python _probe_sources.py
走 7897 代理，浏览器 UA，超时 12s。输出每个站的状态码/耗时/标题/是否被反爬拦。
"""
import concurrent.futures as cf
import re
import time

import requests

PROXY = "http://127.0.0.1:7897"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 番号元数据站（爬作品条目：番号/标题/日期/演员）
CODE_SITES = [
    ("netflav",   "https://netflav5.com/trending"),
    ("javdb",     "https://javdb.com"),
    ("javbus",    "https://www.javbus.com"),
    ("jav321",    "https://www.jav321.com"),
    ("javlibrary","https://www.javlibrary.com/ja/"),
    ("r18.dev",   "https://r18.dev"),
    ("javinfo",   "https://api.javinfo.dev"),
    ("dmm",       "https://www.dmm.co.jp"),
]

# 磁力/BT 聚合站（拿番号找种子）
MAG_SITES = [
    ("sukebei.si",   "https://sukebei.nyaa.si/?page=rss&q=JUR-001&c=0_0&f=0"),
    ("sukebei.net",  "https://sukebei.nyaa.net/?page=rss&q=JUR-001&c=0_0&f=0"),
    ("bt4g.xyz",     "https://bt4g.xyz/search/JUR-001"),
    ("bt4g.mobi",    "https://bt4g.mobi/search/JUR-001"),
    ("1337x",        "https://1337x.to/search/JUR-001/1/"),
    ("piratebay",    "https://thepiratebay.org/search/JUR-001/0/99/0"),
    ("btsow",        "https://btsow.mobi/search/JUR-001"),
    ("torrentsee",   "https://torrentsee.pw"),
]


def title_of(html):
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    if not m:
        return ""
    return re.sub(r"\s+", " ", m.group(1)).strip()[:70]


def probe(item):
    name, url = item
    s = requests.Session()
    s.proxies = {"http": PROXY, "https": PROXY}
    s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,ja;q=0.8,en;q=0.7"})
    t0 = time.time()
    try:
        r = s.get(url, timeout=12, allow_redirects=True)
        dt = time.time() - t0
        html = r.text or ""
        ttl = title_of(html)
        flag = ""
        low = html.lower()
        if "just a moment" in low or "cloudflare" in low and r.status_code == 403:
            flag = " [Cloudflare拦]"
        elif r.status_code in (403, 451):
            flag = " [403/地域封]"
        elif "captcha" in low and len(html) < 20000:
            flag = " [验证码]"
        elif r.status_code == 200 and len(html) < 500 and not ttl:
            flag = " [空响应]"
        return "%-12s %3d  %5.1fs  %7d字  %s%s" % (
            name, r.status_code, dt, len(html), ttl, flag)
    except Exception as e:
        dt = time.time() - t0
        return "%-12s ERR  %5.1fs  %s" % (name, dt, str(e)[:70])


def run(label, sites):
    print("\n===== %s =====" % label)
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        for line in ex.map(probe, sites):
            print(line)


if __name__ == "__main__":
    run("番号元数据站", CODE_SITES)
    run("磁力/BT 聚合站", MAG_SITES)
