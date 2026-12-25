# -*- coding: utf-8 -*-
"""把协作账本（BT4G 这一轮）里新增的磁力并进 magnet.sqlite。

只做「补」不做「改」：
  · 库里已经有的 hash 一律不动（那边有真标题/真大小，别拿裸 hash 覆盖掉）
  · 新番号连 codes 表都没有的，一并补一行，否则 App 的池子里根本没这个番号
  · 标题退化用番号本身（RSS 当时只留了 hash，标题没记），magnet 的 dn 也写番号
用法：
  python _merge_bt4g.py --dry                    从状态墙账本看账
  python _merge_bt4g.py                          从状态墙账本真写
  python _merge_bt4g.py --file=结果.jsonl --dry  从回传文件看账（wls 手动回传）
  python _merge_bt4g.py --file=结果.jsonl        从回传文件真写
"""
import json
import sys
import time
import urllib.request

import magnet_store as ms

DRY = "--dry" in sys.argv
SRC = ""
for _a in sys.argv[1:]:
    if _a.startswith("--file="):
        SRC = _a.split("=", 1)[1]
BOARD = "http://127.0.0.1:8901"
_OP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def h_of(m):
    m = str(m or "")
    i = m.lower().find("btih:")
    return m[i + 5:i + 45].lower() if i >= 0 else ""


def main():
    want = {}
    if SRC:
        # wls 手动回传的 jsonl：每行 {ok,code,hs,n}，ok=false 是没查到，不入库
        with open(SRC, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if not r.get("ok") or not r.get("hs"):
                    continue
                s = want.setdefault(str(r["code"]).strip().upper(), set())
                s.update(x.lower() for x in r["hs"] if len(x) == 40)
        print("来源文件:", SRC)
    else:
        led = json.load(_OP.open(BOARD + "/work/ledger", timeout=30))["lines"]
        # 只认磁力任务的账本行。番号采集(code-harvest)等任务的 hs 不是磁力 hash，
        # 混进来会把番号名当 hash 塞进库。MAG_TASKS 为空 = 兼容旧版全部读。
        MAG_TASKS = {"bt4g-magnet", "magnet-harvest"}
        for r in led:
            if r.get("t") and r["t"] not in MAG_TASKS:
                continue
            s = want.setdefault(r["c"], set())
            s.update(x.lower() for x in (r.get("hs") or [])
                     if len(x) == 40)

    c = ms.conn()
    have = set()
    for code, items in c.execute("SELECT code,items FROM magnets"):
        try:
            for it in json.loads(items or "[]"):
                h = h_of(it.get("magnet", ""))
                if h:
                    have.add(h)
        except Exception:
            pass
    libn = {r[0] for r in c.execute("SELECT code FROM magnets WHERE n>0")}
    known_codes = {r[0] for r in c.execute("SELECT code FROM codes")}

    add_codes, add_hashes = [], 0
    for code, hs in want.items():
        fresh = [h for h in hs if h not in have]
        if fresh:
            add_codes.append((code, fresh))
            add_hashes += len(fresh)
    new_code_rows = [code for code, _ in add_codes if code not in known_codes]

    print("账本番号 %d / hash %d" % (len(want), sum(len(v) for v in want.values())))
    print("库里已有 hash %d" % len(have))
    print("要补的番号 %d / hash %d" % (len(add_codes), add_hashes))
    print("其中一条磁力都没有的番号 %d" % len([c0 for c0, _ in add_codes if c0 not in libn]))
    print("要顺手补进 codes 表的新番号 %d" % len(new_code_rows))
    if DRY:
        print("\n[dry] 没写库")
        for code, hs in add_codes[:5]:
            print("  %-14s +%d" % (code, len(hs)))
        return 0

    if new_code_rows:
        ms.put_codes([(cd, "bt4g", time.strftime("%Y-%m-%d"), "bt4g") for cd in new_code_rows])

    done = 0
    for code, fresh in add_codes:
        cur = ms.get(code)
        items = (cur or {}).get("items") or []
        seen = {h_of(it.get("magnet", "")) for it in items}
        for h in fresh:
            if h in seen:
                continue
            items.append({"title": code, "size": "", "mb": 0, "date": "",
                          "seeders": 0,
                          "magnet": "magnet:?xt=urn:btih:%s&dn=%s" % (h.upper(), code)})
        ms.put(code, items,
               at=time.strftime("%Y-%m-%d") if SRC else "2026-12-14",
               status="ok")
        done += 1
    print("\n写入 %d 个番号" % done)
    s = ms.stats()
    print("库现状:", s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
