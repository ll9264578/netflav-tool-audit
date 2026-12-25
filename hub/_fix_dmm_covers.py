# -*- coding: utf-8 -*-
"""给池子里的横版/无封面番号补 DMM 竖版海报。

背景：jdbstatic 的 260 张是 800x565 横版拼图，fc2 那批多为 600x400 横图，
在 3:4 卡片里无论 cover 还是 contain 都看不清演员。DMM 有对应的竖版海报
（pt.jpg 600x853），按番号能推出 content_id，实测 jdb 命中约 75%。

只改 _full_tmp.json 里 cover 字段，不碰磁力/日期/标题。
用法：
  python _fix_dmm_covers.py --dry     只看能补多少
  python _fix_dmm_covers.py           真写（自动备份）
"""
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
FULL = os.path.join(HERE, "_full_tmp.json")
DRY = "--dry" in sys.argv
OP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def cid_of(code):
    """START669 → 1start00669；纯数字/带前缀的番号推不出来，返回空"""
    m = re.match(r"^([A-Za-z]+)[-_ ]?0*(\d+)$", str(code).strip())
    return ("1" + m.group(1).lower() + m.group(2).zfill(5)) if m else ""


def pt_url(cid):
    return "https://awsimgsrc.dmm.co.jp/pics_dig/digital/video/%s/%spt.jpg?w=600" % (cid, cid)


def ps_url(cid):
    return "https://pics.dmm.co.jp/digital/video/%s/%sps.jpg" % (cid, cid)


def probe(u):
    try:
        req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
        with OP.open(req, timeout=15) as r:
            return len(r.read()) > 3000
    except Exception:
        return False


def need_fix(u):
    """只补 jdb 那种横版拼图。fc2 / cdn.sx 的番号推不出 DMM content_id，
    探测它们只会白等几十分钟；up-timely / dmm 本来就是竖版，别动。"""
    return "jdbstatic" in str(u or "")


def main():
    full = json.load(open(FULL, encoding="utf-8"))
    pool = full.get("pool") or []
    targets = [r for r in pool if need_fix(r[4] if len(r) > 4 else "")]
    print("待补横图/无封面 %d 条" % len(targets))

    from concurrent.futures import ThreadPoolExecutor
    cids = sorted(set(x for x in (cid_of(r[0]) for r in targets) if x))
    print("不同 content_id %d 个，并发探测中…" % len(cids))
    with ThreadPoolExecutor(max_workers=16) as ex:
        results = list(ex.map(probe, [ps_url(c) for c in cids]))
    cache = dict(zip(cids, results))
    tried = len(cids)

    fixed = 0
    for r in targets:
        cid = cid_of(r[0])
        if cid and cache.get(cid) and len(r) > 4:
            r[4] = pt_url(cid)       # 已验证 ps 图存在，直接换 pt 大图
            fixed += 1

    print("可补 %d 条（探测 %d 个不同 content_id）" % (fixed, tried))
    if DRY:
        print("[dry] 没写")
        return 0

    bak = FULL + ".bak.before-dmm-" + time.strftime("%Y%m%d-%H%M")
    with open(bak, "w", encoding="utf-8") as f:
        json.dump(full, f, ensure_ascii=False, separators=(",", ":"))
    with open(FULL, "w", encoding="utf-8") as f:
        json.dump(full, f, ensure_ascii=False, separators=(",", ":"))
    print("已写 %s，备份 %s" % (os.path.basename(FULL), os.path.basename(bak)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
