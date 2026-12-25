#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 magnet.sqlite 里所有 code 统一成 source_hub._sk_query() 的压平键。

背景：前端/爬虫查磁力都用压平键（MIDA867 / FC25011499），
但早期 _merge_fulltorrents.py 写过带横线的原番号（MIDA-867 / FC2-5011499），
导致那批磁力前端查不到、还会被爬虫重复查。本脚本一次性规整：
  - code 已是压平键 → 跳过
  - 压平后库里没有 → 直接改 code
  - 压平后撞到已有记录 → 合并 items（infohash 去重、seeders 排序），删掉旧行

可重复运行（幂等）。用法：python _normalize_keys.py
"""
import os
import re
import sys
import json
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import source_hub as H

DB = os.path.join(HERE, "magnet.sqlite")


def bh(item):
    m = re.search(r"btih:([0-9A-Fa-f]{40,})", str((item or {}).get("magnet") or ""))
    return m.group(1).lower() if m else ""


def main():
    c = sqlite3.connect(DB)
    rows = c.execute("SELECT code, ts, at, n, items, status FROM magnets").fetchall()
    # 现有全部 code 集合（含待改的），避免两条旧行压平后互相撞
    existing = {r[0] for r in rows}
    changed = merged = removed = 0

    for code, ts, at, n, items, status in rows:
        nk = H._sk_query(code)[0]
        if not nk or nk == code:
            continue
        if nk not in existing:
            c.execute("UPDATE magnets SET code=? WHERE code=?", (nk, code))
            existing.discard(code)
            existing.add(nk)
            changed += 1
            continue
        # 撞键：把本行 items 并进目标行
        trow = c.execute(
            "SELECT ts, at, n, items, status FROM magnets WHERE code=?", (nk,)).fetchone()
        bucket = {}
        if trow:
            try:
                for it in json.loads(trow[3] or "[]"):
                    h = bh(it) or json.dumps(it, ensure_ascii=False)
                    bucket.setdefault(h, it)
            except Exception:
                pass
        try:
            for it in json.loads(items or "[]"):
                h = bh(it) or json.dumps(it, ensure_ascii=False)
                bucket.setdefault(h, it)
        except Exception:
            pass
        ordered = sorted(bucket.values(),
                         key=lambda x: -int(x.get("seeders") or 0))
        # 目标行取做种数更高、时间更新的元数据
        new_status = "ok" if ordered else (status if status != "ok" else trow[4] if trow else status)
        new_ts = max(float(ts or 0), float(trow[0] or 0) if trow else 0)
        new_at = at or (trow[1] if trow else "")
        c.execute("UPDATE magnets SET ts=?,at=?,n=?,items=?,status=? WHERE code=?",
                  (new_ts, new_at, len(ordered),
                   json.dumps(ordered, ensure_ascii=False), new_status, nk))
        c.execute("DELETE FROM magnets WHERE code=?", (code,))
        existing.discard(code)
        merged += 1
        removed += 1

    c.commit()
    ok = c.execute("SELECT COUNT(*) FROM magnets WHERE status='ok' AND n>0").fetchone()[0]
    tot = c.execute("SELECT COALESCE(SUM(n),0) FROM magnets WHERE status='ok'").fetchone()[0]
    bad = c.execute("SELECT COUNT(*) FROM magnets WHERE code LIKE '%-%'").fetchone()[0]
    print("规整完成：改键 %d，合并 %d，删旧行 %d" % (changed, merged, removed))
    print("库现状：有磁力 %d 个 / %d 条；仍带横线 %d 个" % (ok, tot, bad))
    c.close()


if __name__ == "__main__":
    main()
