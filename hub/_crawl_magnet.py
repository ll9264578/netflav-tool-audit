# -*- coding: utf-8 -*-
"""磁力补全：把库里每个番号在 sukebei 的磁力抓下来，存进 magnet.sqlite

两条队列，一个进程：
  · 前沿队列（date >= --cutoff）：保证最新。缺记录、或 7 天没刷新 → 重查
  · 回填队列（date < --cutoff）  ：从新往旧慢慢啃，缺记录才查
  · 无日期的（FC2 老片）放最后

设计约束（都是踩过的坑）：
  · 只有一条命：靠 lock 文件防重复启动，第二实例直接退出
  · 必须能随时 Ctrl+C / 关机：每条查完立刻落盘，重启接着跑
  · 查空也记（status=miss）：确认"没种子"本身就是结果，不重查
  · 失败（网络/403）记 err，1 小时后才重试，不浪费配额
  · 连续失败 6 次冷却 3 分钟，冷却完自动续跑

用法：
  python _crawl_magnet.py --cutoff 2026-07-01 --minutes 180 --workers 3
  python _crawl_magnet.py --stats            # 只看进度不抓
"""
import argparse
import json
import os
import random
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)

import magnet_store as MS                                    # noqa: E402
import source_hub as H                                       # noqa: E402

LOCK = os.path.join(HERE, "_crawl_magnet.lock")
ERR_RETRY = 3600 * 24        # 失败条目一天后才重试（网络抖动别立刻再撞）
FRESH_DAYS = 7               # 前沿队列的刷新周期
DEFAULT_CUTOFF = "2026-07-01"


# ---------------------------------------------------------------- 单实例
def take_lock():
    if os.path.exists(LOCK):
        try:
            pid = int(open(LOCK).read().strip() or 0)
        except Exception:                                    # noqa: BLE001
            pid = 0
        if pid and pid != os.getpid():
            alive = False
            try:
                import ctypes
                k = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
                if k:
                    code = ctypes.c_ulong()
                    ctypes.windll.kernel32.GetExitCodeProcess(k, ctypes.byref(code))
                    alive = (code.value == 259)              # STILL_ACTIVE
                    ctypes.windll.kernel32.CloseHandle(k)
            except Exception:                                # noqa: BLE001
                alive = True
            if alive:
                print("[跳过] 已经有一个补全进程在跑（PID %d），本进程退出" % pid)
                return False
    open(LOCK, "w").write(str(os.getpid()))
    return True


# ---------------------------------------------------------------- 建清单
def _kdump():
    """官网归档：18,464 部，带 code/date/site"""
    p = os.path.join(HERE, "official_dump.json")
    try:
        items = json.load(open(p, encoding="utf-8")).get("items") or []
    except Exception:                                        # noqa: BLE001
        return []
    out = []
    for it in items:
        c = str(it.get("code") or "").strip()
        if c:
            out.append((c, str(it.get("site") or ""), str(it.get("date") or "")[:10], "off"))
    return out


def _fc2():
    p = os.path.join(HERE, "fc2_meta.json")
    try:
        meta = json.load(open(p, encoding="utf-8"))
    except Exception:                                        # noqa: BLE001
        meta = {}
    codes = []
    try:
        codes = [l.strip() for l in open(os.path.join(HERE, "fc2_codes.txt"), encoding="utf-8")
                 if l.strip()]
    except Exception:                                        # noqa: BLE001
        pass
    for c in codes:
        d = re.sub(r"\D", "", c)
        if not d:
            continue
        m = meta.get("FC2-" + d) or meta.get(d) or {}
        codes_out = ("FC2-PPV-" + d, "FC2", str((m or {}).get("date") or "")[:10], "fc2")
        yield codes_out


def build_codes():
    rows, seen = [], set()
    for code, site, date, src in _kdump():
        key = H._sk_query(code)[0]
        if key and key not in seen:
            seen.add(key)
            rows.append((key, site, date, src))
    for code, site, date, src in _fc2():
        key = H._sk_query(code)[0]
        if key and key not in seen:
            seen.add(key)
            rows.append((key, site, date, src))
    MS.put_codes(rows)
    print("[清单] 写入 codes 表 %d 条" % len(rows), flush=True)
    return len(rows)


# ---------------------------------------------------------------- 取任务
def todo(cutoff, limit=0, refresh_frontier=True, recheck_bad=False):
    """按优先级排出这一轮要查的番号：前沿 → 回填（新→旧）→ 无日期

    注意：官网会提前挂"未来发售"的片子（如 2027-01），那些现在必然没有种子，
    查了纯浪费配额 —— 直接用 today 卡住，等发售日到了再查。
    """
    now = time.time()
    fresh_edge = now - FRESH_DAYS * 86400
    today = time.strftime("%Y-%m-%d")
    # recheck_bad：代理临时开通时的一次性全量补漏 —— err 和 miss 都重查，
    # 但 ok（已抓到磁力）不动，那些是好数据，重查纯浪费配额。
    if recheck_bad:
        where = """(m.code IS NULL OR m.status IN ('err','miss'))"""
        # 占位符顺序：WHERE 的 today → ORDER BY 的 cutoff
        params = [today, cutoff]
    else:
        where = """(m.code IS NULL
             OR (m.status = 'err' AND m.ts < ?)
             OR (? AND c.date >= ? AND m.status IN ('ok','miss') AND m.ts < ?))"""
        params = [today, now - ERR_RETRY, 1 if refresh_frontier else 0, cutoff, fresh_edge, cutoff]
    sql = """
      SELECT c.code, c.date, c.site, m.status, m.ts
      FROM codes c LEFT JOIN magnets m ON m.code = c.code
      WHERE (c.date = '' OR c.date IS NULL OR c.date <= ?)
        AND %s
      ORDER BY CASE WHEN c.date >= ? THEN 0 ELSE 1 END,
               CASE WHEN c.date = '' OR c.date IS NULL THEN 2 ELSE 1 END,
               c.date DESC
    """ % where
    if limit:
        sql += " LIMIT %d" % int(limit)
    return MS.conn().execute(sql, params).fetchall()


def wait_proxy(minutes=10):
    """开机自启时 Clash 可能还没起来：先等 7897 能连上，别把整批都记成"失败" """
    import socket
    end = time.time() + minutes * 60
    while time.time() < end:
        try:
            s = socket.create_connection(("127.0.0.1", 7897), timeout=1.5)
            s.close()
            return True
        except OSError:
            time.sleep(5)
    print("[等代理] %d 分钟都没等到 127.0.0.1:7897，先退出（下次开机再来）" % minutes)
    return False


# ---------------------------------------------------------------- 抓
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cutoff", default=DEFAULT_CUTOFF, help="时间节点：这天之后的必须保证")
    ap.add_argument("--minutes", type=float, default=180, help="本次最多跑多少分钟，0=不限")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--sleep", type=float, default=0.6)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--stats", action="store_true", help="只看进度")
    ap.add_argument("--no-refresh", action="store_true", help="不重查已抓过的（只补缺）")
    ap.add_argument("--no-wait", action="store_true", help="不等代理，直接开跑")
    ap.add_argument("--recheck-bad", action="store_true", help="重查 err+miss（代理临时开通时补漏，ok 不动）")
    args = ap.parse_args()

    if not args.stats and not args.no_wait and not wait_proxy():
        return 0

    build_codes()
    st = MS.stats()
    print("[库] 清单 %d | 查过 %d（有磁力 %d / 确认无种 %d / 失败 %d）| 磁力 %d 条"
          % (st["codes"], st["queried"], st["hit"], st["miss"], st["err"], st["magnets"]), flush=True)
    if args.stats:
        return 0

    q = todo(args.cutoff, args.limit, refresh_frontier=not args.no_refresh,
             recheck_bad=args.recheck_bad)
    if not q:
        print("[完成] 没有待查的番号了")
        return 0
    print("[任务] 本轮 %d 个 | 节点 %s | %d 并发 | 上限 %.0f 分钟"
          % (len(q), args.cutoff, args.workers, args.minutes or 0), flush=True)

    if not take_lock():
        return 0

    ql = threading.Lock()
    queue = list(q)
    queue.reverse()
    stat = {"ok": 0, "miss": 0, "err": 0, "item": 0}
    t0 = time.time()
    deadline = t0 + args.minutes * 60 if args.minutes else 0
    stop = threading.Event()
    bad = [0]                    # 连续失败
    pause = [0.0]

    def one(code):
        try:
            res = H.magnet_search(code, force=True)
        except Exception as e:                               # noqa: BLE001
            with ql:
                stat["err"] += 1
                bad[0] += 1
                if bad[0] >= 6:
                    bad[0] = 0
                    pause[0] = time.time() + 180
                    print("[!] 连续失败 6 次（%s）→ 冷却 180 秒" % str(e)[:60], flush=True)
            try:
                MS.put(code, [], "", "err")
            except Exception:                                # noqa: BLE001
                pass
            return
        items = res.get("items") or []
        with ql:
            bad[0] = 0
            stat["item"] += len(items)
            if items:
                stat["ok"] += 1
            else:
                stat["miss"] += 1

    def runner(wid):
        while not stop.is_set():
            if deadline and time.time() > deadline:
                stop.set()
                return
            if pause[0] and time.time() < pause[0]:
                time.sleep(1.0)
                continue
            with ql:
                if not queue:
                    stop.set()
                    return
                code = queue.pop()[0]          # 行是 (code, date, site, status, ts)，只要第一列
            one(code)
            with ql:
                n = stat["ok"] + stat["miss"] + stat["err"]
                if n % 25 == 0:
                    el = time.time() - t0
                    rate = n / el if el else 0
                    left = len(queue)
                    eta = left / rate / 60 if rate else 0
                    print("[%d/%d] 有磁力 %d 无种 %d 失败 %d | %.2f 个/s 剩 %.0f 分"
                          % (n, len(q), stat["ok"], stat["miss"], stat["err"], rate, eta),
                          flush=True)
            if args.sleep:
                time.sleep(args.sleep * (0.75 + random.random() * 0.5))

    ths = [threading.Thread(target=runner, args=(i,), daemon=True) for i in range(args.workers)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    stop.set()

    n = stat["ok"] + stat["miss"] + stat["err"]
    el = time.time() - t0
    print("\n[本轮完成] %d 个 / %.1f 分钟 | 有磁力 %d（%d 条）无种 %d 失败 %d | %.2f 个/s"
          % (n, el / 60, stat["ok"], stat["item"], stat["miss"], stat["err"], n / el if el else 0),
          flush=True)
    s2 = MS.stats()
    print("[库] 累计查过 %d：有磁力 %d / 确认无种 %d / 失败 %d | 磁力 %d 条 | %.1f MB"
          % (s2["queried"], s2["hit"], s2["miss"], s2["err"], s2["magnets"],
             s2["size"] / 1048576), flush=True)
    try:
        os.remove(LOCK)
    except Exception:                                        # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main() or 0)
    finally:
        try:
            if os.path.exists(LOCK):
                os.remove(LOCK)
        except Exception:                                    # noqa: BLE001
            pass
