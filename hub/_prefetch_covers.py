#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""电脑侧批量预下载封面。

为什么需要它：手机端的「缓存封面」是逐张等这台电脑去 dmm 图床取，一张 3-4 秒，
一千多张要一小时以上；而且手机 App 一旦被切后台/休眠就断。
把下载挪到电脑侧、多线程跑，跑完写进 hub/covers/，之后手机来取就是读本地磁盘（毫秒级）。

用法：
    python _prefetch_covers.py                # 默认 8 线程，全量
    python _prefetch_covers.py --workers 12
    python _prefetch_covers.py --limit 200    # 只补 200 张，试水
    python _prefetch_covers.py --hot          # 只补「有磁力」的番号封面（最优先）

可以随时中断，下次再跑会跳过已经缓存过的（hub 侧命中磁盘直接回，几乎零成本）。
"""
import argparse
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
COVERS = os.path.join(HERE, "covers")
BASE = "http://127.0.0.1:8899"

# 不走系统代理：本机回环不能被 Clash 之类的代理劫持（会被吐 502）
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get(url, timeout=30):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept": "image/*,*/*",
    })
    with _opener.open(req, timeout=timeout) as r:
        return r.status, r.headers.get("Content-Type", ""), r.read()


def _field(it, name, idx):
    """pool 里每条是紧凑数组（不是对象）：
       [番号, 标题, 时长/热度, 日期, 封面URL, 演员, 厂牌, ...]
       但仍兼容早期写成对象格式的情况。"""
    if isinstance(it, dict):
        return (it.get(name) or "")
    if isinstance(it, (list, tuple)) and len(it) > idx:
        return (it[idx] or "")
    return ""


def collect(only_hot=False):
    """从 hub 现算的 /offline.json 拿封面地址；only_hot 时只要 magnet.sqlite 里有磁力的番号。"""
    st, _, body = http_get(BASE + "/offline.json", timeout=60)
    if st != 200:
        raise SystemExit("拿不到 /offline.json（HTTP %s），先确认 hub 在跑" % st)
    d = json.loads(body.decode("utf-8"))
    pool = d.get("pool") or []

    hot = None
    if only_hot:
        try:
            import sqlite3
            c = sqlite3.connect(os.path.join(HERE, "magnet.sqlite"))
            hot = set()
            for code, in c.execute("select code from magnets where status='ok' and n>0"):
                hot.add(str(code).upper().replace("-", "").replace("_", ""))
            c.close()
        except Exception as e:
            print("[!] 读磁力库失败，改为全量：%s" % e)

    urls, seen = [], set()
    for it in pool:
        cov = str(_field(it, "cover", 4)).strip()
        if not cov or cov in seen:
            continue
        if hot is not None:
            k = str(_field(it, "code", 0)).upper().replace("-", "").replace("_", "")
            if k not in hot:
                continue
        seen.add(cov)
        urls.append((str(_field(it, "code", 0)), cov))
    return urls


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--hot", action="store_true")
    ap.add_argument("--minutes", type=float, default=0)
    args = ap.parse_args()

    if not os.path.isdir(COVERS):
        os.makedirs(COVERS)

    t0 = time.time()
    print("[1/3] 拉离线库清单 …")
    items = collect(only_hot=args.hot)
    if args.limit:
        items = items[:args.limit]
    total = len(items)
    print("      待处理封面 %d 张（%s）" % (total, "仅有磁力的" if args.hot else "全量"))

    lock = threading.Lock()
    stat = {"done": 0, "ok": 0, "fail": 0, "skip": 0}
    deadline = (t0 + args.minutes * 60) if args.minutes else 0

    def one(idx_code_cov):
        code, cov = idx_code_cov
        if deadline and time.time() > deadline:
            return
        u = BASE + "/cover?u=" + urllib.parse.quote(cov, safe="")
        try:
            st, ctype, body = http_get(u, timeout=40)
            ok = (st == 200 and ctype.startswith("image/") and len(body) > 500)
        except Exception:
            ok = False
        with lock:
            stat["done"] += 1
            if ok:
                stat["ok"] += 1
            else:
                stat["fail"] += 1
            if stat["done"] % 20 == 0 or stat["done"] == total:
                el = time.time() - t0
                rate = stat["done"] / el if el else 0
                eta = (total - stat["done"]) / rate / 60 if rate else 0
                print("      %d/%d  成功 %d 失败 %d  %.1f 张/s  剩余约 %.1f 分钟"
                      % (stat["done"], total, stat["ok"], stat["fail"], rate, eta))

    print("[2/3] 并发下载（%d 线程）…" % args.workers)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        list(ex.map(one, items))

    n = len(os.listdir(COVERS)) if os.path.isdir(COVERS) else 0
    el = time.time() - t0
    print("[3/3] 完成：处理 %d，成功 %d，失败 %d，用时 %.1f 分钟"
          % (stat["done"], stat["ok"], stat["fail"], el / 60))
    print("      磁盘上现有封面 %d 个（%.1f MB）"
          % (n, sum(os.path.getsize(os.path.join(COVERS, f)) for f in os.listdir(COVERS)) / 1048576.0))


if __name__ == "__main__":
    main()
