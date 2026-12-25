#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
netflav 番号榜单抓取器
======================
抓取 netflav5 的分类列表 / 题材列表 / 女优列表，按类别汇总成一份可离线查看的榜单。

用法：
    python rank_scraper.py                     # 默认抓（4 分类 x 25 页 + 24 题材 x 3 页 + 12 页女优）
    python rank_scraper.py --cat-pages 50      # 每个分类抓 50 页（最多 1000 条）
    python rank_scraper.py --no-proxy          # 不走本地代理
    python rank_scraper.py --out 榜单.json      # 只指定数据文件

产物（默认写在脚本同目录 out_rank/ 下）：
    rank_data.json    完整数据
    index.html        离线榜单页（手机/电脑都能开）
    rank.csv          表格版
"""

import argparse
import concurrent.futures as cf
import html as htmllib
import json
import os
import re
import sys
import threading
import time
import urllib.parse

import requests

SITE = "https://netflav5.com"
PROXY = "http://127.0.0.1:7897"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

CATS = [
    ("trending", "/trending", "热门"),
    ("censored", "/censored", "有码"),
    ("uncensored", "/uncensored", "无码"),
    ("chinese", "/chinese-sub", "中文字幕"),
]

# 题材按主题分组，名字必须和站内链接上的中文名完全一致
GENRE_GROUPS = [
    ("人气题材", ["巨乳", "美少女", "女大學生", "成熟的女人", "已婚婦女", "業餘"]),
    ("身份设定", ["女教師", "护士", "OL", "秘書", "女主播", "高中女生"]),
    ("穿着偏好", ["制服", "連褲襪", "角色扮演", "眼鏡", "和服・浴衣"]),
    ("玩法偏好", ["中出", "口交", "顏射", "潮吹", "自慰", "肛交", "多P", "SM", "緊縛", "巨尻"]),
    ("特殊品类", ["單體作品", "合集", "4小時以上作品", "高畫質", "VR専用", "薄馬賽克"]),
]

_thread_local = threading.local()


def session():
    s = getattr(_thread_local, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": UA,
                          "Accept-Language": "zh-CN,zh;q=0.9",
                          "Referer": SITE + "/"})
        s.proxies = {"http": PROXY, "https": PROXY}
        _thread_local.s = s
    return s


def fetch(url, tries=3, timeout=25):
    last = None
    for i in range(tries):
        try:
            r = session().get(url, timeout=timeout)
            if r.status_code == 200 and "__NEXT_DATA__" in r.text:
                return r.text
            raise RuntimeError("HTTP %s 或页面异常" % r.status_code)
        except Exception as e:  # 网络抖动就重试一次新的连接
            last = e
            try:
                session().close()
            except Exception:
                pass
            _thread_local.s = None
            time.sleep(1.2 * (i + 1))
    raise last


def next_data(page):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        raise RuntimeError("找不到 __NEXT_DATA__，站点可能改版")
    return json.loads(m.group(1))


def state(page):
    return next_data(page)["props"]["initialState"] or {}


ACTOR_RX = re.compile(r"^(?:jp|zh|en|cn|ko|amateur)\s*[:：]", re.I)


GENERIC_ACTOR = {"amateur", "素人", "素人（素人）", "不明", "anonymous", "unknown", "其他"}


def has_cjk(s):
    return bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff]", s))


def clean_actors(raw):
    """actors 里混着 jp:/zh:/en: 前缀和重复项：有日文名时丢掉英文译名，去重后最多留 3 个"""
    if not raw:
        return []
    zh, ja, en, plain = [], [], [], []
    for a in raw:
        if isinstance(a, dict):
            a = a.get("name_zh") or a.get("name") or ""
        a = str(a).strip()
        if not a or a.lower() in GENERIC_ACTOR:
            continue
        low = a.lower()
        if low.startswith("zh:"):
            zh.append(ACTOR_RX.sub("", a).strip())
        elif low.startswith("jp:"):
            ja.append(ACTOR_RX.sub("", a).strip())
        elif low.startswith(("en:", "cn:", "ko:", "amateur:")):
            en.append(ACTOR_RX.sub("", a).strip())
        else:
            plain.append(a)
    seq = zh + plain + ja
    # 只要有一个中日文名，英文译名就是重复信息，直接扔掉
    if not any(has_cjk(x) for x in seq):
        seq = en
    out, seen = [], set()
    for a in seq:
        k = a.replace(" ", "").lower()
        if a and k not in seen and a.lower() not in GENERIC_ACTOR:
            seen.add(k)
            out.append(a)
    return out[:3]


TAG_RX = re.compile(r"^(?:\[(?:中字|中文字幕|無碼|无码|字幕|HD|FHD|4K|8K|AI|LTX|破解|UNCENSORED|CH)\]\s*"
                    r"|【(?:中字|中文字幕|無碼|无码|字幕|HD|4K)】\s*)", re.I)


def clean_title(title, code):
    t = (title or "").strip()
    t = TAG_RX.sub("", t)
    if not code:
        return t
    key = re.sub(r"[-\s_]", "", code).upper()
    head = re.sub(r"[-\s_]", "", t).upper()
    if head.startswith(key):
        i, seen = 0, 0
        while i < len(t) and seen < len(key):
            if not re.match(r"[-\s_]", t[i]):
                seen += 1
            i += 1
        t = t[i:]
    return t.lstrip(" :—-·").strip()


def cover_of(doc):
    for k in ("preview_hp", "preview"):
        u = doc.get(k) or ""
        if u.startswith("http"):
            u = (u.replace("awsimgsrc.dmm.co.jp/pics_dig/", "pics.dmm.co.jp/")
                  .replace("pl.jpg", "ps.jpg"))
            return u
    return ""


FC2_RX = re.compile(r"^fc2[\s\-_]*ppv[\s\-_]*(\d{5,8})$", re.I)


def norm_code(code):
    """站内番号风格不统一：fc2-ppv 5019414 / FC2-PPV-5019414 统一成 FC2-5019414；
    cawb073 → CAWB-073；120426_01 → 120426-01"""
    c = str(code or "").strip()
    m = FC2_RX.match(c)
    if m:
        return "FC2-" + m.group(1)
    if re.match(r"^fc2[\s\-_]*\d{5,8}$", c, re.I):
        return "FC2-" + re.sub(r"\D", "", c)
    u = c.upper().replace(" ", "-")
    if re.match(r"^[A-Z]{2,6}\d{2,5}$", u):        # 无横线的标准番号
        return re.sub(r"^([A-Z]{2,6})(\d{2,5})$", r"\1-\2", u)
    if re.match(r"^\d{6}[_-]\d{2,3}$", u):          # 素人日期编号
        return u.replace("_", "-")
    return u


def item_of(doc, cat_key, cat_name):
    code = norm_code(doc.get("code") or doc.get("uCode") or "")
    return {
        "code": code,
        "uCode": doc.get("uCode") or code,
        "title": doc.get("title_zh") or doc.get("title") or "",
        "short": clean_title(doc.get("title_zh") or doc.get("title"), code),
        "cover": cover_of(doc),
        "date": (doc.get("sourceDate") or "")[:10],
        "views": doc.get("views") or 0,
        "videoId": doc.get("videoId") or "",
        "hasMagnets": bool(doc.get("hasMagnets")),
        "magnets": len(doc.get("magnets") or []),
        "actors": clean_actors(doc.get("actors")),
        "cats": [cat_name] if cat_name else [],
        "catKeys": [cat_key] if cat_key else [],
    }


def docs_of(page, key):
    return ((state(page).get(key) or {}).get("docs") or [])


def scan_category(cat_key, path, cat_name, pages, workers_pool):
    urls = ["%s%s?page=%d" % (SITE, path, p) if p > 1 else SITE + path
            for p in range(1, pages + 1)]
    out, ok, fail = [], 0, 0
    futs = {workers_pool.submit(fetch, u): u for u in urls}
    for f in cf.as_completed(futs):
        u = futs[f]
        try:
            docs = docs_of(f.result(), cat_key)
            ok += 1
            for d in docs:
                if d.get("videoId"):
                    out.append(item_of(d, cat_key, cat_name))
        except Exception:
            fail += 1
    return out, ok, fail


def genre_pairs():
    page = fetch(SITE + "/genre")
    pairs = re.findall(r'<a[^>]*href="(/all\?genre=[^"]+)"[^>]*>([\s\S]{0,80}?)</a>', page)
    table = {}
    for href, txt in pairs:
        name = htmllib.unescape(re.sub(r"<[^>]+>", "", txt)).strip()
        if name and name not in table:
            table[name] = htmllib.unescape(href)
    return table


def scan_genre(name, href, pages, pool):
    out = []
    urls = ["%s%s&page=%d" % (SITE, href, p) if p > 1 else SITE + href
            for p in range(1, pages + 1)]
    futs = {pool.submit(fetch, u): u for u in urls}
    for f in cf.as_completed(futs):
        try:
            for d in docs_of(f.result(), "all"):
                if d.get("videoId"):
                    out.append(item_of(d, None, None))
        except Exception:
            pass
    return out


def scan_actress(pages, pool):
    urls = ["%s/actress?page=%d" % (SITE, p) if p > 1 else SITE + "/actress"
            for p in range(1, pages + 1)]
    out = []
    futs = {pool.submit(fetch, u): u for u in urls}
    for f in cf.as_completed(futs):
        try:
            for a in ((state(f.result()).get("actress") or {}).get("docs") or []):
                out.append({
                    "name": a.get("name") or "",
                    "nameEn": a.get("name_en") or "",
                    "type": a.get("type") or "",
                    "videoCount": a.get("videoCount") or 0,
                    "icon": a.get("icon") or "",
                })
        except Exception:
            pass
    return out


def merge(items):
    """同番号合并：分类取并集，views 取大，缺的字段互补"""
    book = {}
    for it in items:
        k = (it["code"] or it["videoId"]).upper().replace("-", "")
        cur = book.get(k)
        if not cur:
            book[k] = dict(it, cats=list(it["cats"]), catKeys=list(it["catKeys"]),
                           genres=[])
            continue
        for c in it["cats"]:
            if c and c not in cur["cats"]:
                cur["cats"].append(c)
        for c in it["catKeys"]:
            if c and c not in cur["catKeys"]:
                cur["catKeys"].append(c)
        cur["views"] = max(cur["views"], it["views"])
        cur["hasMagnets"] = cur["hasMagnets"] or it["hasMagnets"]
        cur["magnets"] = max(cur["magnets"], it["magnets"])
        if not cur["cover"]:
            cur["cover"] = it["cover"]
        if not cur["actors"]:
            cur["actors"] = it["actors"]
        if not cur["short"]:
            cur["short"] = it["short"]
    return list(book.values())


PREFIX_RX = re.compile(r"^([A-Z]{2,8})[-\s]?\d")


def brand_of(code):
    c = (code or "").upper()
    if c.startswith("FC2"):
        return "FC2"
    if re.match(r"^\d{6}-", c):
        return "素人/无码编号"
    m = PREFIX_RX.match(c)
    if not m:
        return "其他"
    p = m.group(1)
    if p in {"HD", "FHD", "AI", "UC", "CH", "PPV", "MP4"}:
        return "其他"
    return p


def build(cat_pages, genre_pages, actress_pages, threads):
    t0 = time.time()
    pool = cf.ThreadPoolExecutor(max_workers=threads)

    print("[1/3] 抓主分类…", file=sys.stderr)
    cats, report = {}, {}
    for key, path, name in CATS:
        items, ok, fail = scan_category(key, path, name, cat_pages, pool)
        cats[key] = {"name": name, "items": items}
        report[name] = (ok, fail, len(items))
        print("    %-5s 成功 %d 页 / 失败 %d 页 / %d 条" % (name, ok, fail, len(items)),
              file=sys.stderr)

    print("[2/3] 抓题材…", file=sys.stderr)
    table = genre_pairs()
    genres, gstat = [], []
    member = {}   # 番号 -> 题材名列表
    jobs = []
    for group, names in GENRE_GROUPS:
        for n in names:
            if n in table:
                jobs.append((group, n, table[n]))
            else:
                gstat.append((group, n, 0, "站内无此题材"))
    for group, name, href in jobs:
        g = merge(scan_genre(name, href, genre_pages, pool))
        for it in g:
            member.setdefault((it["code"] or it["videoId"]).upper().replace("-", ""), [])
            if name not in member[(it["code"] or it["videoId"]).upper().replace("-", "")]:
                member[(it["code"] or it["videoId"]).upper().replace("-", "")].append(name)
        genres.append({"group": group, "name": name, "items": g})
        gstat.append((group, name, len(g), ""))
        print("    %-4s %-10s %d 条" % (group, name, len(g)), file=sys.stderr)

    print("[3/3] 抓女优…", file=sys.stderr)
    actors = scan_actress(min(actress_pages, 1), pool)
    actors.sort(key=lambda a: -a["videoCount"])
    print("    女优名录 %d 位（站点分页已失效，只取到首页）" % len(actors), file=sys.stderr)
    pool.shutdown(wait=True)

    # 汇总去重
    all_items = []
    for k in cats:
        all_items.extend(cats[k]["items"])
    for g in genres:
        all_items.extend(g["items"])
    merged = merge(all_items)

    for it in merged:
        it["brand"] = brand_of(it["code"])
        it["genres"] = member.get((it["code"] or it["videoId"]).upper().replace("-", ""), [])

    # 女优榜：按这批榜单里出现的次数排（站内 actress 分页只能用首页，作品数只对首页 48 位有效）
    known = {a["name"]: a for a in actors}
    act_book = {}
    for it in merged:
        for name in it["actors"]:
            if not has_cjk(name):
                continue
            a = act_book.setdefault(name, {"name": name, "count": 0, "views": 0,
                                           "cover": "", "samples": [],
                                           "type": "", "known": 0})
            a["count"] += 1
            a["views"] += it["views"]
            if not a["cover"] and it["cover"]:
                a["cover"] = it["cover"]
            if len(a["samples"]) < 3:
                a["samples"].append(it["code"])
            if name in known:
                a["type"] = known[name]["type"]
                a["known"] = known[name]["videoCount"]
    actor_rank = sorted(act_book.values(), key=lambda a: (-a["count"], -a["views"]))[:300]

    # 总榜：所有分类合并后按人气排
    overall = sorted(merged, key=lambda x: -x["views"])[:200]

    # 分类榜（按人气排，热度相同看日期）
    def rank(lst):
        return sorted(lst, key=lambda x: (-x["views"], x["date"]))

    cat_rank = {}
    for key in cats:
        pool_items = [i for i in merged if cats[key]["name"] in i["cats"]]
        cat_rank[key] = {"name": cats[key]["name"], "items": rank(pool_items)}

    # 厂牌榜
    brands = {}
    for it in merged:
        b = brands.setdefault(it["brand"], {"name": it["brand"], "count": 0,
                                            "views": 0, "covers": []})
        b["count"] += 1
        b["views"] += it["views"]
        if len(b["covers"]) < 4 and it["cover"]:
            b["covers"].append(it["cover"])
    brand_rank = sorted(brands.values(), key=lambda b: -b["count"])

    data = {
        "generatedAt": time.strftime("%Y-%m-%d %H:%M"),
        "site": SITE,
        "elapsed": round(time.time() - t0, 1),
        "stats": {
            "unique": len(merged),
            "raw": len(all_items),
            "byCat": {cats[k]["name"]: len(cat_rank[k]["items"]) for k in cats},
            "hasMagnet": sum(1 for i in merged if i["hasMagnets"]),
            "genres": len(genres),
            "actresses": len(actor_rank),
            "failPages": sum(v[1] for v in report.values()),
        },
        "categories": [cat_rank[k] for k in ("trending", "censored", "uncensored", "chinese")],
        "overall": overall,
        "genres": genres,
        "genreStats": [{"group": g, "name": n, "count": c, "note": s} for g, n, c, s in gstat],
        "actresses": actors,
        "actorRank": actor_rank,
        "brands": brand_rank,
        "items": merged,
    }
    return data


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="netflav 番号榜单抓取")
    ap.add_argument("--cat-pages", type=int, default=25, help="每个分类抓多少页（20 条/页）")
    ap.add_argument("--genre-pages", type=int, default=3, help="每个题材抓多少页")
    ap.add_argument("--actress-pages", type=int, default=12, help="女优列表抓多少页（48 位/页）")
    ap.add_argument("--threads", type=int, default=4, help="并发数")
    ap.add_argument("--no-proxy", action="store_true")
    ap.add_argument("--out", default="out_rank/rank_data.json")
    args = ap.parse_args()

    if args.no_proxy:
        PROXY = None

    data = build(args.cat_pages, args.genre_pages, args.actress_pages, args.threads)
    out = args.out
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("\n数据已写入 %s（%d 条 / 用时 %ss）"
          % (out, data["stats"]["unique"], data["elapsed"]), file=sys.stderr)
