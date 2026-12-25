# -*- coding: utf-8 -*-
"""FC2（FC2-PPV）官方字段补全

为什么单独做一个：FC2 跟 9 大厂牌不是一套东西。
  · 官方没有「演员」这个字段（页面上「出演」出现 0 次），只有販売者 + タグ
  · 但它是库里第二大来源（447 条），而且现在的日期是 netflav 的收录日，
    不是真販売日 —— 按发售日排序时 FC2 永远排错位置
  · 官方封面能出 w600（67KB），比 netflav 的缩略图清楚

能补到的（全部实测确认）：
  真販売日   「販売日 2026/12/03」
  タグ       data-tag="ハメ撮り" / "素人" …
  販売者     data-article-seller-name → 撮れ撮れ
  封面       contents-thumbnail2.fc2.com/w600/…jpg

产出 fc2_meta.json：{归一番号: {date, tags:[], seller, cover, title}}
断点 fc2_state.json。绝不碰 codes.json / official_dump.json。
"""
import re, os, sys, json, gzip, time, argparse, threading, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import offline_io as IO       # offline.js 三代格式统一解析（别再各写一份）
META = os.path.join(HERE, "fc2_meta.json")
STATE = os.path.join(HERE, "fc2_state.json")
PROXY = "http://127.0.0.1:7897"
ITEM = "https://adult.contents.fc2.com/article/%s/"

SALE = re.compile(r"販売日[^0-9]{0,80}(\d{4})/(\d{1,2})/(\d{1,2})")
TAG = re.compile(r'data-tag="([^"]{1,24})"')
SELLER = re.compile(r'data-article-seller-name[^>]*>([^<]{1,40})<')
THUMB = re.compile(r'(?:https?:)?//contents-thumbnail2\.fc2\.com/[^"\']+?\.(?:jpe?g|png|webp)')
TITLE = re.compile(r"<title>(.*?)</title>", re.S)

_lock = threading.Lock()
_tls = threading.local()


def safe_replace(tmp, dst, tries=80, wait=0.15):
    """Windows 上 os.replace 会撞上「hub 正在读 dst」→ WinError 5，必须重试。"""
    for _ in range(tries):
        try:
            os.replace(tmp, dst)
            return True
        except OSError:
            time.sleep(wait)
    return False


def opener():
    o = getattr(_tls, "op", None)
    if o is None:
        o = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
        # 桌面 UA 会被 FC2 直接送回「ログイン FC2」登录页（HTTP 200、带 captcha，
        # 一个商品字段都没有）；换 iPhone UA 同一时刻、同一代理下正常出商品页。
        # 实测：桌面 UA 0 命中，手机 UA 1~2 秒拿到販売日/タグ/販売者/封面。
        o.addheaders = [("User-Agent",
                         "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                         "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
                         "Mobile/15E148 Safari/604.1"),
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


def nk(c):
    s = re.sub(r"[\s_\-]", "", str(c or "").upper())
    m = re.match(r"^(.*?[A-Z])(0*)(\d+)$", s)
    return m.group(1) + str(int(m.group(3))) if m else s


def fc2_id(code):
    """FC2-5018082 / FC2-PPV-5018082 / fc2ppv5018082 → 5018082"""
    m = re.search(r"(\d{6,9})", str(code or ""))
    return m.group(1) if m else ""


def known_codes():
    """离线库 + codes.json 里所有 FC2 番号"""
    out = {}
    try:
        for r in IO.read_pool():
            if str(r[0] if r else "").upper().startswith("FC2"):
                out[nk(r[0])] = r[0]
    except Exception:                              # noqa: BLE001
        pass
    try:
        d = json.load(open(os.path.join(HERE, "codes.json"), encoding="utf-8"))
        for it in d.get("items") or []:
            c = it.get("code") or ""
            if str(c).upper().startswith("FC2"):
                out[nk(c)] = c
    except Exception:                              # noqa: BLE001
        pass
    return out


def parse(html):
    d = {}
    m = SALE.search(html)
    if m:
        d["date"] = "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3)))
    tags, seen = [], set()
    for t in TAG.findall(html):
        t = t.strip()
        if t and t not in seen and len(t) < 20:
            seen.add(t)
            tags.append(t)
    d["tags"] = tags[:12]
    ms = SELLER.search(html)
    if ms:
        d["seller"] = re.sub(r"\s+", " ", ms.group(1)).strip()
    mt = THUMB.search(html)
    if mt:
        u = mt.group(0)
        if u.startswith("//"):
            u = "https:" + u
        # 统一升到 w600（实测 200，67KB，比 w276 清楚得多）；png/webp 用 w400，
        # 因为 png 的 w600 是 950KB，手机上缓存几百张就爆了。
        _sz = "w400" if re.search(r"\.(?:png|webp)$", u) else "w600"
        d["cover"] = re.sub(r"/w\d+(?:h\d+)?/", "/%s/" % _sz, u)
    mt2 = TITLE.search(html)
    if mt2:
        t = re.sub(r"\s+", " ", mt2.group(1)).strip()
        t = re.sub(r"^FC2[-_ ]?PPV[-_ ]?\d+\s*", "", t)      # 去掉前缀番号
        d["title"] = t[:120]
    # 门卫/登录墙判定：并发一高，FC2 会返回「ログイン FC2」页（带 captcha），
    # 200 状态、无异常，但一个商品字段都解析不到。这种绝不能记成 done，
    # 否则整批番号被静默吞掉，还以为「这 3000 部本来就没数据」。
    if d.get("title") and "ログイン" in d["title"]:
        d["_block"] = 1
    elif not (d.get("date") or d.get("tags") or d.get("seller")
              or d.get("cover") or "contents-thumbnail2" in html):
        # 既没販売日也没任何商品痕迹，且不是理应有的空页 → 当门卫处理
        if "見つかりません" not in html and "Not Found" not in html:
            d["_block"] = 1
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--sleep", type=float, default=0.08)
    ap.add_argument("--codes", default="", help="额外番号清单文件（一行一个，可只写数字）")
    ap.add_argument("--cooldown", type=int, default=300,
                    help="连续被登录墙挡住后冷却多少秒再续跑（默认 300）")
    ap.add_argument("--max-cooldowns", type=int, default=0,
                    help="最多冷却几次后放弃（0=不限，整夜跑）")
    args = ap.parse_args()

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

    known = known_codes()
    if args.codes and os.path.exists(args.codes):
        """外部给的番号清单（sukebei 捞的、或用户手上的一批）"""
        n0 = len(known)
        with open(args.codes, encoding="utf-8") as f:
            for line in f:
                c = line.strip()
                if not c or c.startswith("#"):
                    continue
                i = fc2_id(c)
                if i and i not in known:
                    # 键必须和 fc2_meta.json / done 里一致（FC25023277 这种压平写法），
                    # 否则同一个番号会以 FC2-5023277 再写一条，meta 里出现两份。
                    known.setdefault(nk("FC2-" + i), "FC2-" + i)
        print("[FC2] 外部清单补进 %d 个番号" % (len(known) - n0), flush=True)
    todo = [(k, c) for k, c in known.items() if k not in done and fc2_id(c)]
    if args.limit:
        todo = todo[:args.limit]
    print("[FC2] 已知番号 %d 个，已补 %d，待抓 %d，%d 并发"
          % (len(known), len(done & set(known.keys())), len(todo), args.workers), flush=True)
    if not todo:
        return 0

    stat = {"ok": 0, "fail": 0, "date": 0, "tag": 0, "seller": 0, "cover": 0, "block": 0}
    t0 = time.time()
    last = [time.time()]
    q = list(todo)
    q.reverse()
    ql = threading.Lock()
    stop = threading.Event()
    streak = [0]          # 连续被门卫挡的次数
    pause = [0.0]         # 冷却截止时间戳（0=不冷却）
    cools = [0]           # 已冷却次数

    def flush():
        tmp = META + ".tmp"
        json.dump(meta, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        if not safe_replace(tmp, META):
            print("[!] fc2_meta.json 被占用，本轮未落盘（下轮再试）", flush=True)
            return
        json.dump({"done": sorted(done), "asOf": time.strftime("%Y-%m-%d %H:%M")},
                  open(STATE + ".tmp", "w", encoding="utf-8"), ensure_ascii=False)
        safe_replace(STATE + ".tmp", STATE)

    def work(t):
        k, code = t
        try:
            h = get(ITEM % fc2_id(code))
        except Exception:                          # noqa: BLE001
            with _lock:
                stat["fail"] += 1
            return
        d = parse(h)
        if d.get("_block"):
            with _lock:
                stat["block"] += 1
                streak[0] += 1
                if streak[0] >= 8:
                    streak[0] = 0
                    cools[0] += 1
                    pause[0] = time.time() + args.cooldown
                    print("[!] 连续被挡（累计 %d），冷却 %d 秒后自动续跑（第 %d 次冷却）"
                          % (stat["block"], args.cooldown, cools[0]), flush=True)
                    if args.max_cooldowns and cools[0] >= args.max_cooldowns:
                        stop.set()
                        print("[!] 已达最大冷却次数，停手", flush=True)
            return
        with _lock:
            streak[0] = 0
            stat["ok"] += 1
            done.add(k)
            if d.get("date") or d.get("cover") or d.get("tags"):
                meta[k] = d
                stat["date"] += bool(d.get("date"))
                stat["tag"] += bool(d.get("tags"))
                stat["seller"] += bool(d.get("seller"))
                stat["cover"] += bool(d.get("cover"))
            n = stat["ok"] + stat["fail"]
            now = time.time()
            if n % 50 == 0 or n == len(todo):
                el = now - t0
                rate = n / el if el else 0
                print("[%d/%d] 日期 %d 标签 %d 販売者 %d 封面 %d 失败 %d 被挡 %d | %.1f部/s 剩%.1f分"
                      % (n, len(todo), stat["date"], stat["tag"], stat["seller"],
                         stat["cover"], stat["fail"], stat["block"], rate,
                         (len(todo) - n) / rate / 60 if rate else 0), flush=True)
            if now - last[0] > 10:
                last[0] = now
                flush()
        time.sleep(args.sleep)

    def runner():
        while not stop.is_set():
            w = pause[0] - time.time()
            if w > 0:                      # 冷却中：不消耗队列，等门卫松动
                time.sleep(min(w, 5))
                continue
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

    print("\n[完成] %d 个 / %.1f 分钟 | 有販売日 %d 有标签 %d 有販売者 %d 有封面 %d 失败 %d 被挡 %d"
          % (stat["ok"] + stat["fail"] + stat["block"], (time.time() - t0) / 60, stat["date"],
             stat["tag"], stat["seller"], stat["cover"], stat["fail"], stat["block"]))
    print("  产物 %s（%d 条）" % (META, len(meta)))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
