#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""口径一致性自检 —— 同一指标在所有出口是不是同一个数。

为什么要有它：2026-12-13 凌晨发现同一件事在不同接口有 3～4 个名字，
`codes` 一个词三种含义（已查 / 队列 / 有磁力），结果首页、App、索引各报一个数。
人眼靠不住，让机器每天盯一遍。

检查三条不变量（详见 DATA_SCHEMA.md）：
  1. 数字同源：/stats.json、/full.json、/mags.json、/magnet-db.json 同指标同值
  2. 有磁力 ⟹ 可搜：磁力库 ok 的番号必须在可搜库里
  3. 库与端点一致：端点报的数 == 直接查 SQLite 算的数

用法：
  python check_consistency.py
  python check_consistency.py --base http://100.120.69.20:8899
  python check_consistency.py --skip-pool     # 跳过 8.8MB 的 /full.json

退出码：0 全一致；1 有不一致。
"""
import argparse
import json
import os
import sqlite3
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "magnet.sqlite")
COV_DIR = os.path.join(HERE, "covers")
DRIFT = 10          # 番号类指标：爬虫在写库时允许的条数漂移（不是口径错）
MAG_DRIFT = 120     # 磁力条数漂移更大：每个番号平均 +3 条，30/60 秒窗口攒得比番号快
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def get(base, path, timeout=120):
    with _OPENER.open(base.rstrip("/") + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def db_facts():
    """直接查 SQLite 算出来的"真值"，端点必须跟它对上。"""
    c = sqlite3.connect(DB)
    tot = c.execute("SELECT COUNT(*) FROM magnets").fetchone()[0]
    ok = c.execute("SELECT COUNT(*) FROM magnets WHERE status='ok'").fetchone()[0]
    okn = c.execute("SELECT COUNT(*) FROM magnets WHERE status='ok' AND n>0").fetchone()[0]
    miss = c.execute("SELECT COUNT(*) FROM magnets WHERE status='miss'").fetchone()[0]
    err = c.execute("SELECT COUNT(*) FROM magnets WHERE status='err'").fetchone()[0]
    mn = c.execute("SELECT COALESCE(SUM(n),0) FROM magnets").fetchone()[0]
    queue = c.execute("SELECT COUNT(*) FROM codes").fetchone()[0]
    okcodes = set(r[0] for r in c.execute(
        "SELECT code FROM magnets WHERE status='ok' AND n>0"))
    return {"queried": tot, "ok": ok, "ok_with_magnets": okn, "miss": miss,
            "err": err, "magnet_count": int(mn), "queue": queue, "okcodes": okcodes}


def cov_files():
    try:
        return sum(1 for f in os.listdir(COV_DIR)
                   if not f.endswith(".tmp") and not f.endswith(".part"))
    except OSError:
        return 0


def norm(code):
    return str(code or "").upper().replace("-", "").replace(" ", "")


class Report:
    def __init__(self):
        self.rows = []          # (指标, 来源, 值)
        self.bad = []           # 不一致描述
        self.warn = []

    def add(self, metric, source, value):
        self.rows.append((metric, source, value))

    def same(self, metric, pairs, note="", tol=0):
        """pairs = [(来源, 值)]。tol=允许的实时漂移（爬虫在写库时会有几条差）。

        实时漂移和"口径错"是两回事：前者是同一份数据在几秒内变了，
        后者是同一件事被数成了不同的东西。所以给实时指标留 tol，
        结构性指标（可搜数、队列长度）一律 tol=0。
        """
        vals = [v for _, v in pairs if v is not None]
        for s, v in pairs:
            self.add(metric, s, v)
        if not vals:
            self.warn.append("%s 没有任何来源给值" % metric)
            return
        gap = max(vals) - min(vals)
        if gap > tol:
            self.bad.append("%s 不一致：%s%s" % (
                metric, " / ".join("%s=%s" % (s, v) for s, v in pairs),
                ("（%s）" % note) if note else ""))
        elif gap:
            print("  [ok] %-22s %s（漂移 %d，实时写库，正常）"
                  % (metric, vals[0], gap))
        else:
            print("  [ok] %-22s %s" % (metric, vals[0]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8899")
    ap.add_argument("--skip-pool", action="store_true",
                    help="跳过 /full.json（8.8MB，慢）")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    R = Report()

    print("== 拉端点 ==")
    try:
        stats = get(base, "/stats.json")
    except Exception as e:                                     # noqa: BLE001
        print("[失败] /stats.json 拉不到：%s" % str(e)[:100])
        print("        hub 在跑吗？端口对吗？")
        return 1
    dbm = get(base, "/magnet-db.json")
    mags = get(base, "/mags.json")
    pool = None if args.skip_pool else get(base, "/full.json", timeout=180)
    print("  stats / magnet-db / mags%s 都拿到了"
          % ("" if pool is None else " / full"))

    print("\n== 不变量 1：数字同源 ==")
    R.same("可搜番号 works_total", [
        ("stats", stats.get("works_total")),
        ("full.count", None if pool is None else pool.get("count")),
        ("full.works_total", None if pool is None else pool.get("works_total")),
    ], tol=0)
    R.same("有磁力番号 works_with_magnets", [
        ("stats", stats.get("works_with_magnets")),
        ("magnet-db", dbm.get("works_with_magnets")),
    ], note="stats 与 magnet-db 共用快照，必须同值", tol=0)
    R.same("有磁力番号 vs 磁力包", [
        ("stats", stats.get("works_with_magnets")),
        ("mags.codes", mags.get("codes")),
        ("mags.works_with_magnets", mags.get("works_with_magnets")),
    ], note="磁力包独立快照 60s，允许少量漂移", tol=DRIFT)
    R.same("磁力条数 magnet_count", [
        ("stats", stats.get("magnet_count")),
        ("magnet-db", dbm.get("magnet_count")),
    ], tol=0)
    R.same("磁力条数 vs 磁力包", [
        ("stats", stats.get("magnet_count")),
        ("mags.n", mags.get("n")),
        ("mags.magnet_count", mags.get("magnet_count")),
    ], note="同上", tol=MAG_DRIFT)
    R.same("已查番号 works_queried", [
        ("stats", stats.get("works_queried")),
        ("magnet-db.works_queried", dbm.get("works_queried")),
        ("magnet-db.codes", dbm.get("codes")),
    ], tol=0)

    print("\n== 不变量 3：库与端点一致 ==")
    f = db_facts()
    R.same("queried vs DB", [("stats", stats.get("works_queried")),
                             ("sqlite", f["queried"])],
           note="stats 缓存 30s，爬虫在写", tol=DRIFT)
    R.same("with_magnets vs DB", [("stats", stats.get("works_with_magnets")),
                                  ("sqlite", f["ok_with_magnets"])], tol=DRIFT)
    R.same("magnet_count vs DB", [("stats", stats.get("magnet_count")),
                                  ("sqlite", f["magnet_count"])],
           note="磁力条数增长快", tol=MAG_DRIFT)
    R.same("queue vs DB", [("stats", stats.get("works_in_crawl_list")),
                           ("sqlite", f["queue"])], tol=0)
    R.same("covers vs 磁盘", [("stats", stats.get("covers_cached")),
                              ("files", cov_files())],
           note="手机正在下封面时会涨", tol=5)

    if pool is not None:
        print("\n== 不变量 2：有磁力 ⟹ 可搜 ==")
        have = set(norm(r[0]) for r in (pool.get("pool") or []) if r)
        missing = [c for c in f["okcodes"] if norm(c) not in have]
        for metric, pairs in (("磁力番号缺失数", [("评估", len(missing))]),):
            R.add(metric, pairs[0][0], pairs[0][1])
        if missing:
            R.bad.append("有 %d 个有磁力的番号搜不到：%s"
                         % (len(missing), ", ".join(missing[:8])))
            print("  [!!] 缺失 %d 个，样本：%s" % (len(missing), missing[:8]))
        else:
            print("  [ok] 磁力库里 %d 个有磁力番号，全部可搜" % len(f["okcodes"]))
    else:
        R.warn.append("跳过不变量 2（--skip-pool）")

    print("\n== 汇总 ==")
    for w in R.warn:
        print("  [提示] %s" % w)
    if R.bad:
        for b in R.bad:
            print("  [不一致] %s" % b)
        print("\n结论：有 %d 处不一致，按 DATA_SCHEMA.md 的规范名改。" % len(R.bad))
        return 1
    print("结论：全部一致 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
