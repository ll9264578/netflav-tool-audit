# -*- coding: utf-8 -*-
"""FC2 番号双写法合并：裸数字 3917388 ↔ FC2-3917388。

怎么发现的（2026-12-13 合并第二台 21 万条之后）：
  数据体检报「24,448 个种子挂在 2 个番号下」，抽样一看根本不是合集，
  全是 ['3917388', 'FC23917388'] 这种一对 —— 早期爬虫按 200GANA 的习惯
  存裸号，后来 FC2 官网扩库改存 FC2 前缀，同一部片于是两份记录：
    · pool 里两张卡（一张有标题封面、一张空壳）
    · 磁力库里两份种子（24,444 条纯重复，占全部条目的 11.6%）

合并方向：统一到 FC2 前缀写法。因为 codes 表 / 补录 / 前端显示都用这个，
裸号那份只是历史遗留，且它在 pool 里常常是唯一带元数据的 —— 所以是
「搬元数据过来 + 删裸号」，不是「留裸号」。

用法：
  python _normalize_fc2.py --dry
  python _normalize_fc2.py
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
BARE = re.compile(r"^\d{6,9}$")


def btih(it):
    m = str((it or {}).get("magnet") or "")
    if "btih:" not in m:
        return ""
    h = m.split("btih:")[-1].split("&")[0].strip().lower()
    return h if re.fullmatch(r"[0-9a-f]{32,40}", h) else ""


def info_score(it):
    """条目信息量：有体积/做种/标题各算一分，用来决定同名去重留谁"""
    s = 0
    if (it or {}).get("title"):
        s += 2
    if (it or {}).get("mb"):
        s += 1
    if (it or {}).get("seeders"):
        s += 1
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    c = sqlite3.connect(DB, timeout=40)
    c.execute("PRAGMA journal_mode=WAL")
    cols = [r[1] for r in c.execute("PRAGMA table_info(magnets)")]
    has_src = "src" in cols
    sel = "code,items,status,src" if has_src else "code,items,status,''"

    rows = {r[0]: r for r in c.execute("SELECT %s FROM magnets" % sel)}
    bare = [k for k in rows if BARE.match(k)]
    print("磁力库 %d 条记录，其中裸数字 key %d 个" % (len(rows), len(bare)))

    plan = []          # (bare, twin) —— 只合并「已有 FC2 对应记录」的
    for k in bare:
        twin = "FC2" + k
        if twin in rows:
            plan.append((k, twin))
    # 没有 FC2 对应记录的一律不动。教训：`081326001` / `102026001` 这种 9 位数
    # 是素人编号（MMDDYY_NNN），不是 FC2，硬改成 FC2 前缀会造出一批假番号。
    print("   可合并 %d 个；其余 %d 个保持原样（多是素人编号）"
          % (len(plan), len(bare) - len(plan)))
    if args.dry:
        for k, t in plan[:5]:
            print("   %-10s → %-12s" % (k, t))
        return 0

    touched = dropped = 0
    with c:
        for k, twin in plan:
            items_a = json.loads(rows[k][1] or "[]")
            items_b = json.loads(rows[twin][1] or "[]")
            bucket = {}
            for it in items_b + items_a:
                h = btih(it) or json.dumps(it, ensure_ascii=False)
                old = bucket.get(h)
                if old is None or info_score(it) > info_score(old):
                    bucket[h] = it
            items = sorted(bucket.values(),
                           key=lambda x: -int((x or {}).get("seeders") or 0))[:300]
            n_ltx = sum(1 for x in items if (x or {}).get("src") == "ltx")
            tag = "ltx" if n_ltx == len(items) else ("mixed" if n_ltx else "")
            c.execute("INSERT OR REPLACE INTO magnets(code,ts,at,n,items,status,src) "
                      "VALUES(?,?,?,?,?,'ok',?)",
                      (twin, time.time(), time.strftime("%Y-%m-%d"), len(items),
                       json.dumps(items, ensure_ascii=False), tag))
            c.execute("DELETE FROM magnets WHERE code=?", (k,))
            dropped += 1
            touched += 1

        # codes 表里如果也有裸号，一起并过去（幂等：重复就忽略）
        bare_codes = [r[0] for r in c.execute("SELECT code FROM codes")
                      if BARE.match(r[0])]
        for k in bare_codes:
            c.execute("INSERT OR IGNORE INTO codes(code,site,date,src) "
                      "VALUES(?,?,?,?)", ("FC2" + k, "", "", "fc2"))
            c.execute("DELETE FROM codes WHERE code=?", (k,))

    tot = c.execute("SELECT COUNT(*) FROM magnets").fetchone()[0]
    okn = c.execute("SELECT COUNT(*) FROM magnets WHERE status='ok' AND n>0").fetchone()[0]
    mn = c.execute("SELECT COALESCE(SUM(n),0) FROM magnets").fetchone()[0]
    q = c.execute("SELECT COUNT(*) FROM codes").fetchone()[0]
    print("合并/改名 %d 个裸号，删除冗余记录 %d" % (touched, dropped))
    print("库现状：记录 %d | 有磁力番号 %d | 磁力 %d 条 | 队列 %d" % (tot, okn, mn, q))
    return 0


if __name__ == "__main__":
    sys.exit(main())
