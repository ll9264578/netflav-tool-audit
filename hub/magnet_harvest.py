# -*- coding: utf-8 -*-
"""任务 B：去磁力站取数（双机协作，多站合并）。

跟番号采集(code-harvest)分开：这个任务只回答「这个番号在哪能下」，不碰番号池。
领活单位 = 番号本身。一台机器领到后，依次问所有站，结果合成一份 report：
  · BT4G   —— RSS 口（bt4g_crawl.parse 复用）
  · sukebei —— source_hub.magnet_search 复用（带本机磁盘缓存 + 镜像域名）
以后加新站只要往 SOURCES 里加一个函数，不用改协作逻辑。

关键铁律（踩过的坑）：
  · 网络失败 = release 还回队列，不记 miss（miss 表示「确认没有种子」）
  · 连续 6 次网络失败自动停，不把整个队列刷成空结果
  · 撞上 --limit 没做的，立刻 release，别占 30 分钟租约
  · 收尾 pull + export，账本与对端合并后喂 _merge_bt4g.py

用法：
  python magnet_harvest.py --limit 5 --gap 6 --proxy http://127.0.0.1:7897
  python magnet_harvest.py --dry                   只看队列与任务名
  python magnet_harvest.py --export                只合并导出，不爬
"""
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import coord  # noqa: E402
import bt4g_crawl as B4G  # noqa: E402  复用 rss/parse
import source_hub as SH  # noqa: E402  复用 magnet_search

TASK = "magnet-harvest"        # 双机必须逐字一致
QUEUE = os.path.join(HERE, "bt4g_codes.json")
OUT = os.path.join(HERE, "_coord_mags.json")
CARD = "磁力取数·" + (os.environ.get("COMPUTERNAME") or "pc")


def _arg(name, default=None):
    a = sys.argv
    if name in a and a.index(name) + 1 < len(a):
        return a[a.index(name) + 1]
    return default


def _hash_of(s):
    m = re.search(r"btih:([0-9a-zA-Z]{32,40})", str(s or ""))
    return m.group(1).lower() if m else ""


def src_bt4g(code, q, proxy):
    """返回 (hash列表, 错误串)。保留 BT4G 的 429 退避逻辑。"""
    B4G.OP = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    rows, err = B4G.crawl_one(q, code)
    return [r["hash"] for r in rows], err


def src_sukebei(code, proxy):
    """返回 (hash列表, 错误串)。magnet_search 自带磁盘缓存，重复番号不打站。"""
    SH.PROXY = proxy
    try:
        res = SH.magnet_search(code)
        hs = [_hash_of(it.get("magnet")) for it in (res.get("items") or [])]
        return [h for h in hs if len(h) == 40], ""
    except Exception as e:
        return [], str(e)[:60]


SOURCES = [("bt4g", src_bt4g), ("sukebei", src_sukebei)]


def harvest(code, q, proxy):
    """问一遍所有站，合并去重。返回 (hash列表, 是否有网络失败)。"""
    allh, failed = [], False
    for name, fn in SOURCES:
        hs, err = fn(code, q, proxy) if name == "bt4g" else fn(code, proxy)
        if err:
            failed = True
            print("    [%s] %s" % (name, err[:50]), flush=True)
        allh += hs
        time.sleep(0.3)
    return sorted(set(allh)), failed


def main():
    task = _arg("--task", TASK)
    proxy = _arg("--proxy", "http://127.0.0.1:7897")
    gap = float(_arg("--gap", "6"))
    limit = int(_arg("--limit", "0") or 0)

    if "--dry" in sys.argv:
        q = json.load(open(QUEUE, encoding="utf-8"))
        print(json.dumps({"task": task, "queue": len(q), "sources": [n for n, _ in SOURCES],
                          "first": q[:3]}, ensure_ascii=False))
        return
    if "--export" in sys.argv:
        n = coord.pull(None)
        fp, codes, mags = coord.export(None, OUT)
        print(json.dumps({"pulled": n, "out": fp, "codes": codes, "mags": mags},
                         ensure_ascii=False))
        return

    queue = json.load(open(QUEUE, encoding="utf-8"))
    lib = set()
    try:
        d = json.load(open(OUT, encoding="utf-8"))
        for v in (d.get("d") or {}).values():
            lib.update(x[0] for x in v if x)
    except Exception:
        pass

    done = set()
    prog = os.path.join(HERE, "_magnet_harvest_progress.json")
    try:
        done = set(json.load(open(prog, encoding="utf-8")).get("done") or [])
    except Exception:
        pass

    ok = hit = new = neterr = skip = consec = 0
    abort = False
    board = coord._authority()[0]
    print("队列 %d，本机已做 %d，本机 %s，板 %s" % (len(queue), len(done), coord.SELF, board),
          flush=True)

    pos = 0
    while pos < len(queue):
        if limit and ok >= limit:
            break
        batch = [x for x in queue[pos:pos + 20] if x.get("k") not in done]
        pos += 20
        if not batch:
            continue
        granted = set(coord.claim(task, [x["k"] for x in batch]))
        skip += len(batch) - len(granted)
        handled = set()
        for x in batch:
            if limit and ok >= limit:
                break
            if x["k"] not in granted:
                continue
            code, q = x["k"], x.get("q") or x["k"]
            allh, failed = harvest(code, q, proxy)
            if failed and not allh:
                neterr += 1
                consec += 1
                coord.release(task, [code])
                print("[    ] %-14s 网络失败（已还回）" % q, flush=True)
                if consec >= 6:
                    print("!! 连续 6 次网络失败，停跑；这些番号没有标成无结果", flush=True)
                    abort = True
                    break
                continue
            consec = 0
            ok += 1
            handled.add(code)
            fresh = [h for h in allh if h not in lib]
            if allh:
                hit += 1
                new += len(fresh)
                lib.update(allh)
            coord.report(task, code, allh, "ok" if allh else "miss")
            done.add(code)
            json.dump({"done": sorted(done)}, open(prog, "w", encoding="utf-8"), ensure_ascii=False)
            print("[%4d] %-14s %d 条 / 新 %d%s" %
                  (ok, q, len(allh), len(fresh), "  [部分站失败]" if failed else ""),
                  flush=True)
            if ok % 10 == 0:
                coord.card(CARD, min(99, 100.0 * len(done) / max(len(queue), 1)),
                           "本机 %d · 磁力 %d · 新增 %d · 让出 %d" % (ok, hit, new, skip))
            time.sleep(gap + random.random() * 2)
        if abort:
            break
        idle = [c for c in granted if c not in handled]
        if idle:
            coord.release(task, idle)

    coord.pull(None)
    fp, codes, mags = coord.export(None, OUT)
    print("\n收尾：本轮查 %d，让给对端 %d，网络失败 %d；合并导出 %d 番号 / %d 磁力" %
          (ok, skip, neterr, codes, mags), flush=True)


if __name__ == "__main__":
    main()
