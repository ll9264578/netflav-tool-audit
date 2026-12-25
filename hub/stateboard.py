# -*- coding: utf-8 -*-
"""通用状态总线 stateboard（端口 8901，独立于 hub 的 8899）。

一台电脑跑一个。AI 写的后台脚本用 push.py 把状态 POST 到本机（localhost），
手机 App 经 Tailscale 拉两台电脑的 /api，汇总成状态墙。任一台关机，手机显示缓存。

接口：
  POST /push              推状态  {task,type,pct,note,text,url,file,host}
  GET  /api               聚合状态（内置数据源 + 手工推送的任务）
  GET  /ui.json           热更新版本探测（App 启动用）
  GET  /ui/ 或 /          返回 dash/index.html（每次现读，改了手机重开即生效）
  GET  /f?k=<hash>        下载脚本推送的本地文件
  GET  /pull              同 /api，别名，语义更清楚

双机协作层（防「两台都干同一批活」，结果互通）：
  POST /work/claim        {task,codes[],host,ttl}  领活 → {granted[],taken[]}
  POST /work/report       {task,code,hs[],st,host} 交活，写账本 + 镜像对端
  POST /work/ledger       {lines[]}                对端镜像进来（幂等，不回头再镜像）
  POST /work/reset        {task}                   作废某任务的领取记录（重爬时用）
  GET  /work/claims?task=                          领取表（供对端对齐）
  GET  /work/ledger?since=&task=                   账本增量（拉对方数据）
  GET  /work/stats                                 各机器各任务的进度
"""
import os, json, time, sqlite3, re, hashlib, threading, binascii, ipaddress, secrets
import collections
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote
from urllib.request import Request, build_opener, ProxyHandler

HERE = os.path.dirname(os.path.abspath(__file__))
PROG = os.path.join(HERE, "_fulltorrents_progress.json")
DB   = os.path.join(HERE, "magnet.sqlite")
DASH_HTML = os.path.join(HERE, "dash", "index.html")
BOARD_FILE = os.path.join(HERE, "_stateboard.json")   # 手工推送的任务状态 + 事件流
FILE_DIR = os.path.join(HERE, "_stateboard_files")    # 电脑→手机 快传落地目录
INBOX_DIR = os.path.join(HERE, "_stateboard_inbox")   # 手机→电脑 收件箱（固定交换位）
WORK_DIR = os.environ.get("STATEBOARD_WORK") or os.path.join(HERE, "_stateboard_work")  # 双机协作：领取表 + 结果账本
CLAIM_FILE = os.path.join(WORK_DIR, "claims.json")
LEDGER_FILE = os.path.join(WORK_DIR, "ledger.jsonl")
ALL_HOSTS = ["http://100.120.69.20:8901", "http://100.111.227.107:8901"]
# 测试用：追加临时对端（逗号分隔），生产环境留空
ALL_HOSTS += [h.strip() for h in (os.environ.get("STATEBOARD_PEERS") or "").split(",") if h.strip()]
# 不用 COMPUTERNAME 猜自己：第二台实际叫 WL‘S-COMPUTER（带弯引号），靠 /api 的 host 实时判断最稳
SELF_NAME = os.environ.get("COMPUTERNAME", "").upper()
_NO_PROXY = build_opener(ProxyHandler({}))  # 局域网直连，绕开会话里失效的 HTTP_PROXY
# sukebei 实际只有约 1000 页真实内容；1000 页之后无论 p= 多少都返回同一批种子。
# 旧值 39962 是早期按站点声明页数写死的，导致爬虫空转上万页、看板永远卡在 35%。
LAST_PAGE = 1000

# ---- 鉴权（2026-12-24 加）：Tailscale 网段/本机回环免 token（手机、对端 wls 从隧道来）；
#      其它来源（局域网 192.168.x / 公网）必须带 ?t=<token> 或 X-Token；token 存 _token.txt ----
TOKEN_FILE = os.path.join(HERE, "_token.txt")
_TS_NET = ipaddress.ip_network("100.64.0.0/10")

def _load_token():
    t = ""
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            t = f.read().strip()
    except Exception:
        pass
    if not t:
        t = secrets.token_hex(16)
        try:
            with open(TOKEN_FILE, "w", encoding="utf-8") as f:
                f.write(t + "\n")
        except Exception:
            pass
    return t

AUTH_TOKEN = _load_token()

def _is_tailnet(ip):
    try:
        a = ipaddress.ip_address(str(ip).split("%")[0])
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        return a.is_loopback or a in _TS_NET
    except Exception:
        return False

# TG 漫画 PDF 下载进度（只读扫描）
TG_MANGA_DIR = r"D:\TG-Tools\Downloads\manga"
TG_LOG = r"D:\TG-Tools\dl-pdf.log"

_hist = []
_cache = {"mtime": None, "data": None}
_lock = threading.Lock()

# ---------------- 手工推送状态 ----------------

def load_board():
    try:
        with open(BOARD_FILE, encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("tasks", {})
        d.setdefault("events", [])
        d.setdefault("links", [])
        return d
    except Exception:
        return {"tasks": {}, "events": [], "links": []}

def save_board(d):
    # 限流：历史事件最多 300 条，任务最多 100 个
    d["events"] = d.get("events", [])[-300:]
    if len(d.get("tasks", {})) > 100:
        keep = sorted(d["tasks"].items(), key=lambda kv: -(kv[1].get("ts") or 0))[:100]
        d["tasks"] = dict(keep)
    tmp = BOARD_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, BOARD_FILE)

def do_push(params):
    """params: dict from POST body (JSON) or query. 返回 (ok, msg)。"""
    task = str(params.get("task") or "").strip()
    if not task:
        return False, "缺 task"
    typ = str(params.get("type") or "text").strip().lower()
    if typ not in ("progress", "done", "error", "text", "link", "file"):
        typ = "text"
    ts = time.time()
    rec = {
        "type": typ,
        "ts": ts,
        "time": time.strftime("%H:%M:%S"),
        "host": str(params.get("host") or os.environ.get("COMPUTERNAME") or "pc"),
    }
    for k in ("pct", "note", "text", "url"):
        v = params.get(k)
        if v is not None and str(v).strip():
            rec[k] = str(v).strip()
    if typ == "progress":
        try:
            rec["pct"] = max(0, min(100, float(rec.get("pct", 0))))
        except Exception:
            rec["pct"] = 0

    # 文件快传：脚本给本地路径，复制到落地目录，暴露 /f?k=hash 供手机下载
    fp = str(params.get("file") or "").strip()
    if typ == "file" and fp and os.path.isfile(fp):
        try:
            os.makedirs(FILE_DIR, exist_ok=True)
            data = open(fp, "rb").read()
            key = hashlib.md5((fp + str(ts)).encode()).hexdigest()[:12]
            ext = os.path.splitext(fp)[1]
            dst = os.path.join(FILE_DIR, key + ext)
            with open(dst, "wb") as f:
                f.write(data)
            rec["filekey"] = key
            rec["fname"] = os.path.basename(fp)
            rec["fsize"] = len(data)
        except Exception as e:
            rec["note"] = "文件复制失败:" + str(e)[:40]

    with _lock:
        d = load_board()
        old = d["tasks"].get(task, {})
        # 进度类保留 note；done/error 覆盖状态
        d["tasks"][task] = rec
        ev = {"task": task, "type": typ, "ts": ts, "time": rec["time"], "host": rec["host"]}
        for k in ("note", "text", "url", "pct", "fname", "filekey", "fsize"):
            if k in rec:
                ev[k] = rec[k]
        d["events"].append(ev)
        # link 类型顺带进书签
        if typ == "link" and rec.get("url"):
            links = d["links"]
            if not any(x.get("url") == rec["url"] for x in links):
                links.append({"title": rec.get("note") or task, "url": rec["url"]})
            d["links"] = links[-30:]
        save_board(d)
    return True, "ok"

def mirror_upload(name, data):
    """把上传同步给另一台电脑，两台收件箱都有；用 /api 的 host 跳过自己，对方不回头镜像。"""
    for h in ALL_HOSTS:
        try:
            info = json.loads(_NO_PROXY.open(h + "/api", timeout=2).read().decode("utf-8"))
            if str(info.get("host", "")).upper() == SELF_NAME:
                continue  # 是自己，跳过，避免给自己再存一份
        except Exception:
            pass  # 对方关机/超时，下面照常尝试上传，失败也不影响本机
        try:
            url = h + "/upload?name=" + quote(name) + "&peer=1&notice=0"
            req = Request(url, data=data,
                          headers={"Content-Type": "application/octet-stream"})
            _NO_PROXY.open(req, timeout=4).close()
        except Exception:
            pass  # 对方关机就跳过，不影响本机收件


def do_upload(name, data, mirror=True, notice=True):
    """手机浏览器/App 上传文件 → 落到本机固定收件箱，并推一张确认卡。"""
    raw = str(name or "").replace("\\", "/").split("/")[-1]
    raw = "".join(ch for ch in raw if ch.isprintable() and ch not in ':*?"<>|').strip()
    raw = raw[:180] or "upload.bin"
    os.makedirs(INBOX_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = os.path.join(INBOX_DIR, stamp + "_" + raw)
    with open(dst, "wb") as f:
        f.write(data)
    if notice:
        do_push({
            "task": "手机→电脑",
            "type": "file",
            "file": dst,
            "note": raw + " · 已存到 " + dst,
        })
    if mirror:
        mirror_upload(raw, data)
    return True, dst

# ---------------- 双机协作层：领活 / 账本 / 镜像 ----------------
#
# 设计口径（用户要求「数据要互通，别两台干同一批活」）：
#   · claims.json 记「这个番号谁领了、领到什么时候、干完没有」，靠租约防死锁：
#     租约内别人拿不走；机器崩了租约到期自动回收，不会永久卡住。
#   · ledger.jsonl 是 append-only 结果账本，一行一个番号的全部 hash，
#     按 (task,code,host) 幂等 —— 同一台重复交、镜像回来都不会写第二遍。
#   · 交活即镜像对端，对方账本立刻有这份数据；/work/ledger 可随时拉增量补漏。
#   · 账本只记事实，不判断「新不新」；新旧由导出时跟主库比对。

_work_lock = threading.Lock()
_ledger_keys = None
_peers_cache = {"ts": 0, "hosts": []}


def _wk():
    os.makedirs(WORK_DIR, exist_ok=True)


def load_claims():
    try:
        with open(CLAIM_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_claims(d):
    _wk()
    tmp = CLAIM_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, CLAIM_FILE)


def _seen_keys():
    """账本去重键 (task, code, host)，首次调用时从文件载入。"""
    global _ledger_keys
    if _ledger_keys is None:
        s = set()
        try:
            with open(LEDGER_FILE, encoding="utf-8") as f:
                for ln in f:
                    try:
                        o = json.loads(ln)
                        s.add((str(o.get("t")), str(o.get("c")), str(o.get("o"))))
                    except Exception:
                        pass
        except Exception:
            pass
        _ledger_keys = s
    return _ledger_keys


def ledger_append(lines):
    """追加，返回真正新增的条数。幂等：重复交活不写第二遍。"""
    keys = _seen_keys()
    fresh = []
    for o in lines or []:
        if not isinstance(o, dict):
            continue
        k = (str(o.get("t")), str(o.get("c")), str(o.get("o")))
        if k in keys:
            continue
        keys.add(k)
        fresh.append(o)
    if not fresh:
        return 0
    _wk()
    with open(LEDGER_FILE, "a", encoding="utf-8") as f:
        for o in fresh:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    return len(fresh)


def work_claim(task, codes, host, ttl=1800):
    """原子领取。返回 (granted, taken)。taken 里的条目带对方的进度，方便显示。"""
    now = time.time()
    ttl = max(60, min(86400, float(ttl or 1800)))
    with _work_lock:
        d = load_claims()
        m = d.setdefault(task, {})
        granted, taken = [], []
        for c in codes:
            c = str(c)
            r = m.get(c)
            if r is None:
                free = True
            elif r.get("s") in ("done", "miss"):
                free = False                      # 已经有结果，别再查一遍
            elif r.get("o") == host:
                free = True                       # 自己的活，续租
            else:
                free = now - float(r.get("t") or 0) > ttl   # 别人租约过期才收回
            if free:
                m[c] = {"o": host, "t": now, "s": "doing", "n": 0}
                granted.append(c)
            else:
                taken.append({"c": c, "o": r.get("o"), "s": r.get("s"), "n": r.get("n", 0)})
        save_claims(d)
    return granted, taken


def work_report(task, code, hs, st, host, mirror=True):
    hs = [str(h).lower() for h in (hs or [])]
    now = time.time()
    rec = {"t": str(task), "c": str(code), "o": str(host), "ts": round(now, 3),
           "st": "ok" if str(st) == "ok" else "miss", "n": len(hs), "hs": hs}
    added = ledger_append([rec])
    with _work_lock:
        d = load_claims()
        d.setdefault(task, {})[str(code)] = {
            "o": host, "t": now, "n": len(hs),
            "s": "done" if rec["st"] == "ok" else "miss"}
        save_claims(d)
    if mirror:
        _mirror_work([rec])
    return added


def peers():
    """对端地址（跳过自己）。缓存 30 秒，别每次交活都等网络。"""
    now = time.time()
    if now - _peers_cache["ts"] < 30:
        return _peers_cache["hosts"]
    out = []
    for h in ALL_HOSTS:
        try:
            info = json.loads(_NO_PROXY.open(h + "/api", timeout=1.5).read().decode("utf-8"))
            if str(info.get("host", "")).upper() == SELF_NAME.upper():
                continue
        except Exception:
            pass
        out.append(h)
    _peers_cache["ts"], _peers_cache["hosts"] = now, out
    return out


def _mirror_work(lines):
    if not lines:
        return 0
    body = json.dumps({"lines": lines}, ensure_ascii=False).encode("utf-8")
    ok = 0
    for h in peers():
        try:
            req = Request(h + "/work/ledger", data=body,
                          headers={"Content-Type": "application/json"})
            _NO_PROXY.open(req, timeout=4).close()
            ok += 1
        except Exception:
            pass
    return ok


def work_ledger(since=0.0, task=None):
    out = []
    try:
        with open(LEDGER_FILE, encoding="utf-8") as f:
            for ln in f:
                try:
                    o = json.loads(ln)
                except Exception:
                    continue
                if float(o.get("ts") or 0) <= float(since or 0):
                    continue
                if task and o.get("t") != task:
                    continue
                out.append(o)
    except Exception:
        pass
    return out


def _affinity(code, a, b):
    """两台同时举手争同一个番号时，按番号哈希决定归谁：
       两台用同一套算法，算出同一个赢家，所以最终结论一致；
       对半开，不会出现「一台全拿走、另一台空转」。"""
    pair = sorted([str(a), str(b)])
    n = binascii.crc32(str(code).strip().upper().encode("utf-8")) & 0xffffffff
    return pair[n % 2]


def _merge_claims_into(dst, src):
    """把对端的领取表并进本地。规则必须两侧完全一致，才能收敛到同一结论：
      1) 已有结果(done/miss)的记录不动；
      2) 一方有结果、一方还在做 → 有结果的赢；
      3) 都在做 → 按番号哈希分（_affinity），保证两人算同一个赢家。
    """
    added = 0
    for task, m in (src or {}).items():
        if not isinstance(m, dict):
            continue
        dm = dst.setdefault(task, {})
        for c, r in m.items():
            if not isinstance(r, dict):
                continue
            old = dm.get(c)
            if old is None:
                dm[c] = r
                added += 1
                continue
            if old.get("s") in ("done", "miss"):
                continue
            if r.get("s") in ("done", "miss"):
                dm[c] = r
                added += 1
                continue
            if str(r.get("o")) == str(old.get("o")):
                continue
            if _affinity(c, old.get("o"), r.get("o")) == str(r.get("o")):
                dm[c] = r
                added += 1
    return added


def work_merge_claims(src):
    with _work_lock:
        d = load_claims()
        n = _merge_claims_into(d, src)
        save_claims(d)
    return n


def work_stats():
    d = load_claims()
    tasks = {}
    for task, m in d.items():
        by = collections.Counter(r.get("o") or "?" for r in m.values())
        st = collections.Counter(r.get("s") or "?" for r in m.values())
        tasks[task] = {
            "codes": len(m),
            "by_host": dict(by),
            "state": dict(st),
            "hits": sum(1 for r in m.values() if r.get("n")),
            "mag": sum(int(r.get("n") or 0) for r in m.values()),
        }
    return {"host": os.environ.get("COMPUTERNAME", "pc"), "ts": time.time(),
            "tasks": tasks, "ledger_lines": sum(1 for _ in open(LEDGER_FILE, encoding="utf-8")) if os.path.isfile(LEDGER_FILE) else 0}


def work_reset(task):
    with _work_lock:
        d = load_claims()
        n = len(d.get(task) or {})
        d.pop(task, None)
        save_claims(d)
    return n


def work_release(task, codes, host):
    """交还租约：领了但没干活（比如网络挂了），让对端能立刻接手。
    只删自己名下、还在 doing 的记录，别人的和已完成的不动。"""
    with _work_lock:
        d = load_claims()
        m = d.get(task) or {}
        n = 0
        for c in codes or []:
            c = str(c)
            r = m.get(c)
            if r and r.get("o") == host and r.get("s") == "doing":
                del m[c]
                n += 1
        save_claims(d)
    return n


# ---------------- 内置数据源（原有看板能力） ----------------

def read_progress():
    try:
        return json.load(open(PROG, encoding="utf-8"))
    except Exception:
        return {"last_page": 0, "titles": 0, "hits": 0, "by_code": {}}

def read_db():
    try:
        c = sqlite3.connect(DB)
        ok_codes, ok_items = c.execute(
            "select count(*),sum(n) from magnets where status='ok' and n>0").fetchone()
        rows = dict(c.execute("select status,count(*) from magnets group by status").fetchall())
        c.close()
        return {"ok_codes": ok_codes or 0, "ok_items": ok_items or 0,
                "miss": rows.get("miss", 0), "err": rows.get("err", 0),
                "checked": sum(rows.values())}
    except Exception:
        return {"ok_codes": 0, "ok_items": 0, "miss": 0, "err": 0, "checked": 0}

def read_tg_manga():
    res = {"total": 0, "done": 0, "pct": 0.0, "size": 0.0,
           "noPdf": 0, "failed": 0, "running": False, "freshness": 9999,
           "latest": "", "series": 0}
    try:
        log = ""
        try:
            with open(TG_LOG, encoding="utf-8", errors="replace") as f:
                log = f.read()
        except Exception:
            pass
        m = re.search(r"MANGA pdf jobs=(\d+)", log)
        res["total"] = int(m.group(1)) if m else 0
        res["noPdf"] = log.count("\nNO_PDF") + (1 if log.startswith("NO_PDF") else 0)
        res["failed"] = log.count("\nFAIL") + log.count("\nINCOMPLETE")
        oks = [l for l in log.splitlines() if l.startswith("OK ")]
        res["latest"] = oks[-1][3:] if oks else ""
        try:
            res["freshness"] = round(time.time() - os.path.getmtime(TG_LOG), 0)
            res["running"] = res["freshness"] < 180
        except Exception:
            pass
        done, size, dirs = 0, 0, set()
        if os.path.isdir(TG_MANGA_DIR):
            for root, _, files in os.walk(TG_MANGA_DIR):
                for fn in files:
                    if not fn.lower().endswith(".pdf"):
                        continue
                    fp = os.path.join(root, fn)
                    try:
                        sz = os.path.getsize(fp)
                        size += sz
                        with open(fp, "rb") as fh:
                            fh.seek(max(0, sz - 1024))
                            if b"%%EOF" in fh.read():
                                done += 1
                                dirs.add(root)
                    except Exception:
                        pass
        res["done"] = done
        res["series"] = len(dirs)
        res["size"] = round(size / 1024 / 1024 / 1024, 2)
        if res["total"]:
            res["pct"] = round(done / res["total"] * 100, 1)
    except Exception:
        pass
    return res

def proc_info():
    try:
        age = time.time() - os.path.getmtime(PROG)
    except Exception:
        age = 9999
    return age < 300, age

_peer_api_cache = {"ts": 0, "data": []}


def peer_boards(ttl=6):
    """代拉另一台的状态，让「打开任一台的墙都能看到两台」。

    浏览器的同源策略会拦掉 页面A → 机器B 的 fetch（除非 B 也发 CORS 头，
    而 B 上跑的还是旧版 stateboard）。所以由服务端代拉一次，前端只管画。
    缓存 6 秒：页面 3 秒刷一次，不能每刷都去打对端。

    防递归：请求对端时带 ?nopeer=1，对端就不会再往下拉一层。
    """
    now = time.time()
    if now - _peer_api_cache["ts"] < ttl:
        return _peer_api_cache["data"]
    out = []
    for h in ALL_HOSTS:
        try:
            raw = _NO_PROXY.open(h + "/api?nopeer=1", timeout=2).read().decode("utf-8")
            info = json.loads(raw)
            hn = str(info.get("host") or "").upper()
            if hn == SELF_NAME.upper():
                continue  # 这是自己，跳过
            b = info.get("board") or {}
            out.append({"url": h, "host": info.get("host") or h,
                        "tasks": b.get("tasks") or {},
                        "events": b.get("events") or [],
                        "online": True})
        except Exception:
            out.append({"url": h, "host": h, "tasks": {}, "events": [],
                        "online": False})
    _peer_api_cache["ts"], _peer_api_cache["data"] = now, out
    return out


def snapshot(light=False):
    now = time.time()
    try:
        mtime = os.path.getmtime(PROG)
    except Exception:
        mtime = 0
    if _cache["data"] is not None and _cache["mtime"] == mtime:
        d = dict(_cache["data"])
    else:
        p = read_progress()
        by_code = p.get("by_code", {})
        top = sorted(by_code.items(), key=lambda kv: -len(kv[1]))[:8]
        d = {
            "page": p.get("last_page", 0), "last_page": LAST_PAGE,
            "pct": round(p.get("last_page", 0) / LAST_PAGE * 100, 2),
            "titles": p.get("titles", 0), "hits": p.get("hits", 0),
            "codes": len(by_code), "db": read_db(),
            "top": [{"code": k, "n": len(v)} for k, v in top],
        }
        _cache["mtime"] = mtime
        _cache["data"] = d
    page = d["page"]
    _hist.append((now, page))
    while _hist and now - _hist[0][0] > 300:
        _hist.pop(0)
    speed = 0.0
    if len(_hist) >= 2:
        t0, pg0 = _hist[0]
        dt = now - t0
        if dt > 0 and page > pg0:
            speed = (page - pg0) / dt * 60
    alive, freshness = proc_info()
    remain = max(0, LAST_PAGE - page)
    if speed > 0.1:
        em = remain / speed
        eta = ("%d 小时 %d 分" % (int(em // 60), int(em % 60))) if em >= 60 else "%d 分钟" % int(em)
    else:
        eta = "—"
    d["speed"] = round(speed, 1)
    d["eta"] = eta
    d["alive"] = alive
    d["freshness"] = round(freshness, 0)
    d["tg"] = read_tg_manga()
    d["ts"] = time.strftime("%H:%M:%S")

    # 通用状态墙：内置数据源 + 手工推送
    board = load_board()
    tasks = dict(board["tasks"])
    # 把内置数据源也变成任务卡（名字固定，前端可识别）
    if alive:  # 停了就不再推卡片（前端也会过滤 alive=false）
        tasks["磁力全站爬取"] = {
            "type": "progress", "pct": d["pct"], "ts": now,
            "time": d["ts"], "host": os.environ.get("COMPUTERNAME", "pc"),
            "note": "第 %d/%d 页 · %d 条" % (page, LAST_PAGE, d["hits"]),
            "builtin": True, "alive": True,
        }
    tg = d["tg"]
    if tg["total"] and tg["running"]:  # 下载停了就不显示
        tasks["TG漫画下载"] = {
            "type": "progress", "pct": tg["pct"], "ts": now, "time": d["ts"],
            "host": os.environ.get("COMPUTERNAME", "pc"),
            "note": "%d/%d 部 · %.2f GB" % (tg["done"], tg["total"], tg["size"]),
            "builtin": True, "alive": True,
        }
    # 过滤“已停止”的任务卡：内置卡 alive=False 不发，手工卡 note 含停止语义的不发
    def _stopped(rec):
        if rec.get("alive") is False:
            return True
        if rec.get("type") == "done":
            note = str(rec.get("note") or "")
            if any(w in note for w in ("已停止", "已停", "停止", "已手动停", "手动停止")):
                return True
        return False
    tasks = {k: v for k, v in tasks.items() if not _stopped(v)}
    d["board"] = {"tasks": tasks, "events": list(reversed(board["events"]))[-60:],
                  "links": board["links"]}
    d["host"] = os.environ.get("COMPUTERNAME", "pc")
    d["inbox"] = INBOX_DIR
    # 另一台的状态（服务端代拉，绕开浏览器同源限制）；light 时跳过，防递归
    d["peers"] = [] if light else peer_boards()
    return d

def load_html():
    try:
        with open(DASH_HTML, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return "<h1 style='color:#fff;font:16px sans-serif;padding:30px'>看板文件丢失</h1>"

def ui_ver():
    try:
        return int(os.path.getmtime(DASH_HTML))
    except Exception:
        return 0

class H(BaseHTTPRequestHandler):
    def _authed(self, qs):
        """本机回环 / Tailscale 100.64/10 直接放行；其它来源要 token（?t= / X-Token / cookie sbt）。"""
        if _is_tailnet(self.client_address[0]):
            return True
        tv = qs.get("t") or ""
        if isinstance(tv, (list, tuple)):      # do_GET 传的是扁平 dict，兼容两种
            tv = tv[0] if tv else ""
        t = tv or self.headers.get("X-Token", "")
        if not t:
            m = re.search(r"(?:^|;\s*)sbt=([0-9a-fA-F]+)", self.headers.get("Cookie", "") or "")
            if m:
                t = m.group(1)
        ok = bool(AUTH_TOKEN) and t == AUTH_TOKEN
        if ok and tv == AUTH_TOKEN:
            # 带 token 打开过看板就种 cookie，页面里的 fetch('/api') 自动带上
            self._set_cookie = "sbt=%s; Path=/; Max-Age=2592000; SameSite=Lax" % AUTH_TOKEN
        return ok

    def _deny(self):
        print("[deny] %s from=%s %s" % (time.strftime("%H:%M:%S"), self.client_address[0], self.path), flush=True)
        body = json.dumps({"ok": False, "error": "need token: 仅 Tailscale 内网免验证，其它来源带 ?t= 或 X-Token"},
                          ensure_ascii=False).encode("utf-8")
        self._send(body, "application/json; charset=utf-8", 401)

    def _send(self, body, ctype, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if getattr(self, "_set_cookie", None):
            self.send_header("Set-Cookie", self._set_cookie)
            self._set_cookie = None
        # 允许「打开 A 电脑的墙、JS 去拉 B 电脑的 /api」——
        # 否则浏览器按同源策略拦掉，每台墙只能看到自己。
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Token")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_OPTIONS(self):
        # 预检请求：POST 带 application/json 时浏览器会先问一次
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Token")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        u = urlparse(self.path)
        path = u.path
        qs0 = {k: v[0] for k, v in parse_qs(u.query).items()}
        if not self._authed(qs0):
            self._deny()
            return
        if path not in ("/push", "/upload", "/work/claim", "/work/report",
                        "/work/ledger", "/work/claims", "/work/reset", "/work/release"):
            self._send(b'{"ok":false,"msg":"no such endpoint"}',
                       "application/json; charset=utf-8", 404)
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            if path.startswith("/work/"):
                qs = {k: v[0] for k, v in parse_qs(u.query).items()}
                params = {}
                if raw:
                    try:
                        params = json.loads(raw.decode("utf-8"))
                    except Exception:
                        params = {k: v[0] for k, v in parse_qs(raw.decode("utf-8")).items()}
                if path == "/work/claim":
                    host = str(params.get("host") or qs.get("host") or
                               os.environ.get("COMPUTERNAME", "pc"))
                    g, t = work_claim(str(params.get("task") or "default"),
                                      params.get("codes") or [], host,
                                      params.get("ttl") or 1800)
                    body = {"ok": True, "granted": g, "taken": t, "host": host,
                            "n": len(g)}
                elif path == "/work/report":
                    host = str(params.get("host") or qs.get("host") or
                               os.environ.get("COMPUTERNAME", "pc"))
                    peer = str(params.get("peer") or qs.get("peer") or "") == "1"
                    added = work_report(str(params.get("task") or "default"),
                                        params.get("code"), params.get("hs") or [],
                                        params.get("st") or "ok", host,
                                        mirror=not peer)
                    body = {"ok": True, "added": added}
                elif path == "/work/ledger":
                    body = {"ok": True, "added": ledger_append(params.get("lines") or [])}
                elif path == "/work/claims":
                    task = params.get("task")
                    n = work_merge_claims(params.get("claims") or {})
                    d = load_claims()
                    if task:
                        d = {task: d.get(task) or {}}
                    body = {"ok": True, "merged": n,
                            "claims": d, "ts": time.time()}
                elif path == "/work/reset":
                    body = {"ok": True, "dropped": work_reset(str(params.get("task") or "default"))}
                else:  # /work/release
                    host = str(params.get("host") or qs.get("host") or
                               os.environ.get("COMPUTERNAME", "pc"))
                    body = {"ok": True, "released": work_release(
                        str(params.get("task") or "default"),
                        params.get("codes") or [], host)}
                self._send(json.dumps(body, ensure_ascii=False).encode("utf-8"),
                           "application/json; charset=utf-8")
                return
            if path == "/upload":
                qs = parse_qs(u.query)
                name = qs.get("name", [""])[0]
                peer = qs.get("peer", ["0"])[0] == "1"
                notice = qs.get("notice", ["1"])[0] != "0"
                ok, msg = do_upload(name, raw, mirror=not peer, notice=notice)
            else:
                ct = self.headers.get("Content-Type", "")
                if "application/json" in ct:
                    params = json.loads(raw.decode("utf-8"))
                else:
                    params = {k: v[0] for k, v in parse_qs(raw.decode("utf-8")).items()}
                ok, msg = do_push(params)
            body = {"ok": ok, "msg": msg}
            if path == "/upload" and ok:
                body["path"] = msg
            self._send(json.dumps(body, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")
        except Exception as e:
            self._send(json.dumps({"ok": False, "msg": str(e)[:80]}, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

    def do_GET(self):
        u = urlparse(self.path)
        path = u.path
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        if not self._authed(qs):
            self._deny()
            return
        if path.startswith("/api") or path == "/pull":
            light = bool(qs.get("nopeer"))
            body = json.dumps(snapshot(light=light), ensure_ascii=False).encode("utf-8")
            self._send(body, "application/json; charset=utf-8")
        elif path in ("/ui.json", "/dashver.json"):
            body = json.dumps({"ok": True, "ver": ui_ver(),
                               "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                              ensure_ascii=False).encode("utf-8")
            self._send(body, "application/json; charset=utf-8")
        elif path == "/work/stats":
            body = json.dumps(work_stats(), ensure_ascii=False).encode("utf-8")
            self._send(body, "application/json; charset=utf-8")
        elif path == "/work/claims":
            d = load_claims()
            task = qs.get("task")
            if task:
                d = {task: d.get(task) or {}}
            self._send(json.dumps({"ok": True, "claims": d, "ts": time.time()},
                                  ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")
        elif path == "/work/ledger":
            try:
                since = float(qs.get("since") or 0)
            except Exception:
                since = 0.0
            lines = work_ledger(since, qs.get("task") or None)
            self._send(json.dumps({"ok": True, "lines": lines, "n": len(lines)},
                                  ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")
        elif path == "/f":
            key = qs.get("k", "")
            found = None
            if re.match(r"^[0-9a-f]{12}$", key) and os.path.isdir(FILE_DIR):
                for fn in os.listdir(FILE_DIR):
                    if fn.startswith(key):
                        found = os.path.join(FILE_DIR, fn)
                        break
            if not found:
                self._send(b"not found", "text/plain; charset=utf-8", 404)
                return
            data = open(found, "rb").read()
            self._send(data, "application/octet-stream")
        else:
            self._send(load_html().encode("utf-8"), "text/html; charset=utf-8")

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    PORT = int(os.environ.get("STATEBOARD_PORT") or 8901)
    print("stateboard 已启动 0.0.0.0:%d" % PORT)
    print("  鉴权: 本机回环 + Tailscale(100.64/10) 免 token；局域网/其它来源须 ?t= 或 X-Token（token 见 %s）" % TOKEN_FILE)
    print("  推状态: curl -X POST http://127.0.0.1:%d/push -d '{\"task\":\"测试\",\"type\":\"progress\",\"pct\":50}'" % PORT)
    print("  看板: http://127.0.0.1:%d/" % PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
