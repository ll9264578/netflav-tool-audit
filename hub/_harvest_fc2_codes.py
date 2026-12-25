# -*- coding: utf-8 -*-
"""从 sukebei 捞 FC2 番号 → fc2_codes.txt

为什么需要这个：
  FC2 官方 `/search/`（609,472 件的总表）现在对本机代理的出口 IP 返回「ログイン FC2」
  登录墙，列表页拿不到了；但 `/article/<id>/` 详情页仍然正常（322KB，販売日/タグ都在）。
  所以番号发现改走 sukebei，字段补全仍走 FC2 官方详情页。

用法：
  python _harvest_fc2_codes.py --pages 20
  python _harvest_fc2_codes.py --pages 60 --sort id   # 按 id 倒序往回翻
"""
import argparse
import gzip
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PROXY = "http://127.0.0.1:7897"
OUT = os.path.join(HERE, "fc2_codes.txt")
SK = "https://sukebei.nyaa.si"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

CODE = re.compile(r"FC2[\s\-_]*(?:PPV[\s\-_]*)?(\d{6,8})(?!\d)", re.I)

_tls = threading.local()


def opener():
    o = getattr(_tls, "op", None)
    if o is None:
        o = urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
        o.addheaders = [("User-Agent", UA), ("Accept-Encoding", "gzip")]
        _tls.op = o
    return o


def get(url, timeout=30, tries=3):
    last = None
    for _ in range(tries):
        try:
            r = opener().open(url, timeout=timeout)
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8", "replace")
        except Exception as e:                      # noqa: BLE001
            last = e
            time.sleep(1.2)
    raise last


def load(path):
    s = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                v = line.strip()
                if v.isdigit():
                    s.add(v)
    return s


def save(path, s):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for v in sorted(s):
            f.write(v + "\n")
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=20)
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--q", default="FC2-PPV")
    ap.add_argument("--sleep", type=float, default=0.6)
    args = ap.parse_args()

    have = load(OUT)
    n0 = len(have)
    t0 = time.time()
    empty = 0
    for pg in range(args.start, args.start + args.pages):
        url = "%s/?q=%s&c=0_0&f=0&s=id&o=desc&p=%d" % (SK, urllib.parse.quote(args.q), pg)
        try:
            h = get(url)
        except Exception as e:                      # noqa: BLE001
            print("  第 %d 页失败：%s" % (pg, str(e)[:60]), flush=True)
            continue
        codes = set(CODE.findall(h))
        new = len(codes - have)
        have |= codes
        if not codes:
            empty += 1
            if empty >= 3:
                print("  连续 3 页空，sukebei 这块到头了，停在第 %d 页" % pg, flush=True)
                break
        else:
            empty = 0
        print("  第 %-3d 页 番号 %-3d 新增 %-3d 累计 %d" % (pg, len(codes), new, len(have)),
              flush=True)
        time.sleep(args.sleep)

    save(OUT, have)
    print("\n[sukebei→FC2] 共 %d 个番号（本轮新增 %d），用时 %.1f 分钟 → %s"
          % (len(have), len(have) - n0, (time.time() - t0) / 60, OUT), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
