# -*- coding: utf-8 -*-
"""小规模真实抓取：9 厂牌 × 每个牌抽 5 个发售日，验证字段与去重
只读，不写任何库文件。走 7897 代理。
"""
import re, time, json, io, os, gzip, urllib.request

PROXY = "http://127.0.0.1:7897"
HOSTS = [("s1s1s1.com", "S1"), ("ideapocket.com", "IdeaPocket"), ("www.moodyz.com", "MOODYZ"),
         ("www.madonna-av.com", "Madonna"), ("attackers.net", "ATTACKERS"), ("dasdas.jp", "DasD"),
         ("honnaka.jp", "本中"), ("fitch-av.com", "Fitch"), ("muku.tv", "Muku")]

op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
op.addheaders = [("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"), ("Accept-Encoding", "gzip")]

DATELINK = re.compile(r"/works/list/date/(\d{4}-\d{2}-\d{2})")
ITEM = re.compile(r'href="[^"]*/works/detail/([A-Za-z0-9]+)"', re.S)
SRC = re.compile(r'data-src="(https://[^"]+\.(?:jpg|webp))"')
TEXT = re.compile(r'<p[^>]*class="[^"]*\btext\b[^"]*"[^>]*>(.*?)</p>', re.S)
TOTAL = re.compile(r"全\s*(\d+)\s*作品")


def get(url, timeout=20):
    r = op.open(url, timeout=timeout)
    raw = r.read()
    if r.headers.get("Content-Encoding") == "gzip":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", "replace")


def clean(s):
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", s).strip()


def parse(page):
    out, seen = [], set()
    for m in ITEM.finditer(page):
        code = m.group(1)
        if not code or code in seen:
            continue
        seen.add(code)
        win = page[m.end():m.end() + 1500]
        mc = SRC.search(win)
        mt = TEXT.search(win)
        out.append({"code": code, "cover": mc.group(1) if mc else "",
                    "title": clean(mt.group(1)) if mt else ""})
    return out


# 现有库的 key 集合（去零归一）
def nk(c):
    m = re.match(r"^([A-Za-z]+)(\d+)$", str(c or "").upper().replace("-", "").replace("_", "").replace(" ", ""))
    if m:
        return m.group(1) + str(int(m.group(2)))
    return str(c or "").upper()


known = set()
p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hub", "codes.json")
for it in json.load(io.open(p, encoding="utf-8"))["items"]:
    known.add(nk(it.get("code")))

tab, all_items, t0 = [], [], time.time()
for host, name in HOSTS:
    try:
        idx = get("https://%s/works/date" % host)
        dates = sorted(set(DATELINK.findall(idx)))
        pick = [dates[int(len(dates) * f)] for f in (0.1, 0.3, 0.55, 0.8, 0.95)]
        n_items = n_cover = n_title = n_new = 0
        for d in pick:
            pg = get("https://%s/works/list/date/%s" % (host, d))
            tot = TOTAL.search(pg)
            items = parse(pg)
            for it in items:
                it["date"] = d
                it["site"] = name
                all_items.append(it)
                if nk(it["code"]) not in known:
                    n_new += 1
            n_items += len(items)
            n_cover += sum(1 for x in items if x["cover"])
            n_title += sum(1 for x in items if x["title"])
            time.sleep(0.3)
        tab.append((name, len(dates), len(pick), n_items, n_cover, n_title, n_new))
        print("%-12s 日期数=%-4d 抽查=%-2d 条=%-3d 封面=%-3d 标题=%-3d 库里没有的=%-3d" %
              (name, len(dates), len(pick), n_items, n_cover, n_title, n_new))
    except Exception as e:
        print("%-12s 失败 %s" % (name, str(e)[:70]))

dur = time.time() - t0
print("\n总请求 %d，用时 %.1fs" % (len(HOSTS) * 6, dur))
codes = [x["code"] for x in all_items]
print("抓回 %d 条，唯一番号 %d，封面 %d，标题 %d" %
      (len(codes), len(set(codes)), sum(1 for x in all_items if x["cover"]),
       sum(1 for x in all_items if x["title"])))
print("与现有库重复 %d，新增 %d" % (len(set(codes)) - sum(1 for c in set(codes) if nk(c) not in known),
                                   sum(1 for c in set(codes) if nk(c) not in known)))
dates_total = sum(r[1] for r in tab)
print("按抽查均值外推：全量约 %.0f 个日期页，预计 %.0f 条作品" %
      (dates_total, len(codes) / max(1, sum(r[2] for r in tab)) * dates_total))
print("全量抓取预计耗时 %.0f 分钟（串行，每页约 %.2fs）" % (dates_total * (dur / (len(HOSTS) * 6)) / 60, dur / (len(HOSTS) * 6)))
print("\n样本 5 条：")
for x in all_items[:5]:
    print("  %-12s %-10s %s %s" % (x["code"], x["date"], x["site"], x["title"][:38]))
