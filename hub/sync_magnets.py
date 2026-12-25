#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""两台电脑磁力库互相同步 —— 借状态墙的收件箱当中转站。

背景：两台电脑各查一半番号（shard A/B），结果各存各的 magnet.sqlite。
手机连的是第一台，所以第二台查到的必须回流到第一台。本脚本做这件事：

  --push  把本机磁力 dump 传到状态墙（文件名带分片标识 + 时间戳）
  --pull  从状态墙收件箱拉所有 magnet_sync_*.json，合并进本机库

合并规则（保守，不丢数据）：
  · 只合入对方 status=ok 且 n>0 的番号
  · 本机已有同番号 → infohash 并集、按 seeders 排序，不覆盖本机已有的好条目
  · 本机 miss/err 但对方 ok → 升级为 ok（对方查到了）
  · 传输文件是紧凑格式 [[hash,title,mb,seeders],...]，由 hash 拼回 magnet 链接

用法：
  python sync_magnets.py --push --shard A
  python sync_magnets.py --pull
  python sync_magnets.py --auto        # push+pull， crawl 结束后调一次
"""
import os
import sys
import re
import json
import time
import argparse

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)

import magnet_store as MS       # noqa: E402

STATEBOARD = "http://127.0.0.1:8901"
INBOX = os.path.join(HERE, "_stateboard_inbox")
SYNC_PREFIX = "magnet_sync_"


def _opener():
    from urllib.request import build_opener, ProxyHandler
    return build_opener(ProxyHandler({}))


def push(shard):
    d = MS.dump_ok()
    raw = json.dumps(d, ensure_ascii=False).encode("utf-8")
    name = "%s%s_%d.json" % (SYNC_PREFIX, shard, int(time.time()))
    url = STATEBOARD + "/upload?name=" + name
    try:
        from urllib.request import Request
        req = Request(url, data=raw,
                      headers={"Content-Type": "application/octet-stream"})
        _opener().open(req, timeout=30).close()
        print("[推送] 分片 %s：%d 番号 / %d 条 / %.1f MB → %s"
              % (shard, d["codes"], d["n"], len(raw) / 1048576, name), flush=True)
        return True
    except Exception as e:
        print("[推送失败] %s" % str(e)[:80], flush=True)
        return False


def magnet_of(h):
    return "magnet:?xt=urn:btih:" + h


def pull():
    if not os.path.isdir(INBOX):
        print("[拉取] 没有收件箱，跳过")
        return 0
    # 倒序处理：文件名带时间戳前缀，最新那包（对方自称"终极版"）先入库，
    # 旧包再补它没覆盖到的 hash。并集结果一样，但能第一时间吃到最新数据。
    files = sorted((f for f in os.listdir(INBOX)
                    if SYNC_PREFIX in f and f.endswith(".json")), reverse=True)
    if not files:
        print("[拉取] 没有同步文件，跳过")
        return 0

    conn = MS.conn()
    total_added = total_codes = 0
    for fn in files:
        try:
            d = json.load(open(os.path.join(INBOX, fn), encoding="utf-8"))
        except Exception as e:
            print("[跳过坏文件] %s: %s" % (fn, str(e)[:40]))
            continue
        for code, rows in (d.get("d") or {}).items():
            if not rows:
                continue
            items = []
            for r in rows:
                try:
                    h = str(r[0]).lower()
                    if not re.match(r"^[a-f0-9]{32,40}$", h):
                        continue
                    items.append({"magnet": magnet_of(h), "title": str(r[1])[:110],
                                  "mb": int(r[2] or 0), "seeders": int(r[3] or 0),
                                  "date": ""})
                except Exception:
                    continue
            if not items:
                continue
            key = MS_key(code)
            row = conn.execute("SELECT items,status,n FROM magnets WHERE code=?",
                               (key,)).fetchone()
            bucket = {}
            if row and row[0]:
                try:
                    for it in json.loads(row[0]):
                        m = re.search(r"btih:([0-9a-f]+)", str(it.get("magnet") or ""), re.I)
                        h = m.group(1).lower() if m else json.dumps(it, ensure_ascii=False)
                        bucket.setdefault(h, it)
                except Exception:
                    pass
            for it in items:
                m = re.search(r"btih:([0-9a-f]+)", it["magnet"], re.I)
                h = m.group(1).lower() if m else json.dumps(it, ensure_ascii=False)
                bucket.setdefault(h, it)
            ordered = sorted(bucket.values(), key=lambda x: -int(x.get("seeders") or 0))[:300]
            # 两点改动（2026-12-13 合并第二台 21 万条时踩到）：
            # ① 不再截断到 60 条 —— 对方全量平均 6.9 条/番号，但热门片动辄上百，
            #    截断等于把「明明有 150 条只给 60 条」的闷亏固化下来；上限只防脏数据。
            # ② 写入必须带 src：INSERT OR REPLACE 不带 src 会把 ltx 那批去码版的
            #    标记冲成空，前端就分不出原盘和 AI 去码版了。
            n_ltx = sum(1 for x in ordered if (x or {}).get("src") == "ltx")
            tag = "ltx" if n_ltx == len(ordered) else ("mixed" if n_ltx else "")
            conn.execute("INSERT OR REPLACE INTO magnets(code,ts,at,n,items,status,src) "
                         "VALUES(?,?,?,?,?,'ok',?)",
                         (key, time.time(), time.strftime("%Y-%m-%d"), len(ordered),
                          json.dumps(ordered, ensure_ascii=False), tag))
            total_codes += 1
            total_added += len(ordered)
    conn.commit()
    print("[拉取完成] %d 个文件，更新 %d 个番号 / %d 条" %
          (len(files), total_codes, total_added), flush=True)
    s = MS.stats()
    print("[库] 累计 %d 番号 / %d 条磁力" % (s["hit"], s["magnets"]), flush=True)
    return total_codes


def MS_key(code):
    import source_hub as H
    return H._sk_query(code)[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true", help="把本机磁力推到状态墙")
    ap.add_argument("--pull", action="store_true", help="从状态墙拉取并合并")
    ap.add_argument("--auto", action="store_true", help="先 push 再 pull")
    ap.add_argument("--shard", default="A", help="本机分片标识，用于文件名")
    args = ap.parse_args()

    if args.push or args.auto:
        push(args.shard)
    if args.pull or args.auto:
        pull()
    if not (args.push or args.pull or args.auto):
        ap.error("要指定 --push / --pull / --auto")


if __name__ == "__main__":
    main()
