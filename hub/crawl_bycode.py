#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""按番号清单逐个精确搜 sukebei 磁力 —— 双机分片全量版。

和旧的 _crawl_magnet.py 区别：
  · 旧脚本按"缺记录/过期"补，查过一次就不再碰，没法全量重扫
  · 本脚本遍历 codes 表全部番号，支持 --shard A/B 分片，两台电脑各查一半
  · 结果直接由 source_hub.magnet_search() 落进 magnet.sqlite（压平键，前端能查）

设计（都是踩过的坑）：
  · 分片靠 code 哈希取模，两台永不重复；单台跑也能用（--shard A --shards 1）
  · 断点续爬：每个番号查完立刻落盘，进度写 _bycode_progress_<shard>.json
  · --redo 可强制重查（默认跳过 status=ok 且 n>0 的，不浪费配额）
  · 7897 代理不通自动直连；连续失败自动冷却，不把整批记成 err
  · 每 100 个推一次状态墙（走本机 8901，不经代理）

用法：
  python crawl_bycode.py --shard A --shards 2           # 第一台：偶数片
  python crawl_bycode.py --shard B --shards 2           # 第二台：奇数片
  python crawl_bycode.py --shard A --shards 2 --limit 20  # 先试 20 个
  python crawl_bycode.py --stats                        # 只看进度
"""
import os
import sys
import re
import json
import time
import random
import argparse
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)

import magnet_store as MS       # noqa: E402
import source_hub as H          # noqa: E402

STATEBOARD = "http://127.0.0.1:8901"
SHARDS = {"A": 0, "B": 1, "C": 2, "D": 3}
COOL_DOWN = 180                  # 连续失败 6 次冷却秒数


def shard_of(code, shards):
    """番号 → 分片编号。用 crc32 稳定哈希，换机器/重跑结果一致。"""
    return zlib.crc32(code.encode("utf-8")) % shards


def push(note, pct=None):
    try:
        from urllib.request import Request, build_opener, ProxyHandler
        payload = {"task": "磁力按番号搜索", "note": note}
        if pct is not None:
            payload["pct"] = pct
        req = Request(STATEBOARD + "/push",
                      data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json; charset=utf-8"})
        build_opener(ProxyHandler({})).open(req, timeout=3).close()
    except Exception:
        pass  # 推送失败不影响抓取


def wait_proxy(minutes=5):
    import socket
    end = time.time() + minutes * 60
    while time.time() < end:
        try:
            s = socket.create_connection(("127.0.0.1", 7897), timeout=1.5)
            s.close()
            return True
        except OSError:
            time.sleep(5)
    print("[等代理] %d 分钟没等到 7897，继续直连试跑" % minutes)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", default="A", help="分片标识 A/B/C/D")
    ap.add_argument("--shards", type=int, default=2, help="总分片数")
    ap.add_argument("--limit", type=int, default=0, help="本次最多查多少个，0=不限")
    ap.add_argument("--redo", action="store_true", help="强制重查（默认跳过已成功有磁力的）")
    ap.add_argument("--no-wait", action="store_true", help="不等代理直接开跑")
    ap.add_argument("--sleep", type=float, default=0.4, help="每个番号之间的间隔秒")
    ap.add_argument("--stats", action="store_true", help="只看进度不抓")
    args = ap.parse_args()

    if args.shard not in SHARDS:
        ap.error("--shard 只能是 A/B/C/D")
    shard_id = SHARDS[args.shard]

    # 任务清单：codes 表全量
    conn = MS.conn()
    all_codes = [r[0] for r in conn.execute("SELECT code FROM codes")]
    mine = [c for c in all_codes if shard_of(c, args.shards) == shard_id]
    mine.sort()

    prog_file = os.path.join(HERE, "_bycode_progress_%s.json" % args.shard)
    done = set()
    if os.path.exists(prog_file):
        try:
            done = set(json.load(open(prog_file, encoding="utf-8")).get("done", []))
        except Exception:
            pass

    st = MS.stats()
    print("[库] 清单 %d | 本片 %d | 已查过 %d（有磁力 %d）| 磁力 %d 条"
          % (st["codes"], len(mine), st["queried"], st["hit"], st["magnets"]), flush=True)
    if args.stats:
        print("[进度] 本片已记 %d / %d" % (len(done), len(mine)))
        return 0

    # 过滤：默认跳过已经成功有磁力的；err/miss/没查过的都要查。
    # --redo 语义是「强制重查」，必须优先于断点判断 —— 之前 `if c in done` 在最前，
    # 导致 --redo 也重查不了已进 done 的番号（假阴性永远救不回来）。
    todo = []
    for c in mine:
        if not args.redo:
            if c in done:
                continue
            row = conn.execute(
                "SELECT status,n FROM magnets WHERE code=?", (c,)).fetchone()
            if row and row[0] == "ok" and row[1] and row[1] > 0:
                continue
        todo.append(c)
    if args.limit:
        todo = todo[:args.limit]

    print("[任务] 分片 %s/%d 待查 %d 个%s"
          % (args.shard, args.shards, len(todo), "（强制重查）" if args.redo else ""),
          flush=True)
    if not todo:
        print("[完成] 没有待查的番号")
        push("分片 %s：没有待查的番号" % args.shard, 100)
        return 0

    if not args.no_wait:
        wait_proxy(5)

    t0 = time.time()
    stat = {"ok": 0, "miss": 0, "err": 0, "item": 0}
    bad = [0]
    pause_until = [0.0]
    n = 0

    for code in todo:
        # 冷却必须"等完再查当前这个"，不能 continue 跳到下一个。
        # 以前是 `if 还在冷却: sleep(≤5); continue` —— 180 秒冷却会以 5 秒一个的速度
        # 把后面三十多个番号凭空吞掉：既没查、也没进 done，只在本次运行里消失，
        # 状态墙上却按总数算进度，看起来像"爬了但没命中"。
        while pause_until[0] and time.time() < pause_until[0]:
            time.sleep(min(10.0, pause_until[0] - time.time()))
        try:
            res = H.magnet_search(code, force=True)
            items = res.get("items") or []
            if items:
                stat["ok"] += 1
                stat["item"] += len(items)
            else:
                stat["miss"] += 1
            bad[0] = 0
        except Exception as e:
            stat["err"] += 1
            bad[0] += 1
            try:
                MS.put(code, [], "", "err")
            except Exception:
                pass
            if bad[0] >= 6:
                bad[0] = 0
                pause_until[0] = time.time() + COOL_DOWN
                print("[!] 连续失败 6 次（%s）→ 冷却 %d 秒" % (str(e)[:50], COOL_DOWN),
                      flush=True)
            items = []

        done.add(code)
        n += 1
        # 断点：每条都记，重启不重复
        json.dump({"shard": args.shard, "shards": args.shards,
                   "done": sorted(done), "ts": time.time()},
                  open(prog_file, "w", encoding="utf-8"), ensure_ascii=False)

        if n % 100 == 0 or n == len(todo):
            el = time.time() - t0
            rate = n / el if el else 0
            eta = (len(todo) - n) / rate / 60 if rate else 0
            pct = round(n * 100.0 / len(todo), 1)
            line = ("分片%s %d/%d (%.0f%%) | 有磁力 %d(%d条) 无种 %d 失败 %d "
                    "| %.2f个/s 剩%.0f分"
                    % (args.shard, n, len(todo), pct, stat["ok"], stat["item"],
                       stat["miss"], stat["err"], rate, eta))
            print("[" + line + "]", flush=True)
            push(line, pct)

        if args.sleep:
            time.sleep(args.sleep * (0.75 + random.random() * 0.5))

    el = time.time() - t0
    s2 = MS.stats()
    summary = ("分片%s 本轮完成 %d 个/%.1f分 | 有磁力 %d(%d条) 无种 %d 失败 %d "
               "| 库累计 %d 番号/%d 条"
               % (args.shard, n, el / 60, stat["ok"], stat["item"],
                  stat["miss"], stat["err"], s2["hit"], s2["magnets"]))
    print("\n[" + summary + "]", flush=True)
    push(summary, 100)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
