# -*- coding: utf-8 -*-
"""把 ltxlib 的 magnet 链接并进磁力库（第一档）。

为什么单独一个脚本：ltxlib 是「AI 去码（LTX restored）资源索引」，它的磁力
和主库来自完全不同的生态（别人重新打包发布，不是原盘）。合并时必须：
  · 同 btih 去重 —— 不然同一个种子在列表里出现两遍；
  · 已有记录只追加不覆盖 —— 主库那些带做种数的条目是爬虫辛苦搜来的，
    被一条「做种未知」的 ltx 项整行顶掉就亏了；
  · 每条打 src='ltx' —— 前端/导出要能分辨这是去码版，绝不能和原盘混卖。

数据源：hub/_tmp/ltx_items.jsonl（由 _ltx_harvest.py 产出，断点续抓）。

用法：
  python _ltx_import_mags.py            # 真写库
  python _ltx_import_mags.py --dry      # 只算不动
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "magnet.sqlite")
SRC = os.path.join(HERE, "_tmp", "ltx_items.jsonl")


def norm(x):
    return re.sub(r"[\s\-_]", "", str(x or "").upper())


def btih(link):
    m = re.search(r"btih:([0-9a-zA-Z]{32,40})", str(link or ""), re.I)
    if not m:
        return ""
    h = m.group(1).lower()
    if len(h) == 32:                       # base32 → 交给前端也能认，但库里统一存原样
        return h
    return h if re.fullmatch(r"[0-9a-f]{40}", h) else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--src", default=SRC)
    args = ap.parse_args()

    if not os.path.exists(args.src):
        print("找不到 %s" % args.src)
        return 1

    rows = []
    for line in open(args.src, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        it = json.loads(line)
        if it.get("linkType") != "magnet":
            continue
        h = btih(it.get("link"))
        if not h:
            continue
        code = norm(it.get("code"))
        if not code:
            continue
        rows.append((code, h, it))
    print("ltx magnet：%d 条 / %d 个番号" % (len(rows), len({r[0] for r in rows})))

    c = sqlite3.connect(DB, timeout=40)
    c.execute("PRAGMA journal_mode=WAL")
    cols = [r[1] for r in c.execute("PRAGMA table_info(magnets)")]
    if "src" not in cols and not args.dry:
        c.execute("ALTER TABLE magnets ADD COLUMN src TEXT DEFAULT ''")
        c.commit()
        print("已给 magnets 加 src 列")

    added_item = skip_dup = new_code = merged_code = 0
    touched = set()
    with c:
        for code, h, it in rows:
            row = c.execute("SELECT items FROM magnets WHERE code=?", (code,)).fetchone()
            if row:
                try:
                    items = json.loads(row[0] or "[]")
                except Exception:                        # noqa: BLE001
                    items = []
                merged_code += 1
            else:
                items = []
                new_code += 1
            have = set()
            for x in items:
                m = str((x or {}).get("magnet") or "")
                hh = m.split("btih:")[-1].split("&")[0].lower() if "btih:" in m else ""
                if hh:
                    have.add(hh)
            if h in have:
                skip_dup += 1
                continue
            title = re.sub(r"\s+", " ", str(it.get("title") or "")).strip()[:110]
            size = str(it.get("size") or "").strip()
            items.append({
                "title": title,
                "size": size,
                "mb": 0,                                  # ltx 不给体积，猜不得
                "date": str(it.get("date") or "")[:10],
                "seeders": 0,                             # 未知，别伪造
                "magnet": str(it.get("link") or ""),
                "src": "ltx",
            })
            added_item += 1
            touched.add(code)
            if not args.dry:
                # 行级 src 只是给人看的粗标签：全行都是 ltx 才标 ltx，
                # 混着原盘条目就标 mixed —— 否则一条合并会把整行几百条原盘磁力
                # 都算成去码版，统计就假了。条目级真值看 items[].src。
                n_ltx = sum(1 for x in items if (x or {}).get("src") == "ltx")
                tag = "ltx" if n_ltx == len(items) else ("mixed" if n_ltx else "")
                c.execute(
                    "INSERT OR REPLACE INTO magnets(code,ts,at,n,items,status,src) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (code, time.time(), time.strftime("%Y-%m-%d %H:%M:%S"),
                     len(items), json.dumps(items, ensure_ascii=False), "ok", tag))

        # 这批番号顺手进队列：ltx 已经给了结果，爬虫会因为 status=ok 自动跳过，
        # 但队列口径（codes）要完整，否则「有磁力 ⟹ 在队列」这条会露个洞。
        if not args.dry:
            for code in sorted(touched):
                c.execute("INSERT OR IGNORE INTO codes(code,site,date,src) "
                          "VALUES(?,?,?,?)", (code, "", "", "ltx"))

    print("新增条目 %d | 重复跳过 %d | 触及番号 %d（新建 %d / 合并 %d）"
          % (added_item, skip_dup, len(touched), new_code, merged_code))
    if args.dry:
        print("（dry-run，未写库）")
        return 0
    tot = c.execute("SELECT COUNT(*) FROM magnets").fetchone()[0]
    okn = c.execute("SELECT COUNT(*) FROM magnets WHERE status='ok' AND n>0").fetchone()[0]
    mn = c.execute("SELECT COALESCE(SUM(n),0) FROM magnets").fetchone()[0]
    q = c.execute("SELECT COUNT(*) FROM codes").fetchone()[0]
    ltx = c.execute("SELECT COALESCE(SUM(n),0) FROM magnets WHERE src='ltx'").fetchone()[0]
    print("库现状：记录 %d | 有磁力番号 %d | 磁力 %d 条 | 队列 %d | 其中 ltx 条目 %d"
          % (tot, okn, mn, q, ltx))
    return 0


if __name__ == "__main__":
    sys.exit(main())
