# -*- coding: utf-8 -*-
"""验证 tpb.party 对真实番号的磁力命中质量。

从磁力库里挑样本：一部分 sukebei 说无种(miss)，一部分已有磁力(ok)。
走 tpb.party 搜，严格按番号过滤标题，看能命中几条真种子。
只验证不落库。
"""
import re
import sqlite3
import time

import requests

P = {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
s = requests.Session()
s.proxies = P
s.headers.update({"User-Agent": UA})


def norm(c):
    return re.sub(r"[\s\-_]", "", str(c)).upper()


def title_has_code(title, code):
    """严格匹配：标题归一后含完整番号，或含去横线的番号"""
    t = norm(title)
    c = norm(code)
    return c in t


def search(code):
    url = "https://tpb.party/search/%s/0/99/0" % requests.utils.quote(code)
    r = s.get(url, timeout=20)
    h = r.text or ""
    # 海盗湾搜索结果：每行一个 <a class="detLink">标题</a> + magnet 链接
    out = []
    # 抓 magnet + 对应行标题（粗略按 detLink 与 magnet 顺序配对）
    mags = re.findall(r'magnet:\?xt=urn:btih:([0-9A-Fa-f]{40})[^"\']*dn=([^&\">]+)', h)
    for hsh, dn in mags:
        title = requests.utils.unquote(dn).replace("+", " ")
        if title_has_code(title, code):
            out.append((hsh[:10], title[:70]))
    return r.status_code, len(h), len(mags), out


def main():
    c = sqlite3.connect("magnet.sqlite")
    # 挑 10 个 miss（sukebei 说无种）+ 10 个 ok（已有磁力）作对照
    miss = [r[0] for r in c.execute(
        "select code from magnets where status='miss' and n=0 "
        "and code glob '[A-Z]*' order by ts desc limit 10")]
    ok = [r[0] for r in c.execute(
        "select code from magnets where status='ok' and n>0 "
        "and code glob '[A-Z]*' order by ts desc limit 10")]
    print("样本：miss %d 个 / ok %d 个\n" % (len(miss), len(ok)))

    for label, codes in [("【sukebei说无种】", miss), ("【已有磁力对照】", ok)]:
        print("=== %s ===" % label)
        hit_total = 0
        for code in codes:
            try:
                st, ln, nmag, hits = search(code)
                hit_total += 1 if hits else 0
                print("  %-14s %d字 种子%d 严格命中%d %s" % (
                    code, ln, nmag, len(hits),
                    (" ← " + hits[0][1][:40]) if hits else ""))
            except Exception as e:
                print("  %-14s ERR %s" % (code, str(e)[:50]))
            time.sleep(0.4)
        print("  小计：%d/%d 命中\n" % (hit_total, len(codes)))


if __name__ == "__main__":
    main()
