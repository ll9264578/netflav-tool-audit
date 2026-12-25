# -*- coding: utf-8 -*-
"""进度看板：浏览器打开 http://127.0.0.1:8901 实时看全站爬虫 + 磁力库进度。
只读，不改任何数据。端口 8901，独立于 hub(8899)。"""
import os, json, time, sqlite3, subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PROG = os.path.join(HERE, "_fulltorrents_progress.json")
DB   = os.path.join(HERE, "magnet.sqlite")
DASH_HTML = os.path.join(HERE, "dash", "index.html")   # 热更新：改这个文件手机重开即生效
LAST_PAGE = 39962

# TG 漫画 PDF 下载进度（只读扫描，不改数据）
TG_MANGA_DIR = r"D:\TG-Tools\Downloads\manga"
TG_LOG = r"D:\TG-Tools\dl-pdf.log"

# 采样窗口：记录最近几次 (时间戳, last_page)，用于算实时速度
_hist = []
# 快照缓存：进度文件 16.9MB，手机每 3 秒拉一次太重。
# 文件 mtime 没变就复用上次的解析/排序结果，只刷新实时字段。
_cache = {"mtime": None, "data": None}

def read_progress():
    try:
        p = json.load(open(PROG, encoding="utf-8"))
    except Exception:
        p = {"last_page": 0, "titles": 0, "hits": 0, "by_code": {}}
    return p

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
    """扫描 TG 漫画 PDF 下载进度：完成数按带 %%EOF 的完整 PDF 计，
    在跑与否按日志新鲜度判断。只读，不碰 hub/8899 的数据。"""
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
        m = __import__("re").search(r"MANGA pdf jobs=(\d+)", log)
        res["total"] = int(m.group(1)) if m else 0
        res["noPdf"] = log.count("\nNO_PDF") + (1 if log.startswith("NO_PDF") else 0)
        res["failed"] = (log.count("\nFAIL") + log.count("\nINCOMPLETE"))
        oks = [l for l in log.splitlines() if l.startswith("OK ")]
        res["latest"] = oks[-1][3:] if oks else ""
        try:
            res["freshness"] = round(time.time() - os.path.getmtime(TG_LOG), 0)
            res["running"] = res["freshness"] < 180
        except Exception:
            pass
        done, size = 0, 0
        dirs = set()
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
    """用进度文件新鲜度判断爬虫是否活着：5 分钟内有落盘就算在跑。
    （wmic 在这台机器上不可用，不能作为判据；进度文件每 100 页落盘一次，
     慢的时候一批要 3 分钟，2 分钟阈值会误报"停了"，故放宽到 5 分钟。）"""
    try:
        age = time.time() - os.path.getmtime(PROG)
    except Exception:
        age = 9999
    alive = age < 300
    return alive, age

def snapshot():
    now = time.time()
    try:
        mtime = os.path.getmtime(PROG)
    except Exception:
        mtime = 0

    # 进度文件没变 → 复用缓存的"重"数据（解析+排序），只更新实时字段
    if _cache["data"] is not None and _cache["mtime"] == mtime:
        d = dict(_cache["data"])
    else:
        p = read_progress()
        by_code = p.get("by_code", {})
        top = sorted(by_code.items(), key=lambda kv: -len(kv[1]))[:8]
        d = {
            "page": p.get("last_page", 0),
            "last_page": LAST_PAGE,
            "pct": round(p.get("last_page", 0) / LAST_PAGE * 100, 2),
            "titles": p.get("titles", 0),
            "hits": p.get("hits", 0),
            "codes": len(by_code),
            "db": read_db(),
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
            speed = (page - pg0) / dt * 60  # 页/分

    alive, freshness = proc_info()
    remain_pages = max(0, LAST_PAGE - page)
    if speed > 0.1:
        eta_min = remain_pages / speed
        eta = ("%d 小时 %d 分" % (int(eta_min // 60), int(eta_min % 60))
               if eta_min >= 60 else "%d 分钟" % int(eta_min))
    else:
        eta = "—（进度未增长）"

    d["speed"] = round(speed, 1)
    d["eta"] = eta
    d["alive"] = alive
    d["freshness"] = round(freshness, 0)
    d["tg"] = read_tg_manga()
    d["ts"] = time.strftime("%H:%M:%S")
    return d


def load_html():
    """每次现读：改 dash/index.html 不用重启服务，手机重开 App 即拿到新版。"""
    try:
        with open(DASH_HTML, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return "<h1 style='color:#fff;font:16px sans-serif;padding:30px'>看板页面文件丢失：dash/index.html</h1>"

def ui_ver():
    try:
        return int(os.path.getmtime(DASH_HTML))
    except Exception:
        return 0

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path.startswith("/api"):
            body = json.dumps(snapshot(), ensure_ascii=False).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        elif path in ("/ui.json", "/dashver.json"):
            # App 启动探测：拿到 ver>0 就走在线看板，否则回退内置页
            body = json.dumps({"ok": True, "ver": ui_ver(),
                               "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                              ensure_ascii=False).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        else:
            # / 、/ui/ 、/ui/?v=xxx 都返回同一份热更新 HTML
            body = load_html().encode("utf-8")
            ctype = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass

if __name__ == "__main__":
    print("进度看板已启动 (0.0.0.0:8901，局域网可访问)")
    print("  电脑: http://127.0.0.1:8901")
    print("  手机: http://192.168.31.80:8901  (需与电脑同一WiFi，代理要关)")
    ThreadingHTTPServer(("0.0.0.0", 8901), H).serve_forever()
