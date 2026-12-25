# -*- coding: utf-8 -*-
"""双机协作客户端：领活 / 交活 / 拉对端数据 / 合并导出。

要解决的问题（用户原话）：数据要互通，别「你干了这个活、他也干了这个活」。

三条约定：
  1. 领活走 claim —— 同一批番号只会派给一台机器；租约到期（默认 30 分钟）
     才会被另一台收走，机器崩了不会永久占着。
  2. 交活走 report —— 结果同时进本机账本并镜像对端，对方立刻能用。
  3. 入库前 export —— 把两边账本合并、按归一码聚合、hash 去重，
     输出跟 _mags_tmp.json 同构的 d 结构，喂给现有构建脚本。

同一份文件两台机器通用，靠 COMPUTERNAME 和 /api 的 host 自己认身份。

CLI:
  python coord.py stats
  python coord.py claim  --task bt4g --file codes.json --out granted.json [--size 20]
  python coord.py report --task bt4g --code ABP-001 --st ok --hs <hash>,<hash>
  python coord.py pull   [--task bt4g]
  python coord.py export [--task bt4g] [--out xxx.json]
  python coord.py reset  --task bt4g

库用法:
  import coord
  for code in coord.claim("bt4g", batch):
      hs = crawl(code)
      coord.report("bt4g", code, hs, "ok" if hs else "miss")
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SELF = (os.environ.get("COMPUTERNAME") or "pc").upper()
LOCAL = "http://127.0.0.1:8901"
CANDIDATES = ["http://100.120.69.20:8901", "http://100.111.227.107:8901"]
# 测试用：COORD_HOSTS=http://127.0.0.1:8902 时改用指定地址
if os.environ.get("COORD_HOSTS"):
    CANDIDATES = [h.strip() for h in os.environ["COORD_HOSTS"].split(",") if h.strip()]
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def norm(x):
    """与 filter.js / make_builtin.py 逐字一致的归一规则。"""
    s = str(x or "").strip().upper()
    s = re.sub(r"[\s_\-]", "", s)
    if re.match(r"^\d{6,8}$", s):
        return "FC2" + s
    m = re.match(r"^(.*?[A-Z])(0*)(\d+)$", s)
    return m.group(1) + str(int(m.group(3))) if m else s


def get(url, path, timeout=4):
    with NO_PROXY.open(url.rstrip("/") + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def post(url, path, obj, timeout=8):
    req = urllib.request.Request(
        url.rstrip("/") + path,
        data=json.dumps(obj, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with NO_PROXY.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def detect():
    """返回 (本机板, 对端列表)。认不出自己就退回 127.0.0.1。"""
    me, peers = None, []
    for h in CANDIDATES:
        try:
            host = str(get(h, "/api", timeout=2).get("host") or "").upper()
        except Exception:
            continue
        if host == SELF:
            me = h
        else:
            peers.append(h)
    return me or LOCAL, peers


def _authority():
    """选一个能做裁判的板（带 /work 接口的）。
    优先本机；本机没起或版本太旧（404）就用对端。
    这样第二台即使没升级状态墙，只要这边有一台能跑就能正常分工。"""
    me, peers = detect()
    ok = []
    for h in [me] + peers:
        try:
            get(h, "/work/stats", timeout=2)
            ok.append(h)
        except Exception:
            pass
    if me in ok:
        return me, [h for h in ok if h != me]
    if ok:
        return ok[0], [h for h in ok if h != ok[0]]
    return None, []


# ---------------- 领活 ----------------

def claim(task, codes, ttl=1800):
    """给多少领多少，返回真正归我的那部分（跟对端对齐后确定的）。"""
    codes = [str(c) for c in codes if str(c).strip()]
    if not codes:
        return []
    board, others = _authority()
    if not board:
        return []          # 一台板都没起：宁可不干活，也不要两台各爬一遍
    try:
        r = post(board, "/work/claim",
                 {"task": task, "codes": codes, "host": SELF, "ttl": ttl})
    except Exception:
        return []
    granted = r.get("granted") or []
    if not granted or not others:
        return granted
    # 跟另一个板交换一次领取表，按同一套规则收敛
    try:
        cur = (get(board, "/work/claims?task=" + urllib.parse.quote(task))
               .get("claims") or {}).get(task) or {}
        mine = {task: {c: cur[c] for c in granted if c in cur}}
        for p in others:
            back = post(p, "/work/claims", {"task": task, "claims": mine}, timeout=6)
            if back.get("claims"):
                post(board, "/work/claims",
                     {"task": task, "claims": back["claims"]}, timeout=6)
        cur = (get(board, "/work/claims?task=" + urllib.parse.quote(task))
               .get("claims") or {}).get(task) or {}
        return [c for c in granted if (cur.get(c) or {}).get("o") == SELF]
    except Exception:
        return granted


def release(task, codes):
    """领了但不打算做了（网络挂了之类），把租约还回去，别占着。"""
    board, _ = _authority()
    if not board or not codes:
        return 0
    try:
        r = post(board, "/work/release",
                 {"task": task, "codes": [str(c) for c in codes], "host": SELF})
        return r.get("released") or 0
    except Exception:
        return 0


# ---------------- 交活 ----------------

def report(task, code, hs, st="ok"):
    """交一个番号的结果。会自动镜像对端（对端离线就只落本机，稍后 pull 补）。"""
    board, _ = _authority()
    if not board:
        return {"ok": False, "err": "no board"}
    try:
        return post(board, "/work/report",
                    {"task": task, "code": str(code),
                     "hs": [str(h) for h in (hs or [])], "st": st, "host": SELF})
    except Exception as e:
        return {"ok": False, "err": str(e)[:60]}


def pull(task=None):
    """把对端账本拉进本机，返回新增条数。"""
    board, others = _authority()
    if not board:
        return 0
    added = 0
    q = "/work/ledger" + (("?task=" + urllib.parse.quote(task)) if task else "")
    for p in others:
        try:
            lines = get(p, q, timeout=25).get("lines") or []
            if lines:
                added += post(board, "/work/ledger", {"lines": lines}, timeout=25).get("added") or 0
        except Exception:
            continue
    return added


# ---------------- 导出 ----------------

def export(task=None, out=None):
    """把账本合并成 {d:{code:[[hash,title,0,0],...]}}，与 _mags_tmp.json 同构。"""
    board, _ = _authority()
    if not board:
        raise RuntimeError("没有可用的状态墙（8901 没起），无法导出")
    out = out or os.path.join(HERE, "_coord_mags.json")
    q = "/work/ledger" + (("?task=" + urllib.parse.quote(task)) if task else "")
    lines = get(board, q, timeout=30).get("lines") or []
    d = {}
    for o in lines:
        c = norm(o.get("c"))
        if not c:
            continue
        arr = d.setdefault(c, [])
        seen = set(x[0] for x in arr if x)
        for h in o.get("hs") or []:
            h = str(h).lower()
            if len(h) < 32 or h in seen:
                continue
            arr.append([h, "", 0, 0])
            seen.add(h)
    res = {"d": d, "n": sum(len(v) for v in d.values()), "codes": len(d),
           "at": time.strftime("%Y-%m-%d %H:%M:%S"), "src": "coord-ledger"}
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
    return out, res["codes"], res["n"]


def stats():
    me, peers = detect()
    out = {"me": me, "host": SELF, "peers": {}}
    try:
        out["local"] = get(me, "/work/stats", timeout=6)
    except Exception as e:
        out["local"] = {"err": str(e)[:60]}
    for p in peers:
        try:
            out["peers"][p] = get(p, "/work/stats", timeout=6)
        except Exception as e:
            out["peers"][p] = {"err": str(e)[:60]}
    return out


def card(task, pct, note, typ="progress"):
    """往状态墙推一张卡（两台各自推，看板上按 host 分开显示）。"""
    me, _ = detect()
    try:
        return post(me, "/push", {"task": task, "type": typ, "pct": pct,
                                  "note": note, "host": SELF})
    except Exception:
        return {"ok": False}


# ---------------- CLI ----------------

def _arg(name, default=None):
    a = sys.argv
    if name in a:
        i = a.index(name)
        if i + 1 < len(a):
            return a[i + 1]
    return default


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "stats"
    task = _arg("--task")            # 不传 = 全部任务（pull/export 默认就是全部）
    if cmd == "stats":
        print(json.dumps(stats(), ensure_ascii=False, indent=1))
    elif cmd == "claim":
        task = task or "bt4g-magnet"
        codes = json.load(open(_arg("--file"), encoding="utf-8"))
        size = int(_arg("--size", "0") or 0)
        picked = codes[:size] if size else codes
        g = claim(task, picked)
        if _arg("--out"):
            json.dump(g, open(_arg("--out"), "w", encoding="utf-8"), ensure_ascii=False)
        print(json.dumps({"task": task, "asked": len(picked), "granted": len(g),
                          "first": g[:5]}, ensure_ascii=False))
    elif cmd == "report":
        task = task or "bt4g-magnet"
        hs = [x for x in (_arg("--hs", "") or "").split(",") if x]
        print(json.dumps(report(task, _arg("--code"), hs, _arg("--st", "ok")),
                         ensure_ascii=False))
    elif cmd == "pull":
        print(json.dumps({"pulled": pull(task)}, ensure_ascii=False))
    elif cmd == "export":
        out, codes, n = export(task, _arg("--out"))
        print(json.dumps({"out": out, "codes": codes, "mags": n}, ensure_ascii=False))
    elif cmd == "reset":
        me, _ = detect()
        print(post(me, "/work/reset", {"task": task or "bt4g-magnet"}))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
