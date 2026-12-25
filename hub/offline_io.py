# -*- coding: utf-8 -*-
"""读 app-android/assets/offline.js —— 三种写法都得吃，别各写一份。

为什么单独成一个模块：offline.js 有过三代格式，history 如下：

  1. make_offline.py（榜单那 2571 条）
     window.__OFFLINE={....};
  2. build_offline()（hub 合并导出）
     window.__OFFLINE={....};
  3. make_builtin.py（全量 3.5 万条，2026-12-13 起）
     window.__OFFLINE=JSON.parse('....');

第 3 代是为了让手机 WebView 别逐 token 解析 9.6MB 的对象字面量（实测 2 秒+）。
代价是内容变成 JS 单引号字符串，里面 \\ 和 \\' 都被转义过，
老代码那种「找第一个 { 到最后一个 } 再 json.loads」的做法会直接抛异常。

之前 source_hub / _crawl_detail / _crawl_fc2 各自写了一份这个解析，
结果一份改成新格式，另外两份就静默返回空 —— 爬虫以为"库是空的"，
把 3.5 万条全部重爬。所以统一到这里。
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OFFLINE_JS = os.path.abspath(os.path.join(HERE, "..", "app-android", "assets", "offline.js"))


def js_unescape(raw):
    """还原 JS 单引号字符串的字面内容。

    只需要覆盖我们自己会产出的转义（\\\\ 、\\' 、\\u2028 、\\u2029），
    但常见转义一并认了，免得别人手改 offline.js 写个 \\n 就整个解析失败。
    """
    out, i, n = [], 0, len(raw)
    while i < n:
        ch = raw[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            break
        e = raw[i]
        i += 1
        if e == "u":
            try:
                out.append(chr(int(raw[i:i + 4], 16)))
                i += 4
            except ValueError:
                out.append("u")
        elif e == "x":
            try:
                out.append(chr(int(raw[i:i + 2], 16)))
                i += 2
            except ValueError:
                out.append("x")
        elif e == "n":
            out.append("\n")
        elif e == "t":
            out.append("\t")
        elif e == "r":
            out.append("\r")
        else:
            out.append(e)
    return "".join(out)


def read_payload(path=None):
    """offline.js（或纯 JSON）→ dict。认不出来就返回 None，绝不抛异常。"""
    path = path or OFFLINE_JS
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            txt = f.read()
        i = txt.find("window.__OFFLINE")
        if i < 0:
            i = 0
        j = txt.find("JSON.parse", i)
        k = txt.find("{", i)
        # 新格式：JSON.parse('...') 出现在第一个 { 之前
        if j >= 0 and (k < 0 or j < k):
            q = txt.find("'", j)
            if q < 0:
                return None
            p, buf = q + 1, []
            while p < len(txt):
                ch = txt[p]
                if ch == "\\":                     # 成对吞掉，别让 \' 提前收尾
                    buf.append(txt[p:p + 2])
                    p += 2
                    continue
                if ch == "'":
                    break
                buf.append(ch)
                p += 1
            return json.loads(js_unescape("".join(buf)))
        # 老格式：直接就是 JSON，取第一个 { 到最后一个 }
        if k < 0:
            return None
        return json.loads(txt[k:txt.rfind("}") + 1])
    except Exception:                              # noqa: BLE001
        return None


def read_pool(path=None):
    """只要 pool 数组，拿不到就返回 []"""
    d = read_payload(path)
    if not d:
        return []
    return d.get("pool") or []
