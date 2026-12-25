# -*- coding: utf-8 -*-
"""BT4G 磁力补充采集器（RSS 口，无浏览器）+ 双机分工。

跟上一版（_tmp/bt4g_crawl.py）的区别只有一个：不再「自己闷头爬自己的队列」，
而是每 20 个一批先向状态墙 claim，只有领到的才爬，爬完立刻 report。
结果同时进本机账本并镜像对端 —— 两台机器谁爬到的，另一台都能直接用。

队列是同一份全量，不预分片：谁先领谁做，另一台自动跳过。
对端掉线时会照常领到全部（对方租约不阻挡），不会空转。

用法：
  python bt4g_crawl.py                 # 跑完整个队列
  python bt4g_crawl.py --limit 100     # 只跑 100 个
  python bt4g_crawl.py --task bt4g --gap 7 --proxy http://127.0.0.1:7890
  python bt4g_crawl.py --pull-only     # 只拉对端数据 + 合并导出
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

QUEUE = os.path.join(HERE, "bt4g_codes.json")
PROG = os.path.join(HERE, "_bt4g_progress.json")
TAIL = os.path.join(HERE, "_bt4g_hits.jsonl")
MASTER = os.path.join(HERE, "_mags_tmp.json")
OUT_COORD = os.path.join(HERE, "_coord_mags.json")
TASK = "bt4g-magnet"          # 必须和 wls 的 run_bt4g.ps1 -Task 一致，否则两边各记一套＝白干
BATCH = 20
CARD = "BT4G补磁力·" + (os.environ.get("COMPUTERNAME") or "pc")


def _arg(name, default=None):
    a = sys.argv
    if name in a:
        i = a.index(name)
        if i + 1 < len(a):
            return a[i + 1]
    return default


PROXY = _arg("--proxy", os.environ.get("BT4G_PROXY", "http://127.0.0.1:7890"))
OP = urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))


def load_lib():
    """库里已有的 hash（含对端刚交的），用来算「新增」。"""
    s = set()
    for fp in (MASTER, OUT_COORD):
        try:
            d = json.load(open(fp, encoding="utf-8")).get("d") or {}
        except Exception:
            continue
        for v in d.values():
            for it in v:
                if it and isinstance(it, list) and it[0]:
                    s.add(str(it[0]).lower())
    return s


def rss(query, timeout=25):
    u = "https://bt4gprx.com/search?q=%s&page=rss" % urllib.parse.quote(query)
    req = urllib.request.Request(u, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/rss+xml,application/xml;q=0.9,*/*;q=0.8"})
    with OP.open(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def parse(xml, code):
    """只认标题里真含这个番号的条目，否则 OFJE-492 会捞回一堆无关片。"""
    np = coord.norm(code)
    out = []
    for it in re.findall(r"<item>(.*?)</item>", xml, re.S):
        def g(tag):
            m = re.search(r"<%s>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</%s>" % (tag, tag), it, re.S)
            return (m.group(1) or "").strip() if m else ""
        title, link = g("title"), g("link")
        hs = re.search(r"btih:([0-9a-zA-Z]{32,40})", link + " " + it)
        if not hs:
            continue
        if np not in coord.norm(re.sub(r"[^0-9A-Za-z]", " ", title)):
            continue
        out.append({"hash": hs.group(1).lower(), "title": title[:180]})
    return out


def crawl_one(q, code):
    """返回 (rows, err)。429 才长退避重试；网络层失败立刻返回，别在死网里空转。"""
    try:
        return parse(rss(q), code), ""
    except urllib.error.HTTPError as e:
        if e.code != 429:
            return [], "HTTP %d" % e.code
        for _ in range(4):
            wait = 45 + random.random() * 20
            print("  [429] %s 退避 %.0fs" % (q, wait), flush=True)
            time.sleep(wait)
            try:
                return parse(rss(q), code), ""
            except urllib.error.HTTPError as e2:
                if e2.code != 429:
                    return [], "HTTP %d" % e2.code
            except Exception as e2:
                return [], str(e2)[:60]
        return [], "429 持续"
    except Exception as e:
        return [], str(e)[:60]


def main():
    if "--pull-only" in sys.argv:
        n = coord.pull(None)
        out, codes, mags = coord.export(None, OUT_COORD)
        print(json.dumps({"pulled": n, "out": out, "codes": codes, "mags": mags},
                         ensure_ascii=False))
        return

    task = _arg("--task", TASK)
    gap = float(_arg("--gap", "7"))
    limit = int(_arg("--limit", "0"))
    try:
        queue = json.load(open(QUEUE, encoding="utf-8"))
    except Exception:
        print("缺队列文件 %s" % QUEUE)
        return

    lib = load_lib()
    done = set()
    try:
        done = set(json.load(open(PROG, encoding="utf-8")).get("done") or [])
    except Exception:
        pass

    ok = hit = newh = oldh = fails = skip = neterr = 0
    consec_err = 0
    abort = False
    t0 = time.time()
    pos = 0
    print("队列 %d，已做 %d，本机 %s，板 %s" %
          (len(queue), len(done), coord.SELF, coord._authority()[0]), flush=True)

    with open(TAIL, "a", encoding="utf-8") as fo:
        while pos < len(queue):
            if limit and ok >= limit:
                break
            batch = [x for x in queue[pos:pos + BATCH] if x.get("k") not in done]
            pos += BATCH
            if not batch:
                continue
            granted = set(coord.claim(task, [x["k"] for x in batch]))
            skip += len(batch) - len(granted)
            handled = set()
            for x in batch:
                if limit and ok >= limit:
                    break
                if x["k"] not in granted:
                    continue          # 对端在做了，跳过（不重复爬）
                rows, err = crawl_one(x["q"], x["k"])
                if err:
                    # 网络层失败 ≠ 没结果：不记账、标回未做，下次重来
                    neterr += 1
                    consec_err += 1
                    coord.release(task, [x["k"]])
                    print("[    ] %-14s 失败 %s（已还回队列）" % (x["q"], err), flush=True)
                    if consec_err >= 6:
                        print("!! 连续 6 个网络失败，停跑。这些番号没有标成「无结果」，"
                              "换好网络再来一次即可。", flush=True)
                        abort = True
                        break
                    time.sleep(3)
                    continue
                consec_err = 0
                ok += 1
                handled.add(x["k"])
                hs = [r["hash"] for r in rows]
                nh = [h for h in hs if h not in lib]
                if rows:
                    hit += 1
                    newh += len(nh)
                    oldh += len(hs) - len(nh)
                    for r in rows:
                        r.update({"k": x["k"], "q": x["q"], "in_lib": r["hash"] in lib})
                        fo.write(json.dumps(r, ensure_ascii=False) + "\n")
                    lib.update(hs)
                    print("[%4d] %-14s %2d 条 / 新增 %2d" % (ok, x["q"], len(hs), len(nh)),
                          flush=True)
                else:
                    fails += 1
                    print("[%4d] %-14s —  无精确结果" % (ok, x["q"]), flush=True)
                fo.flush()
                coord.report(task, x["k"], hs, "ok" if rows else "miss")
                done.add(x["k"])
                json.dump({"done": sorted(done),
                           "stats": {"ok": ok, "hit": hit, "new": newh, "old": oldh,
                                     "fails": fails, "skip": skip, "neterr": neterr,
                                     "elapsed_s": int(time.time() - t0)}},
                          open(PROG, "w", encoding="utf-8"), ensure_ascii=False)
                if ok % 10 == 0:
                    tot = max(1, len(queue))
                    coord.card(CARD, min(99, 100.0 * (len(done)) / tot),
                               "本机 %d/%d · 磁力 %d · 新增 %d · 让出 %d" %
                               (len(done), tot, newh + oldh, newh, skip))
                time.sleep(gap + random.random() * 2)
            if abort:
                break
            # 领到但这次没做的（比如正好撞上 --limit），立刻还回去，别占 30 分钟
            idle = [c for c in granted if c not in handled]
            if idle:
                coord.release(task, idle)

    print("\n== 本次 ==")
    print(f"查询 {ok}，有结果 {hit} ({100.0 * hit / max(ok, 1):.0f}%)，"
          f"磁力 {newh + oldh}，新增 {newh} ({100.0 * newh / max(newh + oldh, 1):.0f}%)，"
          f"空 {fails}，网络失败 {neterr}，让给对端 {skip}，{(time.time() - t0) / 60:.0f} 分钟",
          flush=True)

    # 收尾：把对端数据拉回来，合并导出，喂给构建脚本
    p = coord.pull(None)
    out, codes, mags = coord.export(None, OUT_COORD)
    print("对端拉回 %d 行；合并导出 %s：%d 个番号 / %d 条磁力" % (p, out, codes, mags), flush=True)
    coord.card(CARD, 100, "本机收工：查询 %d · 新增 %d · 让出 %d；合并后 %d 番号 / %d 条" %
               (ok, newh, skip, codes, mags), typ="done")


if __name__ == "__main__":
    main()
