#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Netflav 磁力查询 · 手机网页版
=============================

在电脑上跑这个，然后手机连同一个 WiFi，扫终端里的二维码即可打开。
不装 App、不用 root，加个「添加到主屏幕」就跟应用一样用。

启动：
    python netflav_server.py
    python netflav_server.py --no-proxy        # 电脑能直连时
    python netflav_server.py --port 8899

关闭：
    Ctrl + C

首次运行 Windows 可能弹防火墙提示，选「允许访问」，否则手机连不上。
"""

import argparse
import json
import os
import re
import socket
import sys
import time

import requests
from flask import Flask, jsonify, request, send_file

import netflav_magnet as NF

app = Flask(__name__)
BASE = os.path.dirname(os.path.abspath(__file__))

USE_PROXY = True
CACHE_TTL = 600
_cache = {}

IMG_ALLOW = (
    "dmm.co.jp", "cdn.sx", "imgur.com", "r18.com",
    "mgstage.com", "7mmtv.tv", "netflav.com",
)


def now():
    return time.time()


def cache_get(key):
    v = _cache.get(key)
    if v and now() - v[1] < CACHE_TTL:
        return v[0]
    return None


def cache_set(key, val):
    if len(_cache) > 300:
        _cache.clear()
    _cache[key] = (val, now())


@app.route("/")
def index():
    return send_file(os.path.join(BASE, "index.html"))


@app.route("/api/search")
def api_search():
    """输入番号 → 返回合并好的磁力列表"""
    code = (request.args.get("code") or "").strip()
    if not code:
        return jsonify(ok=False, error="没输入番号")

    ck = "q:" + code.upper()
    hit = cache_get(ck)
    if hit is not None:
        return jsonify(hit)

    try:
        docs = NF.search(code, USE_PROXY)
    except requests.exceptions.ProxyError:
        return jsonify(ok=False, error="代理没开。确认 Clash/NekoBox 在运行")
    except Exception as e:
        return jsonify(ok=False, error=f"搜索失败：{type(e).__name__}")

    if not docs:
        return jsonify(ok=True, items=[])

    items = []
    seen_btih = set()

    def one(doc):
        vid = doc.get("videoId")
        if not vid:
            return []
        try:
            return NF.collect(vid, doc.get("code") or code, USE_PROXY)
        except Exception:
            return []

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=3) as ex:
        all_rows = list(ex.map(one, docs[:3]))

    for doc, rows in zip(docs[:3], all_rows):
        dcode = doc.get("code") or code

        # 若严格匹配没结果，退一步：该详情页 related 里所有磁力都不要
        # （宁可空着，也不给错番号的磁力）

        magnets = []
        for r in rows:
            h = NF.btih_of(r["magnet"])
            if not h or h in seen_btih:
                continue
            seen_btih.add(h)
            magnets.append({
                "title": r.get("title") or "",
                "size": r.get("size") or "",
                "date": r.get("date") or "",
                "magnet": r["magnet"],
            })

        if not magnets and items:
            continue  # 同一番号的重复记录，且没有新磁力

        items.append({
            "code": dcode,
            "title": doc.get("title_zh") or doc.get("title") or "",
            "cover": doc.get("preview") or doc.get("preview_hp") or "",
            "magnets": magnets,
        })

    # 全都没有磁力时，只留第一条（避免罗列一堆空卡片）
    if items and not any(i["magnets"] for i in items):
        items = items[:1]

    payload = {"ok": True, "items": items}
    cache_set(ck, payload)
    return jsonify(payload)


@app.route("/api/thumb")
def api_thumb():
    """代理封面图（手机走代理不一定通，统一由电脑代取）"""
    u = request.args.get("u", "")
    if not u.startswith("http"):
        return "", 400
    host = re.sub(r"^https?://", "", u).split("/")[0].lower()
    if not any(host.endswith(d) for d in IMG_ALLOW):
        return "", 403

    ck = "img:" + u
    data = cache_get(ck)
    if data is None:
        try:
            proxies = {"http": NF.PROXY, "https": NF.PROXY} if USE_PROXY else None
            r = requests.get(u, timeout=15, proxies=proxies, headers={
                "User-Agent": NF.UA,
                "Referer": "https://netflav5.com/",
            })
            if r.status_code != 200:
                return "", 404
            data = (r.content, r.headers.get("Content-Type", "image/jpeg"))
        except Exception:
            return "", 404
        cache_set(ck, data)

    from io import BytesIO
    return send_file(BytesIO(data[0]), mimetype=data[1], max_age=86400)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def show_qr(url):
    try:
        import qrcode
        qr = qrcode.QRCode(border=1, box_size=1)
        qr.add_data(url)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
        return True
    except Exception:
        return False


def main():
    global USE_PROXY
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--no-proxy", action="store_true")
    args = ap.parse_args()
    USE_PROXY = not args.no_proxy

    ip = lan_ip()
    url = f"http://{ip}:{args.port}"

    print()
    print("  " + "=" * 46)
    print("   磁力查询 · 手机版已启动")
    print("  " + "=" * 46)
    print()
    print(f"   手机浏览器打开：  {url}")
    print()
    print("   ※ 手机要和这台电脑连同一个 WiFi")
    print("   ※ 首次运行可能弹防火墙提示，选「允许」")
    print("   ※ 关闭服务：按 Ctrl+C")
    print()

    if show_qr(url):
        print("   扫码直接打开 ↑")
    print()

    app.run(host="0.0.0.0", port=args.port, threaded=True,
            debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
