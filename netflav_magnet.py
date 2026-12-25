#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Netflav 磁力提取器
==================

背景：netflav 的磁力链接不显示在页面上，只藏在页面源码的 __NEXT_DATA__ JSON 里。
     这个脚本把番号搜出来、把磁力挖出来、按大小排好。

用法：
    python netflav_magnet.py CAWB-073
    python netflav_magnet.py CAWB-073 --copy        # 顺手复制第一个到剪贴板
    python netflav_magnet.py "彩月七緒"              # 也能按关键词搜
    python netflav_magnet.py CAWB-073 --no-proxy    # 不走代理（能直连时）
    python netflav_magnet.py CAWB-073 --json        # 输出 JSON，方便给别的脚本用

依赖：requests
"""

import argparse
import json
import re
import subprocess
import sys
import urllib.parse

import requests

SITE = "https://netflav5.com"
PROXY = "http://127.0.0.1:7897"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def log(msg):
    print(msg, file=sys.stderr)


_SESSION = None


def get_session(use_proxy=True):
    """复用连接：首次请求要 5s 握手，之后同一连接只要 0.2~0.5s"""
    global _SESSION
    if _SESSION is None:
        s = requests.Session()
        s.headers.update({"User-Agent": UA,
                          "Accept-Language": "zh-CN,zh;q=0.9"})
        if use_proxy:
            s.proxies = {"http": PROXY, "https": PROXY}
        _SESSION = s
    return _SESSION


def reset_session():
    global _SESSION
    try:
        if _SESSION is not None:
            _SESSION.close()
    except Exception:
        pass
    _SESSION = None


def warmup(use_proxy=True):
    """预热：先连一次，把 TCP/TLS 握手做掉"""
    try:
        get_session(use_proxy).get(SITE + "/", timeout=25)
        return True
    except Exception:
        reset_session()
        return False


def fetch(url, use_proxy=True, timeout=25, _retry=True):
    s = get_session(use_proxy)
    try:
        r = s.get(url, timeout=timeout)
        r.raise_for_status()
        return r.text
    except (requests.exceptions.ConnectionError,
            requests.exceptions.Timeout) as e:
        if _retry:
            reset_session()
            return fetch(url, use_proxy, timeout, _retry=False)
        raise e


def next_data(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError("页面结构变了：找不到 __NEXT_DATA__，站点可能改版")
    return json.loads(m.group(1))


def search(kw, use_proxy=True):
    url = f"{SITE}/search?keyword={urllib.parse.quote(kw)}"
    d = next_data(fetch(url, use_proxy))
    st = d["props"]["initialState"]
    docs = (st.get("search") or {}).get("docs") or []
    return docs


def video_detail(vid, use_proxy=True):
    d = next_data(fetch(f"{SITE}/video?id={urllib.parse.quote(str(vid))}", use_proxy))
    return d["props"]["initialState"]["video"]["data"]


def parse_size(s):
    """'5.81GB' -> 5.81*1024 MB，用于排序"""
    if not s:
        return 0.0
    m = re.match(r"([\d.]+)\s*([KMGT]B)", str(s).upper())
    if not m:
        return 0.0
    n, unit = float(m.group(1)), m.group(2)
    return n * {"KB": 1 / 1024, "MB": 1, "GB": 1024, "TB": 1024 * 1024}[unit]


def btih_of(src):
    m = re.search(r"btih:([a-zA-Z0-9]+)", src or "")
    return (m.group(1).lower() if m else None)


def collect(vid, code, use_proxy):
    """从详情页 + 相关推荐里把所有磁力收上来"""
    data = video_detail(vid, use_proxy)
    rows, seen = [], set()

    buckets = [("本条", data.get("magnets") or [])]
    for rk in ("related1", "related2"):
        for rel in (data.get(rk) or []):
            buckets.append((rel.get("code") or rel.get("uCode") or "", rel.get("magnets") or []))

    key = (code or "").upper().replace("-", "")
    for label, mgs in buckets:
        for m in mgs:
            src = m.get("src")
            if not src:
                continue
            h = btih_of(src)
            if not h or h in seen:
                continue
            # 番号匹配：磁力文件名或来源记录里带目标番号
            blob = ((m.get("title") or "") + " " + src + " " + str(label)).upper().replace("-", "")
            if key and key not in blob:
                continue
            seen.add(h)
            rows.append({
                "title": m.get("title") or "",
                "size": m.get("fileSize") or "",
                "date": m.get("lastUpdate") or "",
                "magnet": src,
                "_size_mb": parse_size(m.get("fileSize")),
            })

    rows.sort(key=lambda x: -x["_size_mb"])
    return rows


def fmt_table(rows):
    if not rows:
        return ("  （这个番号在 netflav 暂无磁力）\n"
                "  说明：磁力是按番号挂在记录上的，并非所有片源都有。\n"
                "  换个番号试，或者确认输入的是标准番号（如 CAWB-073 而不是标题）")
    out = []
    for i, r in enumerate(rows, 1):
        out.append(f"  [{i}] {r['title']}")
        out.append(f"      大小 {r['size'] or '?'}   更新 {r['date'] or '?'}")
        out.append(f"      {r['magnet']}")
    return "\n".join(out)


def copy_clip(text):
    try:
        p = subprocess.run(["clip"], input=text.encode("utf-16le"),
                           shell=True, timeout=5)
        return p.returncode == 0
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser(description="从 netflav 提取磁力链接")
    ap.add_argument("keyword", help="番号或关键词，如 CAWB-073")
    ap.add_argument("--no-proxy", action="store_true", help="不走本地代理")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--copy", action="store_true", help="复制第一条磁力到剪贴板")
    ap.add_argument("--limit", type=int, default=3, help="最多查几个搜索结果（默认 3）")
    args = ap.parse_args()

    use_proxy = not args.no_proxy
    kw = args.keyword.strip()

    log(f"搜索: {kw}")
    try:
        docs = search(kw, use_proxy)
    except requests.exceptions.ProxyError:
        log("代理连接失败。确认 Clash/NekoBox 在跑且端口是 7897，或加 --no-proxy")
        return 2
    except Exception as e:
        log(f"搜索失败: {type(e).__name__}: {e}")
        return 1

    if not docs:
        log("没有搜索结果。换个番号试试（有的站内编号和实际番号不一致）")
        return 1

    log(f"命中 {len(docs)} 条，逐条提取磁力…")
    all_rows = []
    for doc in docs[:args.limit]:
        code = doc.get("code") or ""
        vid = doc.get("videoId")
        title = (doc.get("title_zh") or doc.get("title") or "")[:70]
        if not vid:
            continue
        log(f"  → {code}  {title}")
        try:
            rows = collect(vid, code, use_proxy)
        except Exception as e:
            log(f"    提取失败: {type(e).__name__}: {e}")
            continue
        for r in rows:
            r["code"] = code
            r["video_title"] = title
        all_rows.extend(rows)

    # 全局去重
    uniq, seen = [], set()
    for r in all_rows:
        h = btih_of(r["magnet"])
        if h and h not in seen:
            seen.add(h)
            uniq.append(r)
    uniq.sort(key=lambda x: -x["_size_mb"])

    if args.json:
        for r in uniq:
            r.pop("_size_mb", None)
        print(json.dumps(uniq, ensure_ascii=False, indent=2))
        return 0

    print(f"\n{kw}  共 {len(uniq)} 个磁力\n" + "=" * 60)
    print(fmt_table(uniq))

    if uniq and args.copy:
        ok = copy_clip(uniq[0]["magnet"])
        print("\n" + ("✓ 第一条已复制到剪贴板" if ok else "× 复制失败，手动选中复制吧"))

    return 0


if __name__ == "__main__":
    sys.exit(main())
