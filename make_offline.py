# -*- coding: utf-8 -*-
"""把抓好的榜单数据压成 APK 内置的离线番号库 (assets/offline.js)

体积优先：pool 用数组而不是对象，分类只存下标掩码。
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "out_rank", "rank_data.json")
DST = os.path.join(HERE, "app-android", "assets", "offline.js")

CAT_BIT = {"trending": 1, "censored": 2, "uncensored": 4, "chinese": 8}
CAT_ORDER = [("all", "全部"), ("trending", "热门"), ("censored", "有码"),
             ("uncensored", "无码"), ("chinese", "中文字幕")]


def fix_cover(u):
    u = str(u or "").strip()
    if not u:
        return ""
    u = u.replace("awsimgsrc.dmm.co.jp/pics_dig/", "pics.dmm.co.jp/")
    if not re.search(r"\.(?:jpe?g|png|webp)$", u, re.I):
        u += ".jpg"
    return u


def main():
    d = json.load(open(SRC, encoding="utf-8"))
    items = d["items"]
    st = d.get("stats") or {}
    gen_at = str(d.get("generatedAt") or "")

    pool, idx_of = [], {}
    for it in items:
        code = str(it.get("code") or "").upper().strip()
        if not code:
            continue
        # mask=0 的是抓题材时带回来、但没进四大分类的条目，只在「全部」里露面
        mask = 0
        for k in (it.get("catKeys") or []):
            mask |= CAT_BIT.get(k, 0)
        title = str(it.get("short") or it.get("title") or "")
        title = re.sub(r"\s+", " ", title).strip()[:60]
        try:
            views = int(it.get("views") or 0)
        except Exception:
            views = 0
        actors = [str(a) for a in (it.get("actors") or [])[:2] if a]
        pool.append([code, title, views, str(it.get("date") or "")[:10],
                     fix_cover(it.get("cover")), actors, str(it.get("brand") or ""), mask])
        idx_of[code.replace("-", "")] = len(pool) - 1

    cats = []
    for key, name in CAT_ORDER:
        if key == "all":
            idx = list(range(len(pool)))
        else:
            bit = CAT_BIT[key]
            idx = [i for i, r in enumerate(pool) if r[7] & bit]
        # 按热度降序，热度相同看日期
        idx.sort(key=lambda i: (-pool[i][2], pool[i][3]), reverse=False)
        cats.append({"k": key, "n": name, "idx": idx})

    payload = {
        "at": gen_at,
        "site": str(d.get("site") or ""),
        "n": len(pool),
        "cats": cats,
        "pool": pool,
    }
    js = ("/* 内置离线番号库 · 生成于 %s · %d 条 · 由 rank_data.json 压缩而来 */\n"
          "window.__OFFLINE=" % (gen_at, len(pool)))
    js += json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";\n"

    os.makedirs(os.path.dirname(DST), exist_ok=True)
    with open(DST, "w", encoding="utf-8") as f:
        f.write(js)

    print("写入 %s" % DST)
    print("  条目 %d · 分类 %s · 大小 %.1f KB" %
          (len(pool), " ".join("%s=%d" % (c["n"], len(c["idx"])) for c in cats),
           len(js.encode("utf-8")) / 1024.0))
    print("  原 stats: %s" % json.dumps(st, ensure_ascii=False)[:160])


if __name__ == "__main__":
    main()
