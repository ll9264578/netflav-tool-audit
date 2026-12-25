#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
把 _crawl_fulltorrents.py 爬到的种子（_fulltorrents_progress.json）归并进磁力库。

- 反解的番号是归一化的（SSIS698），库里存的是原番号（SSIS-698）——需要映射回去
- 按 infohash 去重，与已存在的 ok 记录合并，不丢已有好数据
- 按 seeders 排序，每番号保留 Top N
- 全部落盘后 status='ok'，n=条目数
"""
import os
import re
import json
import sqlite3
import argparse
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRESS_FILE = os.path.join(HERE, "_fulltorrents_progress.json")
DB = os.path.join(HERE, "magnet.sqlite")


def norm(x):
    return re.sub(r"[^A-Z0-9]", "", str(x).upper())


def size_to_mb(s):
    m = re.match(r"([\d.]+)\s*([KMGT]i?B)", str(s), re.I)
    if not m:
        return 0
    v = float(m.group(1))
    u = m.group(2).upper().replace("I", "")
    return int(v * {"KB": 1/1024, "MB": 1, "GB": 1024, "TB": 1024*1024}.get(u, 1))


def hash_of(magnet):
    m = re.search(r"btih:([0-9A-Fa-f]{40})", magnet or "")
    return m.group(1).lower() if m else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=40, help="每番号保留条数")
    ap.add_argument("--progress", action="append", default=[],
                    help="额外进度文件，可多次传；默认也会收 _stateboard_inbox 里同步过来的")
    ap.add_argument("--dry", action="store_true", help="只统计不写库")
    args = ap.parse_args()

    # 本机进度 + 两台电脑经状态墙镜像过来的进度，全部合并（infohash 去重在后面做）
    import glob
    files = [PROGRESS_FILE]
    files += sorted(glob.glob(os.path.join(HERE, "_stateboard_inbox", "_fulltorrents_progress_*.json")))
    files += args.progress
    seen_files, by_code, max_page = set(), {}, 0
    for fp in files:
        fp = os.path.abspath(fp)
        if fp in seen_files or not os.path.isfile(fp):
            continue
        seen_files.add(fp)
        try:
            pj = json.load(open(fp, encoding="utf-8"))
        except Exception as e:
            print("跳过坏进度文件 %s: %s" % (os.path.basename(fp), str(e)[:40]))
            continue
        n = 0
        for code, seeds in pj.get("by_code", {}).items():
            by_code.setdefault(code, []).extend(seeds)
            n += len(seeds)
        max_page = max(max_page, int(pj.get("last_page") or 0))
        print("  %s: %d 个番号 / %d 条 / 到第 %d 页" %
              (os.path.basename(fp), len(pj.get("by_code", {})), n, pj.get("last_page", 0)))
    print("合计: %d 个进度文件, %d 个番号, %d 条种子（去重前）, 最高第 %d 页" %
          (len(seen_files), len(by_code), sum(len(v) for v in by_code.values()), max_page))

    # 归一化番号 → 原番号映射（库里用原番号，反解是归一化的）
    import sys
    sys.path.insert(0, HERE)
    import source_hub as H
    ents = H.search_index()
    code_map = {}
    for e in ents:
        if isinstance(e, dict) and e.get("code"):
            code_map.setdefault(norm(e["code"]), e["code"])

    c = sqlite3.connect(DB)
    updated = added = skipped = 0
    new_items_total = 0
    for ncode, seeds in by_code.items():
        real = code_map.get(ncode)
        if not real:
            skipped += len(seeds)
            continue
        # 已有记录
        row = c.execute("select items,n,status from magnets where code=?", (real,)).fetchone()
        merged = {}
        if row and row[0]:
            try:
                old = json.loads(row[0])
            except Exception:
                old = []
            for it in old:
                h = hash_of(it.get("magnet", ""))
                if h:
                    merged[h] = it
        # 新种子
        for s in seeds:
            h = s.get("infohash") or hash_of(s.get("magnet", ""))
            if not h or h in merged:
                continue
            merged[h] = {
                "title": s["title"],
                "size": s.get("size", ""),
                "mb": size_to_mb(s.get("size", "")),
                "date": s.get("date", ""),
                "seeders": int(s.get("seeders") or 0),
                "magnet": s["magnet"],
            }
        if not merged:
            continue
        ordered = sorted(merged.values(), key=lambda x: -int(x.get("seeders") or 0))[:args.top]
        new_items_total += len(ordered)
        if args.dry:
            continue
        payload = json.dumps(ordered, ensure_ascii=False)
        cur = c.execute("update magnets set items=?, n=?, status='ok', ts=? where code=?",
                        (payload, len(ordered), time.time(), real))
        if cur.rowcount:
            updated += 1
        else:
            # 库里没有这个番号：必须 insert，之前只 update 会静默丢掉新增
            c.execute("insert into magnets(code,ts,at,n,items,status) values(?,?,?,?,?,'ok')",
                      (real, time.time(), time.strftime("%Y-%m-%d"), len(ordered), payload))
            added += 1
    if not args.dry:
        c.commit()
    print("映射回原番号: %d 命中 / %d 跳过" % (len(by_code) - (skipped > 0), skipped))
    if args.dry:
        print("[DRY] 预计可归并 %d 条种子（Top %d/番号）" % (new_items_total, args.top))
    else:
        print("写库完成: 更新 %d 个番号, 新增 %d 个番号, 共 %d 条种子" %
              (updated, added, new_items_total))
        for st, n in c.execute("select status,count(*) from magnets group by status"):
            print("  %s: %d" % (st, n))
    c.close()


if __name__ == "__main__":
    main()
