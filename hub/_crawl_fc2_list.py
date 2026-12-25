# -*- coding: utf-8 -*-
"""FC2 增量扩库：从官方 /search/ 全站列表按販売日倒序取新作

为什么之前说「扩不动」是错的：我把两个路径搞混了。
  · /article/search/  → SPA 空壳，31KB，任何参数都不给数据（401/204 都是它）
  · /search/          → 服务端渲染，312KB，每页 30 部，&page=N 翻页不重复

实测：/search/?sort=date 是販売日倒序，页 1 首条 = 2026-12-11；
首页显示「609,472 件」= FC2 PPV 总量。所以番号总表是有的，只是路径不叫 article/search。

本脚本做两件事：
  1. 翻列表页（1 请求 / 30 部）拿 id + 标题 + 封面 + 作者
  2. 对每个新 id 抓一次详情页（1 请求 / 部）拿 販売日 + タグ + 販売者 + w600 封面
产物直接写进 fc2_meta.json（与 _crawl_fc2.py 同一格式），服务端索引会自动捡起来。

用法：
  python _crawl_fc2_list.py --pages 10            # 只看前 10 页列表（约 300 部）
  python _crawl_fc2_list.py --max-works 3000      # 一直翻到 3000 部新作
  python _crawl_fc2_list.py --since 2026-11-01    # 翻到販売日早于该日期就停
"""
import re, os, sys, json, gzip, time, argparse, threading, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
META = os.path.join(HERE, "fc2_meta.json")
STATE = os.path.join(HERE, "fc2_state.json")
PROXY = "http://127.0.0.1:7897"
LIST = "https://adult.contents.fc2.com/search/?sort=date&page=%d"
ITEM = "https://adult.contents.fc2.com/article/%s/"

CARD = re.compile(r'href="/article/(\d{7})/"')
CTITLE = re.compile(r'title="([^"]{4,300})"')
CCOVER = re.compile(r'//contents-thumbnail2\.fc2\.com/[^"\']+?\.jpg')
SALE = re.compile(r"販売日[^0-9]{0,80}(\d{4})/(\d{1,2})/(\d{1,2})")
TAG = re.compile(r'data-tag="([^"]{1,24})"')
SELLER = re.compile(r'data-article-seller-name[^>]*>([^<]{1,40})<')
THUMB = re.compile(r'(?:https?:)?//contents-thumbnail2\.fc2\.com/[^"\']+?\.(?:jpe?g|png|webp)')

_lock = threading.Lock()
_tls = threading.local()


def safe_replace(tmp, dst, tries=80, wait=0.15):
    """os.replace 在 Windows 上会被「另一个进程正开着 dst」顶掉（WinError 5）。

    hub(8899) 每次重建索引都会读 fc2_meta.json，手机每隔几秒轮询一次，
    两边正好撞上就 PermissionError —— 之前 2,129 部只落了 195 部就整个线程崩。
    这里改成重试：hub 的读取是毫秒级，重试几十次必然抢得到。
    """
    for i in range(tries):
        try:
            os.replace(tmp, dst)
            return True
        except PermissionError:
            time.sleep(wait)
        except OSError:
            time.sleep(wait)
    return False


def opener():
    o = getattr(_tls, "op", None)
    if o is None:
        o = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
        o.addheaders = [("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"),
                        ("Accept-Encoding", "gzip"), ("Accept-Language", "ja")]
        _tls.op = o
    return o


def get(url, timeout=30, tries=3):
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


def w600(u):
    if not u:
        return ""
    if u.startswith("//"):
        u = "https:" + u
    # jpg 用 w600（67KB）；png 走 w600 会到 950KB，手机缓存扛不住，降到 w400（437KB）
    size = "w400" if re.search(r"\.(?:png|webp)$", u) else "w600"
    return re.sub(r"/w\d+(?:h\d+)?/", "/%s/" % size, u)


def parse_cards(html):
    """列表页卡片：/article/{id}/ + title="…" + 缩略图"""
    out, pos = [], 0
    ids = [(m.start(), m.group(1)) for m in CARD.finditer(html)]
    for idx, (p, wid) in enumerate(ids):
        if wid in [x["id"] for x in out]:
            continue
        end = ids[idx + 1][0] if idx + 1 < len(ids) else p + 2600
        w = html[p:min(end, p + 2600)]
        mt = CTITLE.search(w)
        mc = CCOVER.search(w)
        out.append({"id": wid, "title": re.sub(r"\s+", " ", mt.group(1)).strip() if mt else "",
                    "cover": w600(mc.group(0)) if mc else ""})
    return out


def parse_item(html):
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
        d["cover"] = w600(mt.group(0))
    return d


def _jump_jp():
    """撞上 FC2 登录墙时换一个日本节点。已经换过/没有别的日本节点就返回 False。"""
    try:
        import mihomo_ctl as M                      # noqa: PLC0415
        g = M.outbound_group()
        cur = M.current(g)
        for n in (M.proxy(g) or {}).get("all") or []:
            if "日本" in n and n != cur:
                ok, _ = M.select(g, n)
                if ok:
                    time.sleep(1.5)
                    print("  [换节点] 撞登录墙，切到 %s 重试" % n, flush=True)
                    return True
    except Exception as e:                          # noqa: BLE001
        print("  [换节点] 失败 %s" % str(e)[:60], flush=True)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=0, help="只翻这么多列表页")
    ap.add_argument("--max-works", type=int, default=0, help="凑够这么多新番号就停")
    ap.add_argument("--since", default="", help="翻到販売日早于该日期就停（YYYY-MM-DD）")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-stale", type=int, default=30,
                    help="连续多少页没有新番号才算刷到底（默认30页≈900部，"
                         "太小会被「前面几页都爬过了」误判成到底）")
    ap.add_argument("--sleep", type=float, default=0.06)
    args = ap.parse_args()
    if not (args.pages or args.max_works or args.since):
        args.pages = 10                                   # 默认只探 10 页，不无脑开跑

    meta = {}
    if os.path.exists(META):
        try:
            meta = json.load(open(META, encoding="utf-8"))
        except Exception:                                 # noqa: BLE001
            meta = {}
    done = set(meta.keys())
    if os.path.exists(STATE):
        try:
            done |= set(json.load(open(STATE, encoding="utf-8")).get("done") or [])
        except Exception:                                 # noqa: BLE001
            pass

    # 1) 翻列表页，收集还没见过的番号
    picked, page, t0 = [], 1, time.time()
    stale = 0
    while True:
        if args.pages and page > args.pages:
            break
        if args.max_works and len(picked) >= args.max_works:
            break
        try:
            h = get(LIST % page)
        except Exception as e:                            # noqa: BLE001
            print("  列表页 %d 失败 %s" % (page, str(e)[:50]), flush=True)
            stale += 1
            if stale >= 3:
                break
            page += 1
            continue
        cards = parse_cards(h)
        if not cards:
            # 登录墙（12.8KB 的「ログイン FC2」页）只在部分出口 IP 上出现，
            # 新加坡节点常年被墙、日本节点正常 —— 撞墙就自己换日本节点再抓一次。
            if "ログイン" in h and _jump_jp():
                continue
            print("  列表页 %d 没有卡片，停" % page, flush=True)
            break
        fresh = [c for c in cards if nk("FC2-" + c["id"]) not in done
                 and all(c["id"] != x["id"] for x in picked)]
        picked += fresh
        if page % 10 == 1:
            print("  列表第 %d 页：本页 %d 部，新 %d，累计 %d"
                  % (page, len(cards), len(fresh), len(picked)), flush=True)
        if not fresh:
            stale += 1
            if stale >= args.max_stale:                # 连着 N 页没有新的，基本刷到底了
                print("  连着 %d 页无新番号，停" % stale, flush=True)
                break
        else:
            stale = 0
        page += 1
        time.sleep(args.sleep)

    if args.max_works:
        picked = picked[:args.max_works]
    print("\n[列表] 翻了 %d 页，取到 %d 部新番号，用时 %.1f 分钟\n"
          % (page - 1, len(picked), (time.time() - t0) / 60), flush=True)
    if not picked:
        print("没有新番号")
        return 0

    # 2) 逐个抓详情页拿販売日/タグ/販売者
    stat = {"ok": 0, "fail": 0, "gone": 0, "date": 0, "tag": 0, "cover": 0}
    t1 = time.time()
    last = [time.time()]
    q = list(picked)
    q.reverse()
    ql = threading.Lock()

    def flush():
        tmp = META + ".tmp"
        json.dump(meta, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        if not safe_replace(tmp, META):
            print("[!] fc2_meta.json 被占用，本轮未落盘（数据仍在内存，下轮再试）", flush=True)
            return
        json.dump({"done": sorted(done), "asOf": time.strftime("%Y-%m-%d %H:%M")},
                  open(STATE + ".tmp", "w", encoding="utf-8"), ensure_ascii=False)
        safe_replace(STATE + ".tmp", STATE)

    def work(c):
        try:
            h = get(ITEM % c["id"])
        except Exception:                                 # noqa: BLE001
            with _lock:
                stat["fail"] += 1
            return
        # 详情页也会被登录墙挡（200 + 「ログイン FC2」），绝不能当成"下架"记进 done，
        # 否则这批番号被静默吞掉。撞墙就先换日本节点，再把这张卡塞回队尾重试。
        if "ログイン FC2" in h:
            with _lock:
                stat["block"] = stat.get("block", 0) + 1
            with ql:
                if c.get("_try", 0) < 3:
                    c["_try"] = c.get("_try", 0) + 1
                    q.insert(0, c)
            _jump_jp()
            return
        # 注意：正常作品页里也会出现「見つかりません」字样（推荐位/页脚），
        # 只有 404 页的 title 才是「お探しの商品が見つかりませんでした」。
        # 更稳的判定：正常页一定有「商品ID」（约 300KB 的详情页），404 页只有 29KB。
        gone = ("お探しの商品が見つかりませんでした" in h) or ("商品ID" not in h)
        d = parse_item(h) if not gone else {}
        k = nk("FC2-" + c["id"])
        with _lock:
            stat["ok"] += 1
            done.add(k)
            if gone:
                stat["gone"] += 1
                return
            rec = {"date": d.get("date") or "", "tags": d.get("tags") or [],
                   "seller": d.get("seller") or "",
                   "cover": d.get("cover") or c.get("cover") or "",
                   "title": c.get("title") or ""}
            if rec["date"] or rec["cover"] or rec["tags"]:
                meta[k] = rec
                stat["date"] += bool(rec["date"])
                stat["tag"] += bool(rec["tags"])
                stat["cover"] += bool(rec["cover"])
            n = stat["ok"] + stat["fail"]
            now = time.time()
            if n % 200 == 0 or n == len(picked):
                el = now - t1
                rate = n / el if el else 0
                print("[%d/%d] 販売日 %d タグ %d 封面 %d 下架 %d 失败 %d | %.1f部/s 剩%.1f分"
                      % (n, len(picked), stat["date"], stat["tag"], stat["cover"],
                         stat["gone"], stat["fail"], rate,
                         (len(picked) - n) / rate / 60 if rate else 0), flush=True)
            if now - last[0] > 15:
                last[0] = now
                flush()
        time.sleep(args.sleep)

    def runner():
        while True:
            with ql:
                if not q:
                    return
                c = q.pop()
            work(c)

    ths = [threading.Thread(target=runner, daemon=True) for _ in range(max(1, args.workers))]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    flush()

    print("\n[完成] %d 部 / %.1f 分钟 | 販売日 %d タグ %d 封面 %d 下架 %d 失败 %d"
          % (stat["ok"] + stat["fail"], (time.time() - t1) / 60, stat["date"],
             stat["tag"], stat["cover"], stat["gone"], stat["fail"]))
    print("  fc2_meta.json 现在 %d 条" % len(meta))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
