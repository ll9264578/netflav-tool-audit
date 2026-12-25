# -*- coding: utf-8 -*-
"""Phase B：补官网作品的演员 / 题材（每部 1 次详情页请求）

为什么值得单独跑：归档页只给番号+标题+封面+发售日，没有演员和题材。
没有演员，「按演员筛」就永远只能命中老离线库那 1,800 条 —— 2 万条大库筛不出人，
等于白扩。详情页里女優/ジャンル 都是锚文本，一页能同时拿到两样。

产物：
  official_meta.json         {归一番号: {"a": [演员...], "g": [题材...]}}
  official_meta_state.json   已完成番号（断点续抓）

绝不触碰 codes.json / official_dump.json。
"""
import re, os, sys, json, gzip, time, argparse, threading, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import offline_io as IO       # offline.js 三代格式统一解析（别再各写一份）
DUMP = os.path.join(HERE, "official_dump.json")
META = os.path.join(HERE, "official_meta.json")
STATE = os.path.join(HERE, "official_meta_state.json")
PROXY = "http://127.0.0.1:7897"

HOST = {
    "S1": "s1s1s1.com", "Madonna": "www.madonna-av.com", "MOODYZ": "www.moodyz.com",
    "IdeaPocket": "ideapocket.com", "本中": "honnaka.jp", "Fitch": "fitch-av.com",
    "DasD": "dasdas.jp", "ATTACKERS": "attackers.net", "Muku": "muku.tv",
}

AC = re.compile(r'<a[^>]*href="[^"]*/actress/detail/\d+"[^>]*>(.*?)</a>', re.S)
GE = re.compile(r'<a[^>]*href="[^"]*/works/list/genre/\d+"[^>]*>(.*?)</a>', re.S)

_lock = threading.Lock()
_tls = threading.local()


def opener():
    o = getattr(_tls, "op", None)
    if o is None:
        o = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
        o.addheaders = [("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"),
                        ("Accept-Encoding", "gzip"), ("Accept-Language", "ja")]
        _tls.op = o
    return o


def get(url, timeout=25, tries=3):
    last = None
    for i in range(tries):
        try:
            r = opener().open(url, timeout=timeout)
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8", "replace")
        except Exception as e:                     # noqa: BLE001
            last = e
            time.sleep(0.7 * (i + 1))
    raise last


def clean(s):
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", s).strip()


def nk(c):
    s = re.sub(r"[\s_\-]", "", str(c or "").upper())
    m = re.match(r"^(.*?[A-Z])(0*)(\d+)$", s)
    return m.group(1) + str(int(m.group(3))) if m else s


def have_actors_from_lib():
    """离线库 / codes.json 里已经有演员的番号，不用再抓"""
    got = set()
    try:
        for r in IO.read_pool():
            if len(r) > 5 and r[5]:
                got.add(nk(r[0]))
    except Exception:                              # noqa: BLE001
        pass
    try:
        d = json.load(open(os.path.join(HERE, "codes.json"), encoding="utf-8"))
        for it in d.get("items") or []:
            if it.get("actors"):
                got.add(nk(it.get("code")))
    except Exception:                              # noqa: BLE001
        pass
    return got


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--sleep", type=float, default=0.05)
    ap.add_argument("--all", action="store_true", help="连已有演员的也重抓（默认跳过）")
    args = ap.parse_args()

    if not os.path.exists(DUMP):
        print("没有 official_dump.json，先跑 _crawl_official.py")
        return 1
    items = json.load(open(DUMP, encoding="utf-8"))["items"]

    meta = {}
    if os.path.exists(META):
        try:
            meta = json.load(open(META, encoding="utf-8"))
        except Exception:                          # noqa: BLE001
            meta = {}
    done = set(meta.keys())
    if os.path.exists(STATE):
        try:
            done |= set(json.load(open(STATE, encoding="utf-8")).get("done") or [])
        except Exception:                          # noqa: BLE001
            pass

    skip = set() if args.all else have_actors_from_lib()
    todo = []
    for it in items:
        k = nk(it.get("code"))
        if not k or k in done or k in skip:
            continue
        host = HOST.get(it.get("site"))
        if not host:
            continue
        todo.append((k, it.get("code"), host, it.get("site")))
    if args.limit:
        todo = todo[:args.limit]

    print("[补全] 官网作品 %d 部，已有演员跳过 %d，待抓 %d 部，%d 并发"
          % (len(items), len(skip & set(nk(i.get("code")) for i in items)),
             len(todo), args.workers), flush=True)
    if not todo:
        print("没有需要补的")
        return 0

    stat = {"ok": 0, "fail": 0, "act": 0, "gen": 0, "miss": 0}
    t0 = time.time()
    last = [time.time()]
    q = list(todo)
    q.reverse()
    ql = threading.Lock()

    def flush():
        tmp = META + ".tmp"
        json.dump(meta, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, META)
        json.dump({"done": sorted(done), "asOf": time.strftime("%Y-%m-%d %H:%M")},
                  open(STATE + ".tmp", "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(STATE + ".tmp", STATE)

    def work(t):
        k, code, host, site = t
        try:
            h = get("https://%s/works/detail/%s" % (host, code))
        except Exception:                          # noqa: BLE001
            with _lock:
                stat["fail"] += 1
                done.add(k)                        # 失败也记，避免死循环；下轮 --all 可重抓
            return
        a = [clean(x) for x in AC.findall(h)]
        g = [clean(x) for x in GE.findall(h)]
        a = [x for x in a if x and len(x) < 40]
        g = [x for x in g if x and len(x) < 30]
        # 去重且保序
        seen, aa = set(), []
        for x in a:
            if x not in seen:
                seen.add(x)
                aa.append(x)
        seen, gg = set(), []
        for x in g:
            if x not in seen:
                seen.add(x)
                gg.append(x)
        with _lock:
            stat["ok"] += 1
            done.add(k)
            if aa or gg:
                meta[k] = {"a": aa, "g": gg}
                stat["act"] += bool(aa)
                stat["gen"] += bool(gg)
            else:
                stat["miss"] += 1
            n = stat["ok"] + stat["fail"]
            now = time.time()
            if n % 200 == 0 or n == len(todo):
                el = now - t0
                rate = n / el if el else 0
                print("[%d/%d] %.1f%% 演员 %d 题材 %d 空 %d 失败 %d | %.1f部/s 剩%.1f分"
                      % (n, len(todo), n * 100.0 / len(todo), stat["act"], stat["gen"],
                         stat["miss"], stat["fail"], rate,
                         (len(todo) - n) / rate / 60 if rate else 0), flush=True)
            if now - last[0] > 20:
                last[0] = now
                flush()
        time.sleep(args.sleep)

    def runner():
        while True:
            with ql:
                if not q:
                    return
                t = q.pop()
            work(t)

    ths = [threading.Thread(target=runner, daemon=True) for _ in range(max(1, args.workers))]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    flush()

    el = time.time() - t0
    print("\n[完成] %d 部 / %.1f 分钟 | 演员 %d 题材 %d 两样都没 %d 失败 %d"
          % (stat["ok"] + stat["fail"], el / 60, stat["act"], stat["gen"],
             stat["miss"], stat["fail"]))
    print("  产物 %s（%d 条，%.1f MB）"
          % (META, len(meta), os.path.getsize(META) / 1048576))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
