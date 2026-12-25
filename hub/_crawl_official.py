# -*- coding: utf-8 -*-
"""厂牌官网全量抓取（Phase A：只抓日期归档页）

为什么只抓列表页：9 个厂牌一共 2581 个日期页，4 并发约 15 分钟能跑完；
如果每部作品再进 detail 页取演员，就是 2 万次请求、好几个小时。
所以演员留到 Phase B 单独补，Phase A 只负责把「番号 / 标题 / 封面 / 发售日 / 厂牌」
这五样最贵的字段拿全 —— 这五样正好是封面墙和按发售日排序需要的东西。

安全约束：
  · 绝不写 codes.json（那是线上库，抓坏了很难恢复）
  · 只写 official_dump.json（产物）和 official_state.json（断点）
  · 断点续抓：中断后重跑会跳过已完成日期页

用法：
  python _crawl_official.py            # 全量，4 并发
  python _crawl_official.py --workers 6
  python _crawl_official.py --limit 60 # 每个厂牌只跑 60 页（试跑）
"""
import re, os, sys, json, gzip, time, argparse, threading, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
DUMP = os.path.join(HERE, "official_dump.json")
STATE = os.path.join(HERE, "official_state.json")
PROXY = "http://127.0.0.1:7897"

# 9 个厂牌的日期归档入口。顺序按归档页数从多到少，先跑大头。
HOSTS = [
    ("s1s1s1.com", "S1"),
    ("www.madonna-av.com", "Madonna"),
    ("www.moodyz.com", "MOODYZ"),
    ("ideapocket.com", "IdeaPocket"),
    ("honnaka.jp", "本中"),
    ("fitch-av.com", "Fitch"),
    ("dasdas.jp", "DasD"),
    ("attackers.net", "ATTACKERS"),
    ("muku.tv", "Muku"),
]

DATELINK = re.compile(r"/works/list/date/(\d{4}-\d{2}-\d{2})")
ITEM = re.compile(r'href="(?:https?://[^"/]+)?/works/detail/([A-Za-z0-9_\-]+)"')
SRC = re.compile(r'data-src="(https?://[^"]+\.(?:jpg|jpeg|png|webp))"')
TEXT = re.compile(r'<p[^>]*class="[^"]*\btext\b[^"]*"[^>]*>(.*?)</p>', re.S)
TOTAL = re.compile(r"全\s*(\d+)\s*作品")

_lock = threading.Lock()
_tls = threading.local()


def opener():
    o = getattr(_tls, "op", None)
    if o is None:
        o = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": PROXY, "https": PROXY})
        )
        o.addheaders = [
            ("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"),
            ("Accept-Encoding", "gzip"),
            ("Accept-Language", "ja,en;q=0.8"),
        ]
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
            time.sleep(0.8 * (i + 1))
    raise last


def clean(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s)).strip()


def parse(page):
    """从日期页里抠出作品。每张卡：detail 链接 → 之后的封面 data-src → <p class=text>标题"""
    out, seen = [], set()
    for m in ITEM.finditer(page):
        code = m.group(1).strip()
        if not code or code in seen:
            continue
        seen.add(code)
        win = page[m.end():m.end() + 1800]
        mc = SRC.search(win)
        mt = TEXT.search(win)
        out.append({
            "code": code,
            "cover": mc.group(1) if mc else "",
            "title": clean(mt.group(1)) if mt else "",
        })
    return out


def nk(c):
    s = re.sub(r"[\s_\-]", "", str(c or "").upper())
    m = re.match(r"^(.*?[A-Z])(0*)(\d+)$", s)
    return m.group(1) + str(int(m.group(3))) if m else s


def load_state():
    if os.path.exists(STATE):
        try:
            return json.load(open(STATE, encoding="utf-8"))
        except Exception:                          # noqa: BLE001
            pass
    return {"dates": {}, "done": {}, "items": {}}


def save_state(st):
    tmp = STATE + ".tmp"
    json.dump(st, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, STATE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="每个厂牌最多抓多少页（试跑用）")
    ap.add_argument("--sleep", type=float, default=0.12)
    args = ap.parse_args()

    st = load_state()

    # 1) 枚举日期页（有缓存就不再请求）
    tasks = []
    print("[枚举] 读取 9 个厂牌的日期归档 …", flush=True)
    for host, name in HOSTS:
        cache = st["dates"].get(name)
        if not cache:
            try:
                idx = get("https://%s/works/date" % host)
                cache = sorted(set(DATELINK.findall(idx)))
                st["dates"][name] = cache
                print("  %-12s %d 个日期页" % (name, len(cache)), flush=True)
            except Exception as e:                 # noqa: BLE001
                print("  %-12s 归档失败 %s" % (name, str(e)[:60]), flush=True)
                continue
        else:
            print("  %-12s %d 个日期页（缓存）" % (name, len(cache)), flush=True)
        done = set(st["done"].get(name, []))
        # 从最新日期往回抓：万一中途停了，拿到的也是最近的发售日，不是 2021 年的老货
        todo = [d for d in reversed(cache) if d not in done]
        if args.limit:
            todo = todo[:args.limit]
        tasks += [(name, host, d) for d in todo]

    total_tasks = len(tasks)
    print("\n[抓取] 待抓 %d 个日期页，%d 并发 …\n" % (total_tasks, args.workers), flush=True)
    if not total_tasks:
        print("没有待抓页面（全部已完成）")
        return

    items = st.setdefault("items", {})   # norm_code -> record
    stat = {"pages": 0, "works": 0, "new": 0, "empty": 0, "fail": 0, "nocover": 0}
    t0 = time.time()
    last_save = [time.time()]

    def flush():
        with _lock:
            save_state(st)

    def work(task):
        name, host, date = task
        try:
            page = get("https://%s/works/list/date/%s" % (host, date))
        except Exception:                          # noqa: BLE001
            with _lock:
                stat["fail"] += 1
            return
        works = parse(page)
        with _lock:
            stat["pages"] += 1
            if not works:
                stat["empty"] += 1
            for w in works:
                stat["works"] += 1
                if not w["cover"]:
                    stat["nocover"] += 1
                k = nk(w["code"])
                cur = items.get(k)
                if cur is None:
                    items[k] = {
                        "code": w["code"], "title": w["title"], "cover": w["cover"],
                        "date": date, "site": name, "dk": "rel",
                        "src": [name],
                    }
                    stat["new"] += 1
                else:
                    # 同一部作品可能被多个日期页/厂牌列出：日期取最早（=首个发售/予約日）
                    if date and (not cur.get("date") or date < cur["date"]):
                        cur["date"] = date
                    if not cur.get("cover") and w["cover"]:
                        cur["cover"] = w["cover"]
                    if not cur.get("title") and w["title"]:
                        cur["title"] = w["title"]
                    if name not in cur.get("src", []):
                        cur.setdefault("src", []).append(name)
            st["done"].setdefault(name, []).append(date)
            n = stat["pages"]
            now = time.time()
            if n % 20 == 0 or n == total_tasks:
                el = now - t0
                rate = n / el if el else 0
                eta = (total_tasks - n) / rate / 60 if rate else 0
                print("[%d/%d] %.0f%% 作品 %d 新增 %d 空页 %d 失败 %d | %.1f页/s 剩%.1f分"
                      % (n, total_tasks, n * 100.0 / total_tasks, stat["works"], stat["new"],
                         stat["empty"], stat["fail"], rate, eta), flush=True)
            if now - last_save[0] > 20:
                last_save[0] = now
                save_state(st)
        time.sleep(args.sleep)

    threads = []
    q = list(tasks)
    q.reverse()                                   # 多线程用 pop() 从尾部取，避免每次 pop(0)
    qlock = threading.Lock()

    def runner():
        while True:
            with qlock:
                if not q:
                    return
                t = q.pop()
            work(t)

    for _ in range(max(1, args.workers)):
        th = threading.Thread(target=runner, daemon=True)
        th.start()
        threads.append(th)
    for th in threads:
        th.join()

    save_state(st)

    # 2) 产物：按发售日倒序写盘
    out = sorted(items.values(), key=lambda x: (x.get("date") or "", x.get("code") or ""), reverse=True)
    payload = {
        "asOf": time.strftime("%Y-%m-%d %H:%M"),
        "total": len(out),
        "sites": [n for _, n in HOSTS],
        "items": out,
    }
    tmp = DUMP + ".tmp"
    json.dump(payload, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, DUMP)

    dur = time.time() - t0
    print("\n[完成] 本次 %d 页 / %.1f 分钟，累计 %d 部作品" % (stat["pages"], dur / 60, len(out)))
    print("  封面 %d（缺 %d）  空页 %d  失败 %d" %
          (sum(1 for x in out if x.get("cover")), sum(1 for x in out if not x.get("cover")),
           stat["empty"], stat["fail"]))
    by_site = {}
    for x in out:
        by_site[x["site"]] = by_site.get(x["site"], 0) + 1
    print("  按厂牌：" + "  ".join("%s %d" % (k, v) for k, v in sorted(by_site.items(), key=lambda i: -i[1])))
    d = [x["date"] for x in out if x.get("date")]
    print("  日期范围：%s ~ %s" % (min(d) if d else "-", max(d) if d else "-"))
    print("  产物：%s（%.1f MB）" % (DUMP, os.path.getsize(DUMP) / 1048576))


if __name__ == "__main__":
    main()
