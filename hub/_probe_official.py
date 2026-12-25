# -*- coding: utf-8 -*-
"""官网按日归档可行性探测（只读，不写任何库）
对 9 个厂牌依次：
  1) 抓 /works/date 索引，看能枚举出多少个发售日、覆盖年份区间
  2) 抓其中一个日期页，数作品条数、检查番号/封面/演员/发售日是否齐
全部走 127.0.0.1:7897 代理，串行礼貌抓取。
"""
import re, time, urllib.request, gzip, io

PROXY = "http://127.0.0.1:7897"
HOSTS = [("s1s1s1.com", "S1"), ("ideapocket.com", "IdeaPocket"), ("www.moodyz.com", "MOODYZ"),
         ("www.madonna-av.com", "Madonna"), ("attackers.net", "ATTACKERS"), ("dasdas.jp", "DasD"),
         ("honnaka.jp", "本中"), ("fitch-av.com", "Fitch"), ("muku.tv", "Muku")]

op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
op.addheaders = [("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"),
                 ("Accept-Encoding", "gzip")]

DATELINK = re.compile(r"/works/list/date/(\d{4}-\d{2}-\d{2})")
DETAIL = re.compile(r"/works/detail/([A-Za-z0-9]+)")
COVER = re.compile(r"https://[a-z0-9.\-]+/[^\"'\s]+\.(?:jpg|webp)")
ACTRESS = re.compile(r"/actress/detail/(\d+)")


def get(url, timeout=20):
    r = op.open(url, timeout=timeout)
    raw = r.read()
    if r.headers.get("Content-Encoding") == "gzip":
        raw = gzip.decompress(raw)
    return r.geturl(), raw.decode("utf-8", "replace")


print("%-22s %-6s %-8s %-16s %-16s %s" % ("host", "状态", "日期数", "最早", "最晚", "说明"))
rows = []
for host, name in HOSTS:
    try:
        url, html = get("https://%s/works/date" % host)
        dates = sorted(set(DATELINK.findall(html)))
        if not dates:
            rows.append((name, host, 0, "", "", "无 /works/date 归档（302→%s）" % url))
            print("%-22s %-6s %-8s %-16s %-16s %s" % (host, "无索引", 0, "-", "-", "可能重定向到 " + url[:40]))
            continue
        rows.append((name, host, len(dates), dates[0], dates[-1], ""))
        print("%-22s %-6s %-8d %-16s %-16s" % (host, "OK", len(dates), dates[0], dates[-1]))
        time.sleep(0.4)
    except Exception as e:
        print("%-22s %-6s %s" % (host, "失败", str(e)[:60]))

print("\n=== 抽查：每个厂牌取自己的一个日期页，数条目与字段 ===")
for host, name in HOSTS:
    try:
        _, html = get("https://%s/works/date" % host, 20)
        dates = sorted(set(DATELINK.findall(html)))
        if not dates:
            continue
        # 取中间偏后的日期（更可能是常规发售日，不是预售）
        d = dates[len(dates) // 2]
        _, page = get("https://%s/works/list/date/%s" % (host, d), 20)
        codes = sorted(set(DETAIL.findall(page)))
        covers = COVER.findall(page)
        acts = set(ACTRESS.findall(page))
        print("%-12s %s 条目=%-3d 去重番号=%-3d 封面=%-3d 演员链接=%d" %
              (name, d, len(DETAIL.findall(page)), len(codes), len(covers), len(acts)))
        time.sleep(0.4)
    except Exception as e:
        print("%-12s 失败 %s" % (name, str(e)[:60]))
