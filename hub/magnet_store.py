# -*- coding: utf-8 -*-
"""磁力库：SQLite 存储（取代 magnet_db.json）

为什么换 SQLite：
  · 全量 2.6 万个番号、每码几十条磁力，JSON 一次全量重写 50~60MB，每 10 秒一次会拖死磁盘
  · 单条落盘（WAL）→ 断电最多丢最后一条，不会出现"写到一半整个库坏掉"
  · 能按日期排序取任务、能统计命中率、能区分"没查过"和"查过确实没有种子"

两张表：
  magnets(code, ts, at, n, items, status)   status: ok / miss（确认无种）/ err（请求失败）
  codes(code, site, date, src)              任务清单，date 用于排优先级

兼容：第一次打开时把旧的 magnet_db.json 导进来，导完改名留底，不删。
"""
import json
import os
import sqlite3
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "magnet.sqlite")
LEGACY = os.path.join(HERE, "magnet_db.json")

_lock = threading.Lock()
_conn = [None]

SCHEMA = """
CREATE TABLE IF NOT EXISTS magnets(
  code   TEXT PRIMARY KEY,
  ts     REAL,
  at     TEXT,
  n      INTEGER DEFAULT 0,
  items  TEXT,
  status TEXT DEFAULT 'ok'
);
CREATE INDEX IF NOT EXISTS i_mag_ts  ON magnets(ts);
CREATE INDEX IF NOT EXISTS i_mag_st  ON magnets(status);
CREATE TABLE IF NOT EXISTS codes(
  code TEXT PRIMARY KEY,
  site TEXT,
  date TEXT,
  src  TEXT
);
CREATE INDEX IF NOT EXISTS i_codes_date ON codes(date);
"""


def conn():
    with _lock:
        if _conn[0] is None:
            c = sqlite3.connect(DB, check_same_thread=False, timeout=20)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.executescript(SCHEMA)
            _conn[0] = c
            _migrate(c)
        return _conn[0]


def _migrate(c):
    """旧 JSON 库一次性导入；导完把文件改名，别让两个真相并存"""
    if not os.path.exists(LEGACY):
        return
    try:
        if c.execute("SELECT COUNT(*) FROM magnets").fetchone()[0] > 0:
            return
        with open(LEGACY, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or not d:
            return
        rows = []
        for k, v in d.items():
            if not isinstance(v, dict):
                continue
            items = v.get("items") or []
            rows.append((k, float(v.get("ts") or 0), v.get("at") or "",
                         len(items), json.dumps(items, ensure_ascii=False),
                         "ok" if items else "miss"))
        c.executemany("INSERT OR REPLACE INTO magnets(code,ts,at,n,items,status) VALUES(?,?,?,?,?,?)",
                      rows)
        c.commit()
        os.replace(LEGACY, LEGACY + ".imported")
        print("[磁力库] 已从 magnet_db.json 导入 %d 条 → %s" % (len(rows), os.path.basename(DB)))
    except Exception as e:                                  # noqa: BLE001
        print("[磁力库] 旧库导入跳过：%s" % e)


def get(code):
    """→ {ts, at, n, items[], status} 或 None"""
    row = conn().execute(
        "SELECT ts, at, n, items, status FROM magnets WHERE code=?", (code,)).fetchone()
    if not row:
        return None
    ts, at, n, items, status = row
    try:
        items = json.loads(items or "[]")
    except Exception:                                       # noqa: BLE001
        items = []
    return {"ts": float(ts or 0), "at": at or "", "n": int(n or 0),
            "items": items, "status": status or "ok"}


def put(code, items, at="", status="ok", ts=None):
    items = items or []
    c = conn()
    c.execute("INSERT OR REPLACE INTO magnets(code,ts,at,n,items,status) VALUES(?,?,?,?,?,?)",
              (code, float(ts or time.time()), at, len(items),
               json.dumps(items, ensure_ascii=False), status))
    c.commit()


def stats():
    c = conn()
    tot = c.execute("SELECT COUNT(*) FROM magnets").fetchone()[0]
    ok = c.execute("SELECT COUNT(*) FROM magnets WHERE status='ok'").fetchone()[0]
    miss = c.execute("SELECT COUNT(*) FROM magnets WHERE status='miss'").fetchone()[0]
    err = c.execute("SELECT COUNT(*) FROM magnets WHERE status='err'").fetchone()[0]
    n = c.execute("SELECT COALESCE(SUM(n),0) FROM magnets").fetchone()[0]
    codes = c.execute("SELECT COUNT(*) FROM codes").fetchone()[0]
    return {"codes": codes, "queried": tot, "hit": ok, "miss": miss, "err": err,
            "magnets": int(n), "db": DB,
            "size": os.path.getsize(DB) if os.path.exists(DB) else 0}


def dump_ok():
    """导出所有「确实查到磁力」的番号，给手机做脱机库。

    紧凑格式，压体积：
      {去横线大写番号: [[hash40, title, mb, seeders], ...]}
    magnet 链接由前端自己拼（magnet:?xt=urn:btih:<hash>&dn=<title>），
    一条能省 70 多个字符；title 必须留，用户要靠它看画质和压制组。
    """
    c = conn()
    out, n = {}, 0
    for code, items in c.execute(
            "SELECT code, items FROM magnets WHERE status='ok' AND n>0"):
        try:
            arr = json.loads(items or "[]")
        except Exception:                                   # noqa: BLE001
            continue
        rows = []
        for it in arr:
            m = str((it or {}).get("magnet") or "")
            h = m.split("btih:")[-1].split("&")[0].lower() if "btih:" in m else ""
            if not re_hex(h):
                continue
            rows.append([h, str(it.get("title") or "")[:110],
                         int(it.get("mb") or 0), int(it.get("seeders") or 0)])
        if rows:
            rows.sort(key=lambda r: (-r[3], -r[2]))
            out[str(code).upper().replace("-", "")] = rows
            n += len(rows)
    return {"codes": len(out), "n": n, "d": out}


def re_hex(h):
    return len(h) in (32, 40) and all(ch in "0123456789abcdef" for ch in h)


def put_codes(rows):
    """rows: [(code, site, date, src)]"""
    c = conn()
    c.executemany("INSERT OR REPLACE INTO codes(code,site,date,src) VALUES(?,?,?,?)", rows)
    c.commit()
    return len(rows)


if __name__ == "__main__":
    print(json.dumps(stats(), ensure_ascii=False, indent=2))
