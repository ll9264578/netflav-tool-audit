# -*- coding: utf-8 -*-
"""从 magnet.sqlite 重导 App 内置资产的数据源。

做两件事：
  hub/_mags_tmp.json  全量磁力（格式和 /mags.json 一致，键归一成 normCode）
  hub/_full_tmp.json  番号池：原池子 + codes 表里池子还没有的番号（补最小字段）

为什么要重导：make_builtin.py 优先读这两个本地文件，而它们是 12-13 13:32 的，
今天 BT4G 补进来的 1.4 万条磁力根本没在里面。
"""
import json
import os
import re
import sqlite3
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "magnet.sqlite")
MAGS = os.path.join(HERE, "_mags_tmp.json")
FULL = os.path.join(HERE, "_full_tmp.json")
# 收录日期：番号 → 磁力最后一次入库日。首页「最新」按它排，发售日留给详情页。
FRESH = os.path.join(HERE, "_fresh_tmp.json")


def norm_code(x):
    s = str(x or "").strip().upper()
    s = re.sub(r"[\s_\-]", "", s)
    if re.match(r"^\d{6,8}$", s):
        return "FC2" + s
    m = re.match(r"^(.*?[A-Z])(0*)(\d+)$", s)
    if m:
        return m.group(1) + str(int(m.group(3)))
    return s


def h_of(m):
    m = str(m or "")
    i = m.lower().find("btih:")
    return m[i + 5:i + 45].lower() if i >= 0 else ""


def main():
    c = sqlite3.connect(DB)
    d = {}
    dup = 0
    t0 = time.time()
    for code, items in c.execute("SELECT code,items FROM magnets WHERE n>0"):
        try:
            rows = json.loads(items or "[]")
        except Exception:
            continue
        nk = norm_code(code) or code
        out = []
        seen = set()
        for it in rows:
            h = h_of(it.get("magnet", ""))
            if not h or h in seen:
                continue
            seen.add(h)
            out.append([h, str(it.get("title") or ""), int(it.get("mb") or 0),
                        int(it.get("seeders") or 0)])
        if not out:
            continue
        if nk in d:
            dup += 1
            old = {r[0] for r in d[nk]}
            for r in out:
                if r[0] not in old:
                    d[nk].append(r)
        else:
            d[nk] = out
    payload = {"at": time.strftime("%Y-%m-%d %H:%M"), "codes": len(d),
               "n": sum(len(v) for v in d.values()), "d": d}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with open(MAGS, "w", encoding="utf-8") as f:
        f.write(raw)
    print("_mags_tmp.json  %d 番号 / %d 条 / %.1f MB  (合并重键 %d 组, %.1fs)"
          % (len(d), payload["n"], len(raw) / 1048576, dup, time.time() - t0))

    # ---- 番号池：补 codes 表里有、池子里没有的 ----
    full = json.load(open(FULL, encoding="utf-8")) if os.path.isfile(FULL) else {"pool": []}
    pool = full.get("pool") or []
    have = {norm_code(r[0]) for r in pool if r}
    add = 0
    for code, site, date, src in c.execute("SELECT code,site,date,src FROM codes"):
        nk = norm_code(code)
        if not nk or nk in have:
            continue
        have.add(nk)
        pool.append([code, code, 0, date or "", "", [], site or "bt4g", 0])
        add += 1
    full["pool"] = pool
    full["count"] = len(pool)
    full["at"] = time.strftime("%Y-%m-%d %H:%M")
    with open(FULL, "w", encoding="utf-8") as f:
        json.dump(full, f, ensure_ascii=False, separators=(",", ":"))
    print("_full_tmp.json  池子 %d 条（新增 %d）" % (len(pool), add))

    # ---- 收录日期：首页/榜单的「最新」按它排，不再拿发售日冒充收录日 ----
    # 发售日（pool[3]）是站点给的真发售日，详情页要显示它；但「最近收录」
    # 说的是本机什么时候抓到磁力，两者差几个月很正常。以前首页直接按发售日
    # 倒序，新爬的番号发售日可能是半年前的，永远沉底 —— 用户看不到任何变化。
    fresh = {}
    for code, at in c.execute("SELECT code, at FROM magnets WHERE n>0"):
        if not at:
            continue
        d = str(at)[:10]
        if len(d) != 10:
            continue
        nk = norm_code(code) or code
        if nk not in fresh or d > fresh[nk]:
            fresh[nk] = d
    with open(FRESH, "w", encoding="utf-8") as f:
        json.dump(fresh, f, ensure_ascii=False, separators=(",", ":"))
    print("_fresh_tmp.json 收录日期 %d 条" % len(fresh))


if __name__ == "__main__":
    main()
