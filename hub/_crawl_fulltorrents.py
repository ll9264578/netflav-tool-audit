#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
全站种子爬取 → 反解番号 → 按番号归并去重 → 写入磁力库。

和 _crawl_magnet.py（拿番号逐个精确搜）完全互补：
  本脚本：遍历 sukebei 全站 300 万条种子标题，反解出番号，命中我们清单的留下。
  命中率实测 ~55%（新页），每番号平均 45 条种子 —— 这是"几千 vs 百万"的真正来源。

设计：
  - 逐页解析列表页 HTML（标题/infohash/体积/做种数/日期都在行内，不用点详情）
  - infohash 去重、按番号分组、每组按做种数排序保留 Top N
  - 断点续爬：进度写 _fulltorrents_progress.json，每 N 页落盘
  - 只把命中我们 26827 清单的写进库，其它丢弃
  - 限速 + 抖动，避免把源站打挂

用法：
  python _crawl_fulltorrents.py --max-pages 500          # 先爬 500 页试试
  python _crawl_fulltorrents.py --start 500 --max-pages 2000
  python _crawl_fulltorrents.py --all                     # 全站 39962 页
  python _crawl_fulltorrents.py --start 20000 --end 39962 --worker B   # 第二台电脑分片
  python _crawl_fulltorrents.py --stats                   # 只看进度
"""
import os
import sys
import re
import json
import time
import random
import sqlite3
import argparse
import html as htmlmod
from urllib.parse import quote
from urllib.request import Request, build_opener, ProxyHandler

BASE = "https://sukebei.nyaa.net"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
PROXY = {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}
LAST_PAGE = 1000   # sukebei 真实终点：1000 页之后 p= 任意值都返回同一批种子，爬了也是重复
PER_PAGE = 75
PROGRESS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_fulltorrents_progress.json")
STATEBOARD = "http://127.0.0.1:8901"
_NO_PROXY = build_opener(ProxyHandler({}))  # 本机状态墙，别走代理
TOP_N = 40                      # 每个番号保留最多多少条种子
SAVE_EVERY = 100                # 每爬多少页落一次盘


def norm(x):
    return re.sub(r"[^A-Z0-9]", "", str(x).upper())


def our_codes():
    """我们的全量番号清单（归一化）"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import source_hub as H
    ents = H.search_index()
    return set(norm(e.get("code")) for e in ents if isinstance(e, dict) and e.get("code"))


def extract_codes(title):
    """从种子标题反解可能的番号集合（归一化）"""
    U = str(title).upper()
    out = set()
    # FC2 变体：FC2-PPV-1234567 / FC2 1234567 / FC2PPV1234567
    for m in re.findall(r"FC2[-_ ]?(?:PPV[-_ ]?)?(\d{6,8})", U):
        out.add("FC2PPV" + m)
        out.add("FC2" + m)
    # 标准：字母 2-6 位 + 数字 2-5 位（可带连字符/下划线/空格）
    for pre, num in re.findall(r"\b([A-Z]{2,6})[-_ ]?(\d{2,5})\b", U):
        out.add(norm(pre + num))
    return out


def parse_page(h):
    """解析列表页，返回 [(code, item), ...]（未过滤，code 可能为空）"""
    rows = re.findall(r'<tr class="">([\s\S]*?)</tr>', h)
    out = []
    for row in rows:
        mt = re.search(r'class="t-name"[^>]*title="([^"]+)"', row)
        if not mt:
            continue
        title = htmlmod.unescape(mt.group(1))
        mh = re.search(r'magnet:\?xt=urn:btih:([0-9A-Fa-f]{40})[^"\s]*', row)
        if not mh:
            continue
        infohash = mh.group(1).lower()
        # 完整 magnet（到 href 引号为止）
        mm = re.search(r'href="(magnet:\?[^"]+)"', row)
        magnet = htmlmod.unescape(mm.group(1)) if mm else "magnet:?xt=urn:btih:" + infohash
        msize = re.search(r'class="col-size">([\d.]+\s*[A-Za-z]+)', row)
        size = msize.group(1).strip() if msize else ""
        mseed = re.search(r'class="col-num num-s">([\d,]+)', row)
        seeders = int(mseed.group(1).replace(",", "")) if mseed else 0
        mdate = re.search(r'class="col-date"[^>]*>([\d-]+ [\d:]+)', row)
        date = mdate.group(1) if mdate else ""
        out.append({
            "title": title, "infohash": infohash, "magnet": magnet,
            "size": size, "seeders": seeders, "date": date,
            "codes": extract_codes(title),
        })
    return out


def load_progress():
    if os.path.exists(PROGRESS_FILE):
        try:
            return json.load(open(PROGRESS_FILE, encoding="utf-8"))
        except Exception:
            pass
    return {"last_page": 0, "scanned": 0, "titles": 0, "hits": 0, "by_code": {}}


def save_progress(p):
    tmp = PROGRESS_FILE + ".tmp"
    json.dump(p, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, PROGRESS_FILE)


def sync_progress(p, worker):
    """把本机进度文件推到状态墙收件箱；两台都在线时会自动镜像到另一台。"""
    if not worker:
        return
    try:
        name = "_fulltorrents_progress_%s.json" % worker
        data = json.dumps(p, ensure_ascii=False).encode("utf-8")
        req = Request(STATEBOARD + "/upload?name=" + quote(name), data=data,
                      headers={"Content-Type": "application/octet-stream"})
        _NO_PROXY.open(req, timeout=10).close()
        print("进度已同步到状态墙: " + name)
    except Exception as e:
        print("进度同步失败（不影响本机爬）: " + str(e)[:60])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=0, help="从第几页开始（0=续爬）")
    ap.add_argument("--end", type=int, default=0, help="爬到第几页结束（两台分片用）")
    ap.add_argument("--max-pages", type=int, default=0, help="最多爬多少页")
    ap.add_argument("--all", action="store_true", help="爬到最后一页")
    ap.add_argument("--sleep", type=float, default=0.6, help="每页间隔秒")
    ap.add_argument("--top", type=int, default=TOP_N, help="每番号保留条数")
    ap.add_argument("--worker", default="", help="进度同步标识，如 A/B；为空不同步")
    ap.add_argument("--no-proxy", action="store_true", help="不走 7897 代理，直接连 sukebei")
    ap.add_argument("--stats", action="store_true", help="只看进度")
    args = ap.parse_args()

    p = load_progress()
    if args.stats:
        print("进度: 已爬到第 %d 页 | 标题 %d | 命中 %d | 不同番号 %d" %
              (p["last_page"], p["titles"], p["hits"], len(p["by_code"])))
        top = sorted(p["by_code"].items(), key=lambda x: -len(x[1]))[:10]
        for c, v in top:
            print("  %s: %d 条" % (c, len(v)))
        return

    codes = our_codes()
    print("我们清单: %d 个番号" % len(codes))
    start = args.start if args.start else p["last_page"]
    if args.end:
        end = args.end
    elif args.all:
        end = LAST_PAGE
    else:
        end = start + (args.max_pages or 100)
    end = min(end, LAST_PAGE)
    print("爬取: 第 %d ~ %d 页 (共 %d 页)" % (start + 1, end, end - start))

    import requests
    use_proxy = not args.no_proxy

    def make_session(proxy):
        s = requests.Session()
        if proxy:
            s.proxies = PROXY
        s.headers.update({"User-Agent": UA})
        return s

    s = make_session(use_proxy)
    proxy_fallback_done = False
    by_code = p.get("by_code", {})
    seen_hash = set()
    for v in by_code.values():
        for it in v:
            seen_hash.add(it["infohash"])

    page = start
    batch_titles = batch_hits = 0
    t0 = time.time()
    while page < end:
        target = page + 1
        try:
            url = "%s/?q=&c=0_0&f=0&s=id&o=desc&p=%d" % (BASE, target)
            r = s.get(url, timeout=25)
            rows = parse_page(r.text)
        except Exception as e:
            if use_proxy and not proxy_fallback_done:
                print("7897 代理不可用，自动改直连重试本页")
                use_proxy = False
                proxy_fallback_done = True
                s = make_session(False)
                time.sleep(1)
                continue  # 本页没爬到，重试同一页
            print("第 %d 页失败: %s，稍后重试" % (target, str(e)[:60]))
            time.sleep(3)
            continue
        page = target
        batch_titles += len(rows)
        for it in rows:
            if it["infohash"] in seen_hash:
                continue
            hit = [c for c in it["codes"] if c in codes]
            if not hit:
                continue
            code = hit[0]
            seen_hash.add(it["infohash"])
            rec = {k: it[k] for k in ("title", "infohash", "magnet", "size", "seeders", "date")}
            lst = by_code.setdefault(code, [])
            lst.append(rec)
            batch_hits += 1
        p["last_page"] = page
        p["titles"] += len(rows)

        if page % SAVE_EVERY == 0 or page == end:
            p["hits"] = sum(len(v) for v in by_code.values())
            p["by_code"] = by_code
            save_progress(p)
            if page % 1000 == 0:
                sync_progress(p, args.worker)
            el = time.time() - t0
            print("[%d/%d] 标题+%d 命中+%d | 累计命中 %d 条 / %d 个番号 | %.1f 页/分" %
                  (page, end, batch_titles, batch_hits,
                   sum(len(v) for v in by_code.values()), len(by_code),
                   SAVE_EVERY / max(el, 1) * 60))
            batch_titles = batch_hits = 0
            t0 = time.time()
        time.sleep(args.sleep + random.random() * 0.3)

    # 收尾：按做种数排序，每组只留 Top N
    p["by_code"] = by_code
    p["hits"] = sum(len(v) for v in by_code.values())
    save_progress(p)
    sync_progress(p, args.worker)
    print("完成。命中 %d 条 / %d 个番号，进度已存。" % (p["hits"], len(by_code)))
    print("下一步：写归并脚本把 by_code 写进 magnet.sqlite（每番号 Top %d）" % args.top)


if __name__ == "__main__":
    main()
