# -*- coding: utf-8 -*-
"""数据体检 —— 把所有源汇进来的库，按「规模 / 质量 / 一致性」三项量一遍。

为什么要有它：这台库现在拼了 6 个来源（netflav 榜、官网档、FC2 官网、
sukebei 按番号搜、ltx 去码版、手机补的 gap），任何一路的脏数据都会混进
手机端。数据规整不能靠"感觉没问题"，得每次合并后跑一遍，把异常量出来。

输出：终端可读 + _audit.json（给前端/展示用）

用法：
  python _audit_data.py
  python _audit_data.py --json-only
"""
import argparse
import json
import os
import re
import sqlite3
import statistics
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "magnet.sqlite")
OUT = os.path.join(HERE, "_audit.json")

CODE_OK = re.compile(r"^[A-Z0-9]{4,24}$")
HEX_OK = re.compile(r"^[0-9a-f]{32,40}$")


def btih(item):
    m = str((item or {}).get("magnet") or "")
    if "btih:" not in m:
        return ""
    h = m.split("btih:")[-1].split("&")[0].strip().lower()
    return h if HEX_OK.match(h) else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-only", action="store_true")
    args = ap.parse_args()

    c = sqlite3.connect(DB)
    rep = {}

    # ---------- 规模 ----------
    queue = c.execute("SELECT COUNT(*) FROM codes").fetchone()[0]
    rows = c.execute("SELECT COUNT(*) FROM magnets").fetchone()[0]
    st = dict(c.execute("SELECT status, COUNT(*) FROM magnets GROUP BY status").fetchall())
    by_src = dict(c.execute("SELECT COALESCE(src,''), COUNT(*) FROM codes GROUP BY src").fetchall())
    ok_codes = c.execute("SELECT COUNT(*) FROM magnets WHERE status='ok' AND n>0").fetchone()[0]
    rep["规模"] = {
        "队列番号": queue, "磁力记录": rows, "有磁力番号": ok_codes,
        "确认无种": st.get("miss", 0), "失败": st.get("err", 0),
        "队列来源": by_src,
    }

    # ---------- 质量 ----------
    ns, total = [], 0
    empty_title = long_title = no_mb = no_seed = dup_in_code = 0
    bad_code = []
    hexes = Counter()
    zero_seed_item = 0
    for code, items in c.execute("SELECT code, items FROM magnets WHERE status='ok' AND n>0"):
        if not CODE_OK.match(code or ""):
            bad_code.append(code)
        try:
            arr = json.loads(items or "[]")
        except Exception:                                    # noqa: BLE001
            continue
        ns.append(len(arr))
        seen = set()
        for x in arr:
            total += 1
            t = str((x or {}).get("title") or "")
            if not t.strip():
                empty_title += 1
            if len(t) > 110:
                long_title += 1
            if not (x or {}).get("mb"):
                no_mb += 1
            if not (x or {}).get("seeders"):
                no_seed += 1
                zero_seed_item += 1
            h = btih(x)
            if h:
                hexes[h] += 1
                if h in seen:
                    dup_in_code += 1
                seen.add(h)
    ns.sort()
    rep["质量"] = {
        "条目总数": total,
        "唯一种子": len(hexes),
        "番号数": len(ns),
        "每番号中位条数": statistics.median(ns) if ns else 0,
        "每番号均值条数": round(sum(ns) / len(ns), 1) if ns else 0,
        "每番号P90条数": ns[int(len(ns) * .9)] if ns else 0,
        "每番号最多条数": ns[-1] if ns else 0,
        "空标题": empty_title,
        "超长标题": long_title,
        "无体积数": no_mb,
        "无做种数": no_seed,
        "同番号内重复种子": dup_in_code,
        "番号格式异常": len(bad_code),
        "异常番号样例": bad_code[:8],
        "一个种子挂多番号": sum(1 for n in hexes.values() if n > 1),
    }
    # 体积/做种缺失率（这是"能不能判断资源好坏"的前提）
    rep["质量"]["无体积率"] = round(no_mb * 100.0 / total, 1) if total else 0
    rep["质量"]["无做种率"] = round(no_seed * 100.0 / total, 1) if total else 0

    # ---------- 覆盖：队列里还没磁力的 ----------
    miss_codes = c.execute(
        "SELECT COUNT(*) FROM codes WHERE code NOT IN "
        "(SELECT code FROM magnets WHERE status='ok' AND n>0)").fetchone()[0]
    rep["缺口"] = {"队列无磁力": miss_codes}
    rep["缺口"]["按来源"] = dict(c.execute(
        "SELECT COALESCE(k.src,''), COUNT(*) FROM codes k WHERE k.code NOT IN "
        "(SELECT code FROM magnets WHERE status='ok' AND n>0) GROUP BY k.src").fetchall())

    # ---------- 条数分布桶 ----------
    buckets = Counter()
    for x in ns:
        if x == 1:
            buckets["1"] += 1
        elif x <= 3:
            buckets["2-3"] += 1
        elif x <= 10:
            buckets["4-10"] += 1
        elif x <= 50:
            buckets["11-50"] += 1
        else:
            buckets["50+"] += 1
    rep["分布"] = buckets

    if not args.json_only:
        s = rep["规模"]
        print("== 规模 ==")
        print("  队列番号 %d | 磁力记录 %d | 有磁力番号 %d | 无种 %d | 失败 %d"
              % (s["队列番号"], s["磁力记录"], s["有磁力番号"], s["确认无种"], s["失败"]))
        print("  队列来源：%s" % " / ".join("%s %d" % (k or "(空)", v)
                                          for k, v in sorted(by_src.items(), key=lambda x: -x[1])))
        q = rep["质量"]
        print("\n== 质量 ==")
        print("  条目 %d | 唯一种子 %d | 中位 %.0f 条/番号 | 最多 %d"
              % (q["条目总数"], q["唯一种子"], q["每番号中位条数"], q["每番号最多条数"]))
        print("  空标题 %d | 超长 %d | 无体积 %d(%.1f%%) | 无做种 %d(%.1f%%)"
              % (q["空标题"], q["超长标题"], q["无体积数"], q["无体积率"], q["无做种数"], q["无做种率"]))
        print("  同番号内重复 %d | 番号格式异常 %d | 一个种子挂多番号 %d"
              % (q["同番号内重复种子"], q["番号格式异常"], q["一个种子挂多番号"]))
        if bad_code:
            print("  异常样例：%s" % bad_code[:6])
        print("\n== 缺口 ==")
        print("  队列里仍无磁力 %d" % miss_codes)
        print("  按来源：%s" % " / ".join("%s %d" % (k or "(空)", v)
                                       for k, v in sorted(rep["缺口"]["按来源"].items(),
                                                          key=lambda x: -x[1])))
        print("\n== 每番号条数分布 ==")
        for k in ("1", "2-3", "4-10", "11-50", "50+"):
            print("  %-6s %d" % (k, buckets.get(k, 0)))

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    if not args.json_only:
        print("\n已写 %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
