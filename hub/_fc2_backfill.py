# -*- coding: utf-8 -*-
"""FC2 元数据补洞：只给 fc2_meta.json 里「有标题/有日期但缺封面」的条目重抓一次

为什么要单独做：
  · 早先的封面正则只认 .jpg，FC2 新作品大量用 .png，结果 3,227 条封面是空的
  · _crawl_fc2.py 的 --codes 走的是「没补过的番号」，这些条目早就进 done 了，
    喂清单也不会再抓一次 —— 所以需要一个「按缺口重抓」的脚本
  · 只补 has date & no cover 的那批（1,196 条）；封面和日期都缺的基本是已下架，
    抓了也是 29KB 的 404 页，白跑

用法：
  python _fc2_backfill.py --limit 50      # 先试 50 个
  python _fc2_backfill.py                 # 全量补
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
META = os.path.join(HERE, "fc2_meta.json")

_spec = importlib.util.spec_from_file_location("cf2", os.path.join(HERE, "_crawl_fc2.py"))
CF = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CF)

_lock = threading.Lock()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--sleep", type=float, default=0.05)
    args = ap.parse_args()

    meta = json.load(open(META, encoding="utf-8"))
    targets = [k for k, v in meta.items()
               if not v.get("cover") and (v.get("date") or v.get("tags"))]
    if args.limit:
        targets = targets[:args.limit]
    print("[补封面] 目标 %d 条" % len(targets), flush=True)
    if not targets:
        return 0

    stat = {"ok": 0, "gone": 0, "fail": 0, "cover": 0, "date": 0}
    q = list(targets)
    ql = threading.Lock()
    last = [time.time()]
    t0 = time.time()

    def flush():
        tmp = META + ".tmp"
        json.dump(meta, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        if not CF.safe_replace(tmp, META):
            print("[!] meta 被占用，本轮未落盘", flush=True)

    def work(k):
        i = re.sub(r"\D", "", k)
        try:
            h = CF.get(CF.ITEM % i)
        except Exception:                                  # noqa: BLE001
            with _lock:
                stat["fail"] += 1
            return
        gone = ("お探しの商品が見つかりませんでした" in h) or ("商品ID" not in h)
        d = {} if gone else CF.parse(h)
        with _lock:
            stat["ok"] += 1
            if gone:
                stat["gone"] += 1
            else:
                rec = meta[k]
                if d.get("cover"):
                    rec["cover"] = d["cover"]
                    stat["cover"] += 1
                if d.get("date") and not rec.get("date"):
                    rec["date"] = d["date"]
                    stat["date"] += 1
                if d.get("tags") and not rec.get("tags"):
                    rec["tags"] = d["tags"]
                if d.get("seller") and not rec.get("seller"):
                    rec["seller"] = d["seller"]
            n = stat["ok"]
            now = time.time()
            if n % 100 == 0:
                print("[%d/%d] 补到封面 %d 补到日期 %d 已下架 %d 失败 %d | %.1f条/s"
                      % (n, len(targets), stat["cover"], stat["date"],
                         stat["gone"], stat["fail"], n / max(1e-6, now - t0)), flush=True)
            if now - last[0] > 12:
                last[0] = now
                flush()
        time.sleep(args.sleep)

    def runner():
        while True:
            with ql:
                if not q:
                    return
                k = q.pop()
            work(k)

    ths = [threading.Thread(target=runner, daemon=True) for _ in range(max(1, args.workers))]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    flush()
    print("\n[完成] %d 条 / %.1f 分钟 | 补到封面 %d 补到日期 %d 已下架 %d 失败 %d | meta %d 条"
          % (stat["ok"], (time.time() - t0) / 60, stat["cover"], stat["date"],
             stat["gone"], stat["fail"], len(meta)))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
