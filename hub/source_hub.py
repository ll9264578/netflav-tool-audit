#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
source_hub —— 电脑端番号站
==========================

干三件事：
  1. 抓 netflav 的分类/题材番号（比手机多抓几页）
  2. 抓 9 个厂牌官网的一手新作（S1 / MOODYZ / Madonna …）
  3. 起 HTTP 服务，手机 App 的「番号源 → 电脑」直接拉这份 JSON

用法：
    python source_hub.py                 # 抓一次 + 起服务（默认 8899）
    python source_hub.py --port 8899 --pages 6 --interval 180
    python source_hub.py --once          # 只抓一次写好文件，不起服务
    python source_hub.py --no-official   # 不抓厂牌官网（只留 netflav）
    python source_hub.py --no-proxy      # 不走本地代理
    python source_hub.py --token abc123  # 手机地址要带 ?t=abc123

手机端：App → 番号源 → 电脑 → 填 http://<电脑内网IP>:8899/codes.json → 刷新
（脚本启动时会把内网 IP 打印出来）
"""

import argparse
import gzip
import hashlib
import html
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

import magnet_store as MS

SITE = "https://netflav5.com"
PROXY = "http://127.0.0.1:7897"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import search_engine as SE   # noqa: E402  组合检索引擎（与 filter.js 语义对齐）
import offline_io as IO      # noqa: E402  offline.js 的统一解析（三代格式都吃）
OUT = os.path.join(HERE, "codes.json")
# 离线库默认写到 App 的 assets 里；下次打包 APK 就带上新数据
OFFLINE_OUT = os.path.abspath(os.path.join(HERE, "..", "app-android", "assets", "offline.js"))
EXPORT = None            # --export-offline 的值（None=不导出自动写文件，但 /offline.json 仍可用）
COLL = os.path.join(HERE, "collections.json")   # 手机推上来的个人收藏库
COV_DIR = os.path.join(HERE, "covers")           # 封面磁盘缓存（/cover 代理写这里）
OFFICIAL_DUMP = os.path.join(HERE, "official_dump.json")  # 9 厂牌官网归档（_crawl_official.py 写）
OFFICIAL_META = os.path.join(HERE, "official_meta.json")  # 官网作品的演员/题材（_crawl_detail.py 写）
FC2_META = os.path.join(HERE, "fc2_meta.json")            # FC2 真販売日/タグ/販売者/封面（_crawl_fc2.py 写）
# 热更新 UI：直接把 App 的 assets 目录用 /ui/ 吐给手机，改完重启 App 即生效
UI_DIR = os.path.abspath(os.path.join(HERE, "..", "app-android", "assets"))
UI_FILES = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
    "filter.js": "application/javascript; charset=utf-8",
    "store.js": "application/javascript; charset=utf-8",
    "src_adapter.js": "application/javascript; charset=utf-8",
    "offline.js": "application/javascript; charset=utf-8",
    # v2.9.5：磁力索引必须跟页面一起热更，否则页面是新的、MAGSET 还是旧包里的
    # （或者 404），首页「有磁力」数字和榜单筛选都会对不上。~285KB，代价可忽略。
    "magset.js": "application/javascript; charset=utf-8",
    "ui_version.txt": "text/plain; charset=utf-8",
}

# 离线库里 pool 行的分类位（与 make_offline.py 的前 4 位兼容）
SRC_BIT = {"hot": 1, "cen": 2, "unc": 4, "chi": 8, "off": 16, "gen": 32}
OFF_CATS = [("all", "全部"), ("trending", "热门"), ("censored", "有码"),
            ("uncensored", "无码"), ("chinese", "中文字幕"),
            ("off", "官网新作"), ("gen", "题材")]
CAT_BIT = {"trending": 1, "censored": 2, "uncensored": 4, "chinese": 8,
           "off": 16, "gen": 32}
OFF_LIMIT = 40000        # 库再大手机也塞得下，超过就丢最老的
# 曾经是 8000 —— 那时库里才 2-3 千条。现在全量 3.5 万，若照旧 8000 截断，
# 任何一次 --export-offline 都会把内置全量包砍回 8000 条（且不报错），下次打包就少两万七。
# 上限拉到 4 万，留出增量空间；真要超了，下面的截断按「日期新→旧」保留。 

CATS = [("hot", "热门", "trending", "/trending"),
        ("cen", "有码", "censored", "/censored"),
        ("unc", "无码", "uncensored", "/uncensored"),
        ("chi", "中文字幕", "chinese", "/chinese-sub")]

GENRES = ["巨乳", "美少女", "女大學生", "OL", "制服", "中出", "已婚婦女", "業餘"]

# 厂牌官网（同一套 up-timely CMS，列表页 /works/list/release）
OFFICIAL = [("s1s1s1.com", "S1"),
            ("ideapocket.com", "IdeaPocket"),
            ("www.moodyz.com", "MOODYZ"),
            ("www.madonna-av.com", "Madonna"),
            ("attackers.net", "ATTACKERS"),
            ("dasdas.jp", "DasD"),
            ("honnaka.jp", "本中"),
            ("fitch-av.com", "Fitch"),
            ("muku.tv", "Muku")]

JP_DATE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日")
OFF_DETAIL = re.compile(r'href="[^"]*/works/detail/([A-Za-z0-9]+)"')
OFF_TEXT = re.compile(r'<p class="text">([\s\S]*?)</p>')
OFF_IMG = re.compile(r'<img[^>]+(?:data-src|src)="([^"]+)"')
OFF_ALT = re.compile(r'alt="([^"]{6,})"')
TAG_RX = re.compile(r"<[^>]+>")

TOKEN = ""
TOKEN_FILE = os.path.join(HERE, "_token.txt")
_TS_NET = ipaddress.ip_network("100.64.0.0/10")

def _is_tailnet(ip):
    try:
        a = ipaddress.ip_address(str(ip).split("%")[0])
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        return a.is_loopback or a in _TS_NET
    except Exception:
        return False

def _load_or_make_token():
    t = ""
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            t = f.read().strip()
    except Exception:
        pass
    if not t:
        t = secrets.token_hex(16)
        try:
            with open(TOKEN_FILE, "w", encoding="utf-8") as f:
                f.write(t + "\n")
        except Exception:
            pass
    return t

def _auth_ok(handler, q):
    """本机回环 / Tailscale 网段免 token（手机经 Tailscale 访问不受影响）；其它来源要 ?t= 或 X-Token。"""
    if not TOKEN:
        return True
    if _is_tailnet(handler.client_address[0]):
        return True
    return (q.get("t") or [""])[0] == TOKEN or handler.headers.get("X-Token", "") == TOKEN

_lock = threading.Lock()
_state = {"at": 0, "items": [], "bySource": {}, "errors": []}

# 组合检索引擎的内存索引：数据一变（刷新 / 离线库重写）就重建。
# 2840 条重建约 30ms；命中缓存后单次查询 2ms 级，分面 60ms 级。
_IDX = {"key": None, "idx": []}


def _index_key():
    try:
        om = os.path.getmtime(OFFLINE_OUT)
    except OSError:
        om = 0
    try:
        cm = os.path.getmtime(OUT)
    except OSError:
        cm = 0
    try:
        gm = os.path.getmtime(OFFICIAL_DUMP)      # 官网档抓完就自动重建索引
    except OSError:
        gm = 0
    try:
        mm = os.path.getmtime(OFFICIAL_META)      # 演员/题材补全进度也在变
    except OSError:
        mm = 0
    try:
        fm = os.path.getmtime(FC2_META)           # FC2 补全进度
    except OSError:
        fm = 0
    try:
        # 10 分钟粒度：磁力涨了最多 10 分钟就进索引，
        # 又不至于爬虫每写一条磁力就把 0.4 秒的重建全干一遍。
        mmag = int(os.path.getmtime(MS.DB) // 600)
    except OSError:
        mmag = 0
    return (round(float(_state.get("at") or 0), 3), om, cm, gm, mm, fm, mmag,
            len(_state.get("items") or []))


def _load_official():
    """官网归档 + 演员/题材元数据，按归一番号贴在一起。没有文件就返回空"""
    items = []
    try:
        with open(OFFICIAL_DUMP, encoding="utf-8") as f:
            items = (json.load(f) or {}).get("items") or []
    except Exception:
        return []
    if not items:
        return []
    meta = {}
    try:
        with open(OFFICIAL_META, encoding="utf-8") as f:
            meta = json.load(f) or {}
    except Exception:
        meta = {}
    if meta:
        for it in items:
            m = meta.get(SE.norm_code(it.get("code")))
            if m:
                if m.get("a"):
                    it["actors"] = m["a"]
                if m.get("g"):
                    it["genres"] = m["g"]
    return items


_JUNK_TAG_RX = re.compile(r"^(?:header|footer|nav|menu|search|login|logout|sign)[A-Za-z_]*$", re.I)
_JUNK_TAGS = {"headerMyMenu", "headerSearchMenu", "login", "sign_up"}


def _clean_tags(ts):
    """FC2 详情页里抓标签时把导航元素的 id 也当成了タグ（headerMyMenu / login …），
    每个条目都带一遍，筛选面板里就冒出四个 5472 部的假题材。装载时统一丢掉。"""
    out = []
    for t in ts or []:
        s = str(t).strip()
        if not s or s in _JUNK_TAGS or _JUNK_TAG_RX.match(s):
            continue
        out.append(s)
    return out


def _load_fc2():
    """FC2 官方补全产物 → [{code,date,cover,tags,seller,title}]。没有就返回空"""
    try:
        with open(FC2_META, encoding="utf-8") as f:
            meta = json.load(f) or {}
    except Exception:
        return [], {}
    out = []
    for k, v in meta.items():
        if not isinstance(v, dict):
            continue
        out.append({"code": k, "date": v.get("date") or "", "cover": v.get("cover") or "",
                    "tags": _clean_tags(v.get("tags")), "seller": v.get("seller") or "",
                    "title": v.get("title") or ""})
    return out, meta


def _apply_fc2(idx, meta):
    """FC2 条目按官方字段覆盖：真販売日 / w600 封面 / タグ当题材 / 販売者当系列

    为什么要在 build 之后单独盖一遍：_merge 只填空缺、不覆盖已有值，
    而 FC2 老数据的日期是 netflav 收录日、封面是缩略图 —— 这两个恰恰是要被换掉的。
    """
    n = 0
    for e in idx:
        if not str(e["code"]).upper().startswith("FC2"):
            continue
        m = meta.get(e["_n"])
        if not isinstance(m, dict):
            continue
        if m.get("date"):
            e["date"] = m["date"][:10]
            e["dk"] = "rel"
        if m.get("cover"):
            e["cover"] = m["cover"]
        if m.get("tags"):
            tg = _clean_tags(m["tags"])
            if tg:
                e["genres"] = tg
        # 販売者刻意不写进 series：249 个卖家绝大多数只有 1~2 部作品，
        # 塞进系列维度会把 FC2 拆成几百个一次性标签，筛选面板全是噪音。
        # 卖家信息留在 fc2_meta.json 里，将来做「同卖家」入口再用。
        e["_hay"] = None
        n += 1
    return n


_LTX = {"at": 0.0, "m": {}}


def _load_ltx():
    """ltxlib 抓来的元数据（ltx_meta.json）→ {归一番号: {t,c,d,a}}

    为什么需要：ltx 那 860 条磁力里有 376 个番号是我们库里从没有的
    （200GANA/259LUXU 这类素人编号）。磁力入库后按「有磁力 ⟹ 可搜」必须
    补进索引，但补录原来只给个空壳（只有番号、没标题没封面），手机上就是
    一张点开才有的白卡。ltx 自己带着 JavDB 的标题/封面/发售日，顺手拿来填。
    """
    p = os.path.join(HERE, "ltx_meta.json")
    try:
        mt = os.path.getmtime(p)
    except OSError:
        _LTX["m"] = {}
        return {}
    if mt != _LTX["at"]:
        try:
            with open(p, encoding="utf-8") as f:
                _LTX["m"] = json.load(f) or {}
            _LTX["at"] = mt
        except Exception:                                     # noqa: BLE001
            return _LTX["m"]
    return _LTX["m"]


def _mag_codes():
    """磁力库里「确实有种子」的番号。搜得到才点得开，所以必须进索引。"""
    try:
        c = MS.conn()
        return [r[0] for r in c.execute(
            "SELECT code FROM magnets WHERE status='ok' AND n>0")]
    except Exception:                                          # noqa: BLE001
        return []


def _crawl_codes():
    """爬虫队列（codes 表）里的番号。排了队就必须能搜到。

    为什么必须补：索引由「离线库 + codes.json 抓取 + 官网档 + fc2_meta」拼成，
    FC2 那一路只读 fc2_meta.json 里已补全元数据的那批（约 1,799 个），
    而爬虫队列里有 6,563 个 FC2 —— 差出来的 4,764 个排着队、正在爬，
    手机却搜不到，成了悖论。补一句 SELECT 就全通了。
    """
    try:
        c = MS.conn()
        return [r[0] for r in c.execute("SELECT code FROM codes")]
    except Exception:                                          # noqa: BLE001
        return []


_MAGS = {"at": 0.0, "s": None}
_MAGS_LOCK = threading.Lock()


def mag_code_set():
    """有磁力番号的集合（60 秒缓存）。检索时「有磁力」条件要用它。"""
    now = time.time()
    with _MAGS_LOCK:
        if _MAGS["s"] is None or now - _MAGS["at"] >= 60:
            try:
                _MAGS["s"] = set(SE.norm_code(x) for x in _mag_codes())
            except Exception:                                  # noqa: BLE001
                _MAGS["s"] = set()
            _MAGS["at"] = now
        return _MAGS["s"]


_BARE_FC2 = re.compile(r"^\d{6,8}$")


def _merge_fc2_variants(idx):
    """FC2 番号统一显示成 FC2-3917388 这种形式。

    来历：早期爬虫按 200GANA 那套习惯存裸数字 3917388，后来 FC2 官网扩库改存
    FC2 前缀，同一部片于是进库两次 —— pool 里两张卡、磁力库 24,444 条纯重复。

    去重已经在 SE.build 里由归一键完成了（norm_code 现在把裸号映射成 FC2+数字），
    这里只负责把留下来的那条的显示名换成 FC2 前缀。必须换：裸号在手机上一排
    数字看不出是什么片，而且和 FC2-5018xxx 那批 2025 年新片的写法不一致。
    只动 6-8 位裸号：9 位的 081326001 是素人编号（MMDDYY_NNN），不是 FC2。
    """
    n = 0
    for e in idx or []:
        c = str(e.get("code") or "")
        if _BARE_FC2.match(c):
            e["code"] = "FC2-" + c
            e["_n"] = "FC2" + c
            e["series"] = "FC2"
            e["_hay"] = None
            n += 1
    return idx, n


def search_index():
    k = _index_key()
    if _IDX["key"] == k and _IDX["idx"]:
        return _IDX["idx"]
    base = read_offline_base(OFFLINE_OUT) or {}
    pool = base.get("pool") or []
    items = _state.get("items") or []
    if not items and os.path.exists(OUT):
        try:
            items = (json.load(open(OUT, encoding="utf-8")) or {}).get("items") or []
        except Exception:
            items = []
    official = _load_official()
    fc2, fc2_meta = _load_fc2()
    idx = SE.build(pool, items, official, fc2)
    idx, _fc2_merged = _merge_fc2_variants(idx)
    if _fc2_merged:
        print("[检索] FC2 双写法合并 %d 条（裸号 3917388 ↔ FC2-3917388）" % _fc2_merged)
    # 补录：磁力库里有种子的 + 爬虫队列里排着队的，都必须能搜到。
    # 不补第一个 → 「脱机磁力里明明有 7000 多个番号，搜其中一个却是空」；
    # 不补第二个 → 队列里 4,764 个 FC2 排着队爬、手机却搜不到。
    # 顺序有讲究：补录必须放在 _apply_fc2 之前，补进来的 FC2 空壳才能吃到官方元数据。
    added = 0
    try:
        have = set(e.get("_n") for e in idx)
        ltxx = _load_ltx()
        for code in _mag_codes() + _crawl_codes():
            if not code:
                continue
            k = SE.norm_code(code)
            if not k or k in have:
                continue
            have.add(k)
            if str(code).upper().startswith("FC2"):
                idx.append(SE.from_fc2({"code": code}))     # 显示成 FC2-5022229
            else:
                inf = ltxx.get(k) or {}
                if inf:                                     # 有元数据就别给空壳
                    idx.append(SE.from_official({
                        "code": code, "title": inf.get("t") or "",
                        "cover": inf.get("c") or "", "date": inf.get("d") or "",
                        "actors": inf.get("a") or []}))
                else:
                    idx.append(SE.from_official({"code": code}))  # 空壳：只有番号
            added += 1
    except Exception as ex:                                     # noqa: BLE001
        print("[检索] 番号补录失败：%s" % str(ex)[:60])
    patched = _apply_fc2(idx, fc2_meta) if fc2_meta else 0
    _IDX["key"] = k
    _IDX["idx"] = idx
    print("[检索] 索引重建：离线库 %d + 电脑源 %d + 官网档 %d + FC2 %d（覆盖 %d）"
          "+ 番号补录 %d → 去重后 %d 条"
          % (len(pool), len(items), len(official), len(fc2), patched, added, len(idx)))
    return idx


COVER_W = 600
_DMM_PT = (
    re.compile(r"^(?:https?:)?//[^/]*dmm\.co\.jp/pics_dig/(.+?)/([^/]+?)p[tsl]\.jpg(?:\?.*)?$", re.I),
    re.compile(r"^(?:https?:)?//pics\.dmm\.co\.jp/(.+?)/([^/]+?)p[tsl]\.jpg(?:\?.*)?$", re.I),
)


def fix_cover(u):
    """离线库封面：DMM 的 ps.jpg 只有 147×200，做卡片太糊，统一升级成
    awsimgsrc 的 pt.jpg?w=600（竖版单张原图）。pl.jpg 是横版拼贴，一并归到 pt。
    规则必须和 app-android/assets/src_adapter.js 的 fixCover、make_builtin.py
    的 fix_cover 完全一致 —— 它同时是手机本地封面缓存的 key。"""
    u = str(u or "").strip()
    if not u:
        return ""
    for pat in _DMM_PT:
        m = pat.match(u)
        if m:
            return "https://awsimgsrc.dmm.co.jp/pics_dig/%s/%spt.jpg?w=%d" % (
                m.group(1), m.group(2), COVER_W)
    if not re.search(r"\.(?:jpe?g|png|webp)$", u, re.I):
        u += ".jpg"
    return u


def read_offline_base(path):
    """把已有的 offline.js（或纯 JSON）读成 payload，作为合并底子。

    解析实现统一在 offline_io 里 —— offline.js 有三代格式（对象字面量 /
    JSON.parse 字符串 / 纯 JSON），分散实现过一次，改一份另两份就静默返回空。
    """
    return IO.read_payload(path)

def build_offline(items, at_str, base=None, limit=OFF_LIMIT):
    """hub 的 items 合并进已有离线库 → __OFFLINE 同构的 payload

    合并而不是覆盖：内置快照里的老番号是手机断网时的底子，
    每刷新一次就把它冲掉等于白内置。
    """
    pool, idx_of, added, merged = [], {}, 0, 0
    if base and isinstance(base.get("pool"), list):
        for r in base["pool"]:
            if not isinstance(r, list) or not r:
                continue
            r = (list(r) + [""] * 8)[:8]
            pool.append(r)
            idx_of[str(r[0]).upper().replace("-", "")] = len(pool) - 1

    for it in items:
        code = str(it.get("code") or "").upper().strip()
        if not code:
            continue
        k = code.replace("-", "")
        mask = 0
        for s in (it.get("srcs") or [it.get("src")]):
            mask |= SRC_BIT.get(str(s or ""), 0)
        title = re.sub(r"\s+", " ", str(it.get("title") or "")).strip()[:60]
        date = str(it.get("date") or "")[:10]
        cover = fix_cover(it.get("cover"))
        actors = [str(a) for a in (it.get("actors") or []) if a][:2]
        brand = str(it.get("site") or it.get("srcName") or "")
        try:
            views = int(it.get("views") or 0)
        except Exception:
            views = 0
        i = idx_of.get(k)
        if i is None:
            pool.append([code, title, views, date, cover, actors, brand, mask])
            idx_of[k] = len(pool) - 1
            added += 1
        else:
            r = pool[i]
            r[7] = int(r[7] or 0) | mask
            if not r[1] and title:
                r[1] = title
            if not r[2] and views:
                r[2] = views
            if not r[3] and date:
                r[3] = date
            if not r[4] and cover:
                r[4] = cover
            if not r[5] and actors:
                r[5] = actors
            if not r[6] and brand:
                r[6] = brand
            merged += 1

    if len(pool) > limit:
        keep = sorted(range(len(pool)),
                      key=lambda i: (str(pool[i][3] or ""), int(pool[i][2] or 0)),
                      reverse=True)[:limit]
        keep.sort()
        pool = [pool[i] for i in keep]
        idx_of = {str(r[0]).upper().replace("-", ""): i for i, r in enumerate(pool)}

    cats = []
    for key, name in OFF_CATS:
        if key == "all":
            idx = list(range(len(pool)))
        else:
            bit = CAT_BIT[key]
            idx = [i for i, r in enumerate(pool) if int(r[7] or 0) & bit]
        idx.sort(key=lambda i: (-int(pool[i][2] or 0), str(pool[i][3] or "")))
        cats.append({"k": key, "n": name, "idx": idx})

    return {"at": at_str, "site": SITE, "n": len(pool), "cats": cats, "pool": pool,
            "_added": added, "_merged": merged}


def export_offline(items, at_ts=None, path=None):
    """写出一份 assets/offline.js（下次打包带上），同时返回 payload 给 /offline.json"""
    path = path or OFFLINE_OUT
    at_str = time.strftime("%Y-%m-%d %H:%M", time.localtime(at_ts or time.time()))
    base = read_offline_base(path)
    if base is None and os.path.abspath(path) != os.path.abspath(OFFLINE_OUT):
        base = read_offline_base(OFFLINE_OUT)      # 自定义路径时也把内置快照带上
    payload = build_offline(items, at_str, base)
    js = ("/* 离线番号库 · 生成于 %s · %d 条 · 由 source_hub 合并导出（含内置快照历史） */\n"
          "window.__OFFLINE=" % (at_str, payload["n"]))
    js += json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";\n"
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(js)
    return {"path": path, "n": payload["n"], "at": at_str,
            "size": len(js.encode("utf-8")), "added": payload.pop("_added"),
            "merged": payload.pop("_merged"), "payload": payload}


def session():
    s = requests.Session()
    # 忽略系统/环境里的 http_proxy（有些终端会注入一个失效的代理地址，
    # 会让所有请求 5 秒内全部 Max retries exceeded），只认下面显式指定的
    s.trust_env = False
    s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9",
                      "Referer": SITE + "/"})
    if PROXY:
        s.proxies = {"http": PROXY, "https": PROXY}
    return s


def fetch(s, url, timeout=15):
    r = s.get(url, timeout=timeout)
    r.raise_for_status()
    if "__NEXT_DATA__" not in r.text:
        raise RuntimeError("页面结构变了")
    return r.text


def state_of(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1))["props"]["initialState"] or {}


def norm_code(c):
    c = str(c or "").strip()
    m = re.match(r"^fc2[\s\-_]*ppv[\s\-_]*(\d{5,8})$", c, re.I)
    if m:
        return "FC2-" + m.group(1)
    u = c.upper().replace(" ", "-")
    if re.match(r"^[A-Z]{2,6}\d{2,5}$", u):
        return re.sub(r"^([A-Z]{2,6})(\d{2,5})$", r"\1-\2", u)
    if re.match(r"^\d{6}[_\-]\d{2,3}$", u):
        return u.replace("_", "-")
    return u


def actor_names(raw):
    """actors 混着 jp:/zh:/en: 前缀，有中日文名时丢英文"""
    if not raw:
        return []
    zh, ja, en, plain = [], [], [], []
    for a in raw:
        if isinstance(a, dict):
            a = a.get("name_zh") or a.get("name") or ""
        a = str(a).strip()
        if not a or a.lower() in ("amateur", "素人"):
            continue
        low = a.lower()
        if low.startswith("zh:"):
            zh.append(re.sub(r"^\w+[:：]", "", a).strip())
        elif low.startswith("jp:"):
            ja.append(re.sub(r"^\w+[:：]", "", a).strip())
        elif low.startswith(("en:", "cn:", "ko:")):
            en.append(re.sub(r"^\w+[:：]", "", a).strip())
        else:
            plain.append(a)
    seq = zh + plain + ja
    if not any(re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", x) for x in seq):
        seq = en
    out, seen = [], set()
    for a in seq:
        k = a.replace(" ", "").lower()
        if k and k not in seen:
            seen.add(k)
            out.append(a)
    return out[:3]


def one_doc(x, src_id, src_name):
    code = norm_code(x.get("code") or x.get("uCode"))
    if not code or not x.get("videoId"):
        return None
    cover = x.get("preview") or x.get("preview_hp") or ""
    if cover.startswith("data:"):
        cover = x.get("preview_hp") or ""
    if cover.startswith("data:"):
        cover = ""
    cover = (cover.replace("awsimgsrc.dmm.co.jp/pics_dig/", "pics.dmm.co.jp/")
                  .replace("pl.jpg", "ps.jpg"))
    return {"code": code, "title": x.get("title_zh") or x.get("title") or "",
            "cover": cover, "date": (x.get("sourceDate") or "")[:10],
            "videoId": x.get("videoId"), "views": x.get("views") or 0,
            "hasMagnets": bool(x.get("hasMagnets")), "actors": actor_names(x.get("actors")),
            "src": src_id, "srcName": src_name}


def parse_official(h, site_name):
    """从厂牌官网的 /works/list/release 页里抠新作。

    页面是按「2026年12月10日発売」分组的块，所以先记下每个日期出现的位置，
    再给每个作品链接回填它前面最近的日期。
    """
    h = h or ""
    marks = [(m.start(), "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3))))
             for m in JP_DATE.finditer(h)]
    out, seen = [], set()
    for m in OFF_DETAIL.finditer(h):
        code = norm_code(m.group(1))
        if not code or code in seen:
            continue
        date = ""
        for pos, d in marks:
            if pos < m.start():
                date = d
            else:
                break
        seg = h[m.start():m.start() + 2200]
        img = OFF_IMG.search(seg)
        title = ""
        tt = OFF_TEXT.search(seg)
        if tt:
            title = html.unescape(TAG_RX.sub("", tt.group(1)))
        if not title:
            alt = OFF_ALT.search(seg)
            title = html.unescape(alt.group(1)) if alt else ""
        seen.add(code)
        out.append({"code": code,
                    "title": re.sub(r"\s+", " ", title).strip()[:80],
                    "cover": html.unescape(img.group(1)) if img else "",
                    "date": date,
                    "site": site_name})
    return out


def scrape_official(log=print, workers=4):
    """并发抓 9 个厂牌的发售列表，返回 (items, by_source, errors)"""
    from concurrent.futures import ThreadPoolExecutor

    def one(rec):
        host, name = rec
        try:
            s = session()
            s.headers["Accept-Language"] = "ja,en;q=0.9"
            r = s.get("https://%s/works/list/release" % host, timeout=20)
            r.raise_for_status()
            got = parse_official(r.text, name)
            return name, got, None
        except Exception as e:
            return name, [], "%s: %s" % (name, e)

    by_source, errors, all_items = {}, [], []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for name, got, err in ex.map(one, OFFICIAL):
            if err:
                errors.append(err)
            for x in got:
                x.update({"src": "off", "srcName": name, "views": 0,
                          "hasMagnets": False, "actors": [], "videoId": ""})
            by_source[name] = {"name": name, "count": len(got)}
            all_items += got
            log("  %-11s %d 条%s" % (name, len(got), "" if not err else "  [打不开]"))
    log("  %-11s %d 条（%d 个厂牌）" % ("官网合计", len(all_items), len(OFFICIAL) - len(errors)))
    return all_items, by_source, errors


def scrape(pages=6, genre_pages=1, log=print, official=True):
    s = session()
    by_source, errors = {}, []
    all_items = []

    def pull(src_id, src_name, key, url, page_attr="page"):
        got = []
        for p in range(1, pages + 1):
            try:
                u = url if p == 1 else ("%s%s%s=%d" % (url, "&" if "?" in url else "?", page_attr, p))
                st = state_of(fetch(s, u)).get(key) or {}
                docs = st.get("docs") or []
                if not docs:
                    break
                for x in docs:
                    d = one_doc(x, src_id, src_name)
                    if d:
                        got.append(d)
            except Exception as e:
                errors.append("%s p%d: %s" % (src_name, p, e))
                break
        log("  %-6s %d 条" % (src_name, len(got)))
        return got

    for sid, name, key, path in CATS:
        items = pull(sid, name, key, SITE + path)
        by_source[sid] = {"name": name, "count": len(items)}
        all_items += items

    gen_all = []
    for g in GENRES:
        try:
            u = SITE + "/all?genre=" + urllib.parse.quote(g)
            st = state_of(fetch(s, u)).get("all") or {}
            docs = st.get("docs") or []
            for x in docs:
                d = one_doc(x, "gen", "题材")
                if d:
                    d["genres"] = [g]
                    gen_all.append(d)
        except Exception as e:
            errors.append("题材 %s: %s" % (g, e))
    log("  %-6s %d 条" % ("题材", len(gen_all)))
    by_source["gen"] = {"name": "题材精选", "count": len(gen_all)}
    all_items += gen_all

    if official:
        log("  --- 厂牌官网 ---")
        off_items, off_by, off_err = scrape_official(log=log)
        all_items += off_items
        by_source["off"] = {"name": "官网", "count": len(off_items),
                            "sites": off_by}
        errors += off_err

    # 去重：同番号合并来源、取更大热度
    book = {}
    for d in all_items:
        k = d["code"].upper().replace("-", "")
        cur = book.get(k)
        if not cur:
            d["srcs"] = [d.get("src")]
            book[k] = d
            continue
        cur["views"] = max(cur["views"], d.get("views") or 0)
        cur["hasMagnets"] = cur["hasMagnets"] or d.get("hasMagnets")
        if not cur.get("cover") and d.get("cover"):
            cur["cover"] = d["cover"]
        if not cur.get("site") and d.get("site"):
            cur["site"] = d["site"]
        src = d.get("src")
        if src and src not in cur.setdefault("srcs", []):
            cur["srcs"].append(src)
        if d.get("genres"):
            cur.setdefault("genres", [])
            for g in d["genres"]:
                if g not in cur["genres"]:
                    cur["genres"].append(g)
    # 官网新作排前面（按发售日倒序），netflav 的按热度倒序
    off = [x for x in book.values() if x.get("site")]
    nf = [x for x in book.values() if not x.get("site")]
    off.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
    nf.sort(key=lambda x: -int(x.get("views") or 0))
    items = off + nf
    return items, by_source, errors


def preflight(log=print):
    """先探一下站点通不通，省得卡在 25 秒超时上"""
    try:
        s = session()
        r = s.get(SITE + "/", timeout=8)
        if r.status_code >= 500:
            raise RuntimeError("HTTP %s" % r.status_code)
        return True
    except Exception as e:
        log("[!] 连不上 netflav（%s）" % str(e)[:80])
        log("    代理没开或节点不通时就会这样；Clash 换个节点再试，或加 --no-proxy")
        return False


def refresh(pages=6, log=print, official=True):
    t0 = time.time()
    log("[刷新] %s 开始抓取 …" % time.strftime("%H:%M:%S"))
    # 官网源走的是同一台代理，netflav 探不通不一定代表官网也断，
    # 所以只警告不拦；完全不抓官网时才直接放弃
    if not preflight(log) and not official:
        with _lock:
            _state["errors"] = ["站点连不上，检查代理/节点"]
        return False
    try:
        items, by_source, errors = scrape(pages=pages, log=log, official=official)
    except Exception as e:
        log("[刷新] 失败：%s" % e)
        with _lock:
            _state["errors"] = [str(e)]
        return False
    if not items:
        log("[刷新] 一个番号都没抓到，保留上一次的数据")
        with _lock:
            _state["errors"] = (errors or []) + ["本轮空结果，沿用上次数据"]
        return False
    # 合并而不是覆盖：残缺一轮不许把上一轮的数据冲掉
    merged = _merge_items(_state.get("items") or [], items)
    log("[刷新] 本轮 %d 条，合并后 %d 条" % (len(items), len(merged)))
    items = merged
    if not by_source:
        by_source = _state.get("bySource") or {}
    with _lock:
        _state.update({"at": time.time(), "items": items,
                       "bySource": by_source, "errors": errors})
    payload = {"updatedAt": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(_state["at"])),
               "source": SITE, "count": len(items),
               "bySource": by_source, "errors": errors,
               "items": items}
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, OUT)
    log("[刷新] 完成：%d 个番号，用时 %.1fs，落盘 %s" % (len(items), time.time() - t0, OUT))
    # 顺手把离线库导一份（--export-offline 才写文件；/offline.json 一直是现算的）
    if EXPORT:
        try:
            r = export_offline(items, _state["at"], EXPORT)
            with _lock:
                _state["offline"] = r["payload"]
            log("[离线] %d 条（新增 %d，更新 %d）→ %s，%.0f KB"
                % (r["n"], r["added"], r["merged"], r["path"], r["size"] / 1024.0))
        except Exception as e:
            log("[离线] 导出失败：%s" % e)
    if errors:
        log("[刷新] 有 %d 个分页/题材失败（不影响整体）" % len(errors))
    return True


_DZ = re.compile(r"^(.*?[A-Z])(0*)(\d+)$")


def _norm_code(c):
    """与 search_engine.norm_code / filter.js normCode 完全一致：
    去空格下划线横线转大写，并去掉数字段的前导零（SNOS-540 == snos00540）。"""
    s = re.sub(r"[\s_\-]", "", str(c or "").upper())
    m = _DZ.match(s)
    if m:
        return m.group(1) + str(int(m.group(3)))
    return s


def _merge_items(old_items, new_items):
    """按归一番号合并：新抓到的非空字段覆盖旧值，但不许把官网发售日冲掉。

    起因：refresh 之前是整份覆盖 codes.json，一次 --no-official 的抓取
    就会把 9 个厂牌的数据全部清空。合并比覆盖安全，也让增量抓取可行。
    """
    by, order = {}, []
    for it in list(old_items or []) + list(new_items or []):
        k = _norm_code(it.get("code"))
        if not k:
            continue
        cur = by.get(k)
        if cur is None:
            by[k] = dict(it)
            order.append(k)
            continue
        for f in ("title", "cover", "site", "videoId", "srcName"):
            if it.get(f):
                cur[f] = it[f]
        if it.get("actors"):
            cur["actors"] = it["actors"]
        if it.get("date"):
            off_new = it.get("src") == "off" or "off" in (it.get("srcs") or [])
            off_cur = "off" in (cur.get("srcs") or []) or cur.get("src") == "off"
            if off_new or not off_cur:
                cur["date"] = it["date"]
        srcs = set(cur.get("srcs") or ([cur["src"]] if cur.get("src") else []))
        srcs |= set(it.get("srcs") or ([it["src"]] if it.get("src") else []))
        cur["srcs"] = sorted(x for x in srcs if x)
        if not cur.get("src") and it.get("src"):
            cur["src"] = it["src"]
        cur["views"] = max(cur.get("views") or 0, it.get("views") or 0)
        cur["hasMagnets"] = bool(cur.get("hasMagnets") or it.get("hasMagnets"))
    return [by[k] for k in order]


def _load_existing():
    """启动时读回上一份 codes.json，避免「本轮没抓全＝把旧数据删掉」"""
    try:
        with open(OUT, encoding="utf-8") as f:
            d = json.load(f)
        items = d.get("items") or []
        if items:
            _state["items"] = items
            _state["bySource"] = d.get("bySource") or {}
            _state["at"] = time.time()
        return items
    except Exception:
        return []


SK = "https://sukebei.nyaa.si"          # 公开 BT 索引，RSS 直接给 infoHash
# 备用镜像：同一索引的备用域名，RSS 格式完全一致。主站 DNS 被污染/超时时自动换。
SK_MIRRORS = ["https://sukebei.nyaa.net"]
MAG_TTL = 600                            # 同一番号的磁力缓存 10 分钟，重复点卡片不打站
MAG_DISK_TTL = 6 * 3600                  # 盘里的结果 6 小时内直接复用（做种数不会几分钟就变）
_MAG = {"cache": {}, "lock": threading.Lock()}


# 磁力结果落盘改由 magnet_store（SQLite, magnet.sqlite）负责：
# 26k 个番号用 JSON 全量重写太慢也太脆，单条落盘更安全。
# 旧的 magnet_db.json 会在第一次访问时自动导入，不需要手工迁移。


def _sk_query(code):
    """番号 → (压平比对键, 搜索关键词)

    这里**不能**用 SE.norm_code：它会去掉数字段的前导零（MIHD-021 → MIHD21），
    而 sukebei 标题里写的是 MIHD-021，压平后是 MIHD021，去零就永远比不中了。
    """
    raw = str(code or "").strip()
    flat = re.sub(r"[\s\-_]", "", raw.upper())
    m = re.match(r"^FC2(?:PPV)?(\d{5,8})$", flat)
    if m:
        return "FC2" + m.group(1), "FC2-PPV-" + m.group(1)
    # 本机库里的番号是压平写法（ABF378），而 sukebei 标题几乎都写 ABF-378。
    # 直接拿压平写法去问，站方返回空，会被当成"无种"静默漏掉 —— 必须把横杠补回去。
    mm = re.match(r"^([A-Z]{2,6})(\d{1,6})$", flat)
    if mm:
        return flat, "%s-%s" % (mm.group(1), mm.group(2))
    return flat, (raw or flat)


def _title_has_code(title, key):
    """标题里番号写法五花八门（SDDE-771 / SDDE771 / SDDE_771），压平后比，末尾防 SSIS-001 撞 SSIS-0010"""
    up = str(title or "").upper()
    flat = re.sub(r"[\s\-_]", "", up)
    if key.startswith("FC2") and key[3:].isdigit():
        return bool(re.search(r"FC2[\s\-_]*(?:PPV[\s\-_]*)?" + key[3:] + r"(?!\d)", up))
    i = flat.find(key)
    if i < 0:
        return False
    if key[-1:].isdigit() and i + len(key) < len(flat) and flat[i + len(key)].isdigit():
        return False
    return True


def _xml_pick(item, tag):
    m = re.search(r"<" + tag + r"(?:\s[^>]*)?>(.*?)</" + tag + r">", item, re.S)
    if not m:
        return ""
    s = m.group(1)
    s = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", s, flags=re.S)
    return html.unescape(s).strip()


def magnet_search(code, force=False):
    """查一个番号在 sukebei 的全部磁力（多个版本：FHD / 破解 / 字幕…），按做种数和体积排

    三层缓存：内存 10 分钟 → 磁盘 6 小时（力哥说的：查过的东西必须留在电脑上）
    → 真去站上查。查不到/断网时，只要盘里有旧结果就先把旧的给出去，别让人空手。
    """
    key, q = _sk_query(code)
    if not key:
        return {"ok": False, "error": "番号是空的", "items": []}
    now = time.time()
    with _MAG["lock"]:
        hit = _MAG["cache"].get(key)
    if hit and not force and now - hit[0] < MAG_TTL:
        return dict(hit[1], cached=True)
    if not force:
        disk = MS.get(key)
        if disk and now - float(disk.get("ts") or 0) < MAG_DISK_TTL:
            res = {"ok": True, "code": key, "q": q, "count": len(disk.get("items") or []),
                   "site": "sukebei", "items": disk.get("items") or [],
                   "at": disk.get("at") or "", "cached": True, "fromDisk": True}
            with _MAG["lock"]:
                _MAG["cache"][key] = (now, res)
            return res

    # 主站 + 镜像逐个尝试，全部成功的结果合在一起（按 infoHash 去重在 _rows 里做）。
    # 某个域名被污染/超时不影响其他源；只要有一个通就往下走。
    s = session()
    bodies, errs = [], []
    # 查询词变体：标准带横杠写法优先（q），全空再退回压平写法兜底。
    # 有些站点/番号确实只认原写法，多试一轮避免把"写法不符"当成"无种"。
    qlist = [q]
    _flat = re.sub(r"[\s\-_]", "", str(code or "").upper())
    if _flat and _flat not in qlist:
        qlist.append(_flat)
    # 镜像只是同一份 nyaa 索引的另一个域名，不是互补的数据源。
    # 所以「主站已经给出答案」就必须收手：命中就 break，空结果（合法 RSS 但没 item）
    # 也 break —— 以前不 break，一个查不到的番号要把 1 主站 + 3 镜像挨个问一遍，
    # 每个卡 20 秒超时，单单"无种"这一档就能把整批拖成 18 小时（B 侧实测）。
    # 只有「连 RSS 都没拿到」（异常/被污染/超时）才继续问下一个域名。
    for qq in qlist:
        got_items = False
        for base in [SK] + SK_MIRRORS:
            base = base.rstrip("/")
            url = "%s/?page=rss&q=%s&c=0_0&f=0" % (base, urllib.parse.quote(qq))
            try:
                s.headers.update({"Referer": base + "/"})
                r = s.get(url, timeout=20)
                r.raise_for_status()
                if "<item" in r.text:
                    bodies.append(r.text)
                    got_items = True
                    break
                elif "<rss" in r.text:
                    bodies.append(r.text)
                    break
            except Exception as e:
                # 同一域名两个变体失败会各记一条，去重显示时只留域名
                errs.append("%s: %s" % (base.split("//")[-1], str(e)[:50]))
        if got_items:
            break
    if not bodies:
        old = MS.get(key)
        if old:
            print("[磁力] %s 所有源查询失败，用盘里的旧结果（%d 条）：%s"
                  % (key, len(old.get("items") or []), "; ".join(errs)[:80]))
            return {"ok": True, "code": key, "q": q, "count": len(old.get("items") or []),
                    "site": "sukebei", "items": old.get("items") or [],
                    "at": old.get("at") or "", "cached": True, "fromDisk": True, "stale": True}
        raise RuntimeError("; ".join(errs) if errs else "所有 BT 源都失败")

    def _rows(body, out=None):
        out = out if out is not None else []
        seen = {r["magnet"].split("btih:")[-1].split("&")[0].lower()
                for r in out if "btih:" in r.get("magnet", "")}
        for it in re.findall(r"<item>.*?</item>", body, re.S):
            title = _xml_pick(it, "title")
            h = _xml_pick(it, "nyaa:infoHash").lower()
            if not title or not re.match(r"^[a-f0-9]{32,40}$", h) or h in seen:
                continue
            if not _title_has_code(title, key):
                continue
            seen.add(h)
            size = _xml_pick(it, "nyaa:size")
            mb = 0
            sm = re.match(r"^([\d.]+)\s*([KMGT]i?B)$", size, re.I)
            if sm:
                mb = int(float(sm.group(1)) * {"K": 1 / 1024., "M": 1, "G": 1024., "T": 1024. * 1024}
                         .get(sm.group(2)[0].upper(), 1))
            out.append({
                "title": title,
                "size": size,
                "mb": mb,
                "date": _xml_pick(it, "pubDate")[:16],
                "seeders": int(_xml_pick(it, "nyaa:seeders") or 0),
                "magnet": "magnet:?xt=urn:btih:%s&dn=%s" % (h, urllib.parse.quote(title)),
            })
        return out

    out = []
    for body in bodies:
        out = _rows(body, out)   # 增量合并，_rows 内的 seen 按 infoHash 去重
    if not out:
        # 精确搜不到时退一步：拿字母段在所有源再搜一遍，仍用 _title_has_code 卡住番号
        pref = re.match(r"^([A-Z]{2,6})", key)
        if pref and pref.group(1) != q:
            for base in [SK] + SK_MIRRORS:
                try:
                    r2 = s.get("%s/?page=rss&q=%s&c=0_0&f=0"
                               % (base.rstrip("/"), pref.group(1)), timeout=20)
                    if r2.ok:
                        out = _rows(r2.text, out)
                except Exception:
                    pass
    out.sort(key=lambda x: (-x["seeders"], -x["mb"]))
    res = {"ok": True, "code": key, "q": q, "count": len(out),
           "site": "sukebei", "items": out[:60], "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    with _MAG["lock"]:
        if len(_MAG["cache"]) > 800:
            _MAG["cache"].clear()
        _MAG["cache"][key] = (now, res)
    # 落盘：查过一次就永久留在这台电脑上（磁力是死的，番号不会变，只有做种数会动）
    try:
        MS.put(key, res["items"], res["at"], "ok" if res["items"] else "miss", ts=now)
    except Exception as e:                        # noqa: BLE001
        print("[磁力] 落盘跳过：%s" % e)
    return res


def _norm_mag(u):
    s = str(u or "").strip()
    m = re.search(r"urn:btih:([a-z0-9]+)", s, re.I)
    return ("bt:" + m.group(1).lower()) if m else s.lower()


def _merge_mags(a, b):
    """磁力取并集，按链接排序保证两端结果一致（不排序会来回重传）"""
    out, seen = [], {}
    for x in list(a or []) + list(b or []):
        if not x:
            continue
        if isinstance(x, str):
            u, n = x, ""
        else:
            u, n = x.get("u", ""), x.get("n", "")
        k = _norm_mag(u)
        if not k:
            continue
        if k in seen:
            if n and not seen[k]["n"]:
                seen[k]["n"] = str(n)
            continue
        rec = {"u": str(u), "n": str(n)}
        seen[k] = rec
        out.append(rec)
    out.sort(key=lambda z: z["u"])
    return out


def _merge_record(l, r):
    """与 App 里 store.js 的 mergeRecord 保持同一套规则：
    磁力/标签只增不减，备注/收藏按 upd 定胜负，upd 撞了用 dev 裁决"""
    lu, ru = int(l.get("upd") or 0), int(r.get("upd") or 0)
    r_win = ru > lu or (ru == lu and str(r.get("dev") or "") > str(l.get("dev") or ""))
    base = dict(r if r_win else l)
    other = l if r_win else r
    base["mags"] = _merge_mags(l.get("mags"), r.get("mags"))
    base["tags"] = sorted(set((l.get("tags") or []) + (r.get("tags") or [])))
    meta = dict(other.get("meta") or {})
    meta.update(base.get("meta") or {})
    base["meta"] = meta
    ats = [int(x.get("at") or 0) for x in (l, r) if int(x.get("at") or 0)]
    base["at"] = min(ats) if len(ats) == 2 else (ats[0] if ats else 0)
    base["seen"] = max(int(l.get("seen") or 0), int(r.get("seen") or 0))
    base["upd"] = max(lu, ru)
    return base


def merge_collections(local, remote):
    local = local or {}
    remote = remote or {}
    m = dict(local.get("m") or {})
    tomb = dict(local.get("tomb") or {})
    added = changed = removed = 0

    for k, t in (remote.get("tomb") or {}).items():
        t = int(t or 0)
        if k in m and int(m[k].get("upd") or 0) <= t:
            del m[k]
            removed += 1
        if t > int(tomb.get(k) or 0):
            tomb[k] = t

    for k, r in (remote.get("m") or {}).items():
        if not isinstance(r, dict) or not r.get("k"):
            continue
        if k in tomb and int(tomb[k]) >= int(r.get("upd") or 0):
            continue
        if k not in m:
            m[k] = r
            added += 1
            continue
        out = _merge_record(m[k], r)
        if out != m[k]:
            changed += 1
        m[k] = out

    seq = max(int(local.get("seq") or 0), int(remote.get("seq") or 0), int(time.time() * 1000))
    stat = {"added": added, "changed": changed, "removed": removed, "total": len(m)}
    return {"v": 1, "seq": seq, "m": m, "tomb": tomb}, stat


def read_collections():
    if not os.path.exists(COLL):
        return {"v": 1, "seq": 0, "m": {}, "tomb": {}}
    try:
        with open(COLL, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            raise ValueError("格式不对")
        d.setdefault("m", {})
        d.setdefault("tomb", {})
        return d
    except Exception as e:
        print("[收藏库] 读 %s 失败：%s，按空库处理" % (COLL, e))
        return {"v": 1, "seq": 0, "m": {}, "tomb": {}}


def write_collections(d):
    tmp = COLL + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, COLL)


# ---------- 手机脱机用的两份料 ----------

_MAGSNAP = {"at": 0.0, "d": None}
_STATS = {"at": 0.0, "d": None}          # /stats.json 缓存
_FACTS = {"at": 0.0, "d": None}          # 库统计共用快照（stats 与 magnet-db 同源）


def facts_snapshot():
    """/stats.json 与 /magnet-db.json 共用的同一份库统计（30 秒）。

    为什么要共用：两个端点各自调 MS.stats() 时，爬虫正好在写库，
    一个读到 7827、另一个读到 7829，看起来就像"数字不一致"。
    共用一份缓存，两个端点在一个 30 秒窗口里必然报同一个数。
    """
    now = time.time()
    if _FACTS["d"] is None or now - _FACTS["at"] >= 30:
        _FACTS["d"] = MS.stats()
        _FACTS["at"] = now
    return _FACTS["d"]


def mag_snapshot():
    """/mags.json 的现算内容，缓存 60 秒。

    dump_ok() 要把 2000 多行的 items JSON 全解一遍，频繁拉会白烧 CPU。
    磁力本身是死的（番号不会变），60 秒的新鲜度完全够。
    """
    now = time.time()
    if _MAGSNAP["d"] is not None and now - _MAGSNAP["at"] < 60:
        return _MAGSNAP["d"]
    d = MS.dump_ok()
    d["at"] = time.strftime("%Y-%m-%d %H:%M", time.localtime())
    _MAGSNAP["at"] = now
    _MAGSNAP["d"] = d
    return d


def _cov_count():
    """电脑端封面缓存张数（/cover 写盘的那些）"""
    try:
        n = 0
        for fn in os.listdir(COV_DIR):
            if fn.endswith(".tmp") or fn.endswith(".part"):
                continue
            n += 1
        return n
    except OSError:
        return 0


def stats_snapshot():
    """/stats.json —— 全站唯一数字出口，缓存 30 秒。

    规矩：任何页面/脚本要显示"总量"，只能读这里，不许自己再数一遍。
    以前 919 / 26912 / 25027 / 6692 / 6667 各说各话，就是因为每个地方
    用自己的口径数了一次；字段名还撞车（`codes` 在三个接口里三个意思）。
    名字统一成 works_* / magnet_count 之后，谁读都是同一个数。
    """
    now = time.time()
    if _STATS["d"] is not None and now - _STATS["at"] < 30:
        return _STATS["d"]
    st = facts_snapshot()
    try:
        total = len(search_index())
    except Exception:                                          # noqa: BLE001
        total = 0
    rep = _state.get("at") or 0
    d = {
        "ok": True,
        "schema": 2,
        # —— 番号口径 ——
        "works_total": total,              # 能搜到的作品（索引去重后）
        "works_in_crawl_list": st["codes"],  # 爬虫待查队列的长度（另一个口径，别混用）
        "works_queried": st["queried"],    # 已经查过磁力的
        "works_with_magnets": st["hit"],   # 其中确实有磁力的
        "works_miss": st["miss"],          # 明确没种
        "works_err": st["err"],            # 查询失败（下次会重试）
        "works_pending": max(0, st["codes"] - st["queried"]),
        # —— 磁力口径 ——
        "magnet_count": st["magnets"],     # 磁力条目总数（不是番号数！）
        # —— 封面 ——
        "covers_cached": _cov_count(),
        # —— 时间与体积 ——
        "updated_at": int(now),
        "updated_at_text": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "source_refreshed_at": (time.strftime("%Y-%m-%d %H:%M",
                                              time.localtime(rep)) if rep else ""),
        "db_size": st["size"],
    }
    _STATS["at"], _STATS["d"] = now, d
    return d


def cover_file(u):
    """把封面图下到磁盘并返回本地路径（→ (path, err)）。

    为什么要电脑代下：手机在国内直连 pics.dmm.co.jp 基本不通，
    而电脑有 Clash。手机只要连过电脑一次，图就能落到手机本地，
    以后电脑关机也有封面看。
    """
    u = (u or "").strip()
    if not u.lower().startswith("http"):
        return None, "不是 http 地址"
    h = hashlib.md5(u.encode("utf-8")).hexdigest()
    for ext in (".jpg", ".webp", ".png", ".gif"):
        p = os.path.join(COV_DIR, h + ext)
        if os.path.exists(p) and os.path.getsize(p) > 0:
            return p, ""
    try:
        os.makedirs(COV_DIR, exist_ok=True)
    except OSError as e:
        return None, "建不了缓存目录：%s" % e
    try:
        r = requests.get(u, timeout=25, headers={
            "User-Agent": UA,
            "Referer": "https://www.dmm.co.jp/",
            "Accept": "image/avif,image/webp,image/jpeg,image/*;q=0.8",
        })
        if not r.ok or not r.content:
            return None, "图床返回 %s" % r.status_code
        ct = (r.headers.get("Content-Type") or "").lower()
        ext = ".webp" if "webp" in ct else (".png" if "png" in ct else ".jpg")
        p = os.path.join(COV_DIR, h + ext)
        tmp = p + ".part"
        with open(tmp, "wb") as f:
            f.write(r.content)
        os.replace(tmp, p)
        return p, ""
    except Exception as e:                                  # noqa: BLE001
        return None, str(e)[:80]


class Handler(BaseHTTPRequestHandler):
    def _send(self, body, ctype="application/json; charset=utf-8", code=200, cache=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        gz = (len(data) > 1024 and not ctype.startswith("image/")
              and "gzip" in (self.headers.get("Accept-Encoding") or "").lower())
        if gz:
            data = gzip.compress(data, 6)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", cache or "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _apk_path(self):
        """最新一版 APK：优先 ../magnet-query-*.apk，其次 ../磁力查询-*.apk，按 mtime 取最新

        手机在同一个 Tailscale 网里打开 /apk 就能直装，省掉「传网盘→开网盘→下载」
        三步；也算给「尽量别重新下载 APK」留个后门。
        """
        root = os.path.dirname(HERE)
        cands = []
        try:
            for fn in os.listdir(root):
                if not fn.lower().endswith(".apk"):
                    continue
                p = os.path.join(root, fn)
                if os.path.isfile(p):
                    cands.append((os.path.getmtime(p), p))
        except OSError:
            pass
        if not cands:
            return None
        return max(cands)[1]

    def _send_apk(self):
        p = self._apk_path()
        if not p:
            return self._send(json.dumps({"error": "电脑上没找到 apk 文件"},
                                         ensure_ascii=False), code=404)
        try:
            with open(p, "rb") as f:
                data = f.read()
        except OSError as e:
            return self._send(json.dumps({"error": "读 apk 失败：%s" % e},
                                         ensure_ascii=False), code=500)
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.android.package-archive")
        self.send_header("Content-Length", str(len(data)))
        # 用纯英文回显文件名：中文名在部分安卓浏览器上会掉成乱码或 .bin
        self.send_header("Content-Disposition", 'attachment; filename="magnet-query-latest.apk"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)
        print("[APK] %s → %d B" % (os.path.basename(p), len(data)))

    def _ui_meta(self):
        """/ui.json：给 App 一个"现在有没有更新的界面"的答案。

        ver 取 UI_FILES 里**所有文件**的最新 mtime，不是只看 index.html。
        坑（2026-12-13 踩到）：以前只看 index.html，改了 filter.js / app.js /
        store.js 版本号纹丝不动，手机永远拉老文件，改完像没改。
        """
        ver = 0
        have = []
        for n in UI_FILES:
            p = os.path.join(UI_DIR, n)
            if not os.path.isfile(p):
                continue
            have.append(n)
            try:
                m = int(os.path.getmtime(p))
            except OSError:
                continue
            if m > ver:
                ver = m
        return {"ok": bool(ver), "ver": ver, "files": have,
                "at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ver or time.time()))}

    def _send_ui(self, name):
        """/ui/<file>：白名单取文件，不做路径拼接，天然没有目录穿越"""
        name = urllib.parse.unquote(name or "").lstrip("/")
        if name in ("", "/", "index.html"):
            name = "index.html"
        ctype = UI_FILES.get(name)
        if not ctype:
            return self._send(json.dumps({"error": "ui 文件不在白名单：%s" % name},
                                         ensure_ascii=False), code=404)
        p = os.path.join(UI_DIR, name)
        try:
            with open(p, "rb") as f:
                data = f.read()
        except OSError as e:
            return self._send(json.dumps({"error": "读不到 %s：%s" % (name, e)},
                                         ensure_ascii=False), code=500)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        # 热更新必须不缓存：手机上换了界面要立刻看到
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(data)

    def _search(self, q):
        """组合检索 + 分页。参数全部走 query string，幂等、可缓存、能直接贴浏览器调

        page=1&size=30&sort=date&q=&qm=fuzzy|exact
        &series=S1,MOODYZ&actors=..&genres=..&tags=censored,sub&quality=HD
        &dateFrom=2024-01-01&dateTo=2026-12-31&nf=1(不带分面)
        size=0 只返回 total/pages/facets，不返回条目（筛选面板实时计数用）
        """
        def one(k, d=""):
            return (q.get(k) or [d])[0]

        def multi(k):
            out = {}
            for part in (q.get(k) or []):
                for v in str(part).split(","):
                    v = v.strip()
                    if v:
                        out[v] = True
            return out

        st = {
            "q": one("q"), "qMode": one("qm", "fuzzy"),
            "series": multi("series"), "actors": multi("actors"),
            "genres": multi("genres"), "tags": multi("tags"),
            "quality": multi("quality"), "years": multi("years"),
            "dateFrom": one("dateFrom"), "dateTo": one("dateTo"),
            "sort": one("sort", "date"),
            # 两个资源开关：mag=1 只看有磁力的，cov=1 只看带封面地址的
            "magOnly": one("mag") in ("1", "true", "on"),
            "covOnly": one("cov") in ("1", "true", "on"),
        }
        try:
            page = int(one("page", "1"))
        except ValueError:
            page = 1
        try:
            size = int(one("size", "30"))
        except ValueError:
            size = 30
        size = max(0, min(size, 120))

        t0 = time.time()
        idx = search_index()
        SE.set_mag_set(mag_code_set())      # 「有磁力」条件依赖它
        r = SE.query(idx, st, page=page, size=size)
        body = {
            "ok": True, "total": r["total"], "page": r["page"], "size": r["size"],
            "pages": r["pages"], "hasMore": r["hasMore"],
            "asOf": time.strftime("%Y-%m-%d %H:%M",
                                  time.localtime(_state.get("at") or time.time())),
            "items": [SE.slim(x) for x in r["items"]],
        }
        # 分面只在第一页算：O(维度数×N)，没必要每翻一页都算一遍
        if r["page"] == 1 and one("nf") != "1":
            body["facets"] = SE.facets(idx, st)
        body["tookMs"] = round((time.time() - t0) * 1000, 1)
        return self._send(json.dumps(body, ensure_ascii=False, separators=(",", ":")))

    def do_GET(self):
        path = self.path.split("?")[0]
        q = urllib.parse.parse_qs(self.path.split("?")[1] if "?" in self.path else "")
        if not _auth_ok(self, q):
            return self._send(json.dumps({"error": "token 不对（仅 Tailscale 内网免 token，其它来源带 ?t=）"},
                                         ensure_ascii=False), code=403)
        if path in ("/", "/index.html"):
            ip = lan_ip()
            tail = "/codes.json" + ("?t=" + TOKEN if TOKEN else "")
            oft = "/offline.json" + ("?t=" + TOKEN if TOKEN else "")
            # 首页只读 /stats.json 的同一份数字，绝不自己再数一遍 —— 否则
            # 又是"首页说一个数、App 说另一个数"的老毛病。
            s = stats_snapshot()
            return self._send(
                "<h2>source_hub 在跑</h2><p>手机填这个地址：<b>http://%s:%d%s</b></p>"
                "<p>离线库整包：http://%s:%d%s（App 里点「从电脑更新离线库」会自动拼这个）</p>"
                "<p>装最新 APK：http://%s:%d/apk（手机在同一 Tailscale 网里直接点，不用走网盘）</p>"
                "<p>可搜番号 <b>%d</b> 个 · 有磁力 <b>%d</b> 个番号 / <b>%d</b> 条磁力 · "
                "封面 <b>%d</b> 张</p>"
                "<p>手机缓存包：/full.json（番号池）· /mags.json（磁力包）· "
                "数字统一出口 /stats.json · 上次源刷新 %s</p>"
                % (ip, PORT, tail, ip, PORT, oft, ip, PORT,
                   s["works_total"], s["works_with_magnets"], s["magnet_count"],
                   s["covers_cached"], time.strftime("%H:%M:%S", time.localtime(
                       _state["at"] or time.time()))),
                "text/html; charset=utf-8")
        if path == "/codes.json":
            with _lock:
                items, at, by_source, errs = (_state["items"], _state["at"],
                                              _state["bySource"], _state["errors"])
            want = (q.get("src") or [""])[0]
            if want:
                items = [x for x in items if want in (x.get("srcs") or [x.get("src")])]
            body = json.dumps({
                "updatedAt": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)) if at else "",
                # count = 本次抓取到的条目数（不是全库！全库看 /stats.json 的 works_total）
                "count": len(items), "items_count": len(items),
                "bySource": by_source, "errors": errs, "items": items,
            }, ensure_ascii=False)
            return self._send(body)
        if path == "/search.json":
            return self._search(q)
        if path == "/magnet.json":
            code = (q.get("code") or [""])[0].strip()
            if not code:
                return self._send(json.dumps({"error": "要带 ?code=番号"}, ensure_ascii=False),
                                  code=400)
            force = (q.get("refresh") or [""])[0] in ("1", "true", "yes")
            try:
                res = magnet_search(code, force=force)
            except Exception as e:
                return self._send(json.dumps({"ok": False, "code": code,
                                              "error": "查磁力失败：%s" % e, "items": []},
                                             ensure_ascii=False), code=502)
            print("[磁力] %s → %d 条%s%s" % (res.get("code") or code, res.get("count") or 0,
                                            "（缓存）" if res.get("cached") else "",
                                            "（盘里旧结果）" if res.get("stale") else ""))
            return self._send(json.dumps(res, ensure_ascii=False))
        if path == "/stats.json":
            # 唯一数字出口。任何界面要显示"总量"都读这里，别自己数。
            return self._send(json.dumps(stats_snapshot(), ensure_ascii=False,
                                         separators=(",", ":")))
        if path == "/magnet-db.json":
            st = facts_snapshot()          # 与 /stats.json 同一份快照，保证同值
            # 旧字段保留给老客户端；新名字统一按 DATA_SCHEMA.md：
            # codes（旧，含义是"已查番号数"，容易被误读成全库）→ works_queried
            return self._send(json.dumps({"ok": True, "codes": st["queried"],
                                          "works_queried": st["queried"],
                                          "works_with_magnets": st["hit"],
                                          "magnet_count": st["magnets"],
                                          "magnets": st["magnets"], "stats": st},
                                         ensure_ascii=False))
        if path == "/offline.json":
            with _lock:
                items, at, cached = _state["items"], _state["at"], _state.get("offline")
            if cached is None:
                if not items:
                    return self._send(json.dumps({"error": "还没抓过，先在电脑上刷新一次"},
                                                 ensure_ascii=False), code=503)
                try:
                    cached = build_offline(items, time.strftime("%Y-%m-%d %H:%M",
                                                                time.localtime(at)),
                                           read_offline_base(OFFLINE_OUT))
                    for k in ("_added", "_merged"):
                        cached.pop(k, None)
                    with _lock:
                        _state["offline"] = cached
                except Exception as e:
                    return self._send(json.dumps({"error": "生成离线库失败：%s" % e},
                                                 ensure_ascii=False), code=500)
            return self._send(json.dumps(cached, ensure_ascii=False, separators=(",", ":")))
        if path == "/full.json":
            # 电脑全量库精简导出，给手机做离线缓存用。
            # 格式与离线库 pool 一致（紧凑数组），手机端直接喂 FILTER.build()。
            # 带 gzip 后约 1.4MB；带缓存，手机每次启动不必重拉。
            try:
                ents = search_index()   # SE.build() 返回 list[条目]
                if isinstance(ents, dict):
                    ents = ents.get("items") or list(ents.values())
                rows = []
                for e in ents:
                    if not isinstance(e, dict):
                        continue
                    code = str(e.get("code") or "")
                    if not code:
                        continue
                    mask = 0
                    if e.get("hot"): mask |= 1
                    if e.get("censored"): mask |= 2
                    if e.get("uncensored"): mask |= 4
                    if e.get("sub"): mask |= 8
                    acts = e.get("actors") or []
                    cover = str(e.get("cover") or "")
                    rows.append([
                        code,
                        str(e.get("title") or "")[:80],
                        int(e.get("views") or 0),
                        str(e.get("date") or "")[:10],
                        cover,
                        acts,
                        str(e.get("site") or e.get("series") or ""),
                        mask,
                    ])
                body = json.dumps({
                    "ok": True, "at": time.strftime("%Y-%m-%d %H:%M",
                                                     time.localtime(_state.get("at") or time.time())),
                    "count": len(rows), "works_total": len(rows), "pool": rows,
                }, ensure_ascii=False, separators=(",", ":"))
                return self._send(body, cache="public, max-age=3600")
            except Exception as e:
                return self._send(json.dumps({"error": "导出全量库失败：%s" % str(e)[:120]},
                                             ensure_ascii=False), code=500)
        if path == "/mags.json":
            try:
                d = mag_snapshot()
            except Exception as e:                          # noqa: BLE001
                return self._send(json.dumps({"error": "导出磁力失败：%s" % str(e)[:80]},
                                             ensure_ascii=False), code=500)
            # 别名：d["codes"] 是"有磁力的番号数"、d["n"] 是"磁力条数"，
            # 这俩名字在老客户端里已经在用，保留；新名字给新代码读。
            d["works_with_magnets"] = d.get("codes")
            d["magnet_count"] = d.get("n")
            return self._send(json.dumps(d, ensure_ascii=False, separators=(",", ":")))
        if path == "/cover":
            u = (q.get("u") or [""])[0]
            p, err = cover_file(u)
            if not p:
                return self._send(json.dumps({"ok": False, "u": u, "error": err},
                                             ensure_ascii=False), code=404)
            ext = p.rsplit(".", 1)[-1].lower()
            ct = {"webp": "image/webp", "png": "image/png",
                  "gif": "image/gif"}.get(ext, "image/jpeg")
            try:
                with open(p, "rb") as f:
                    data = f.read()
            except OSError as e:
                return self._send(json.dumps({"ok": False, "error": str(e)},
                                             ensure_ascii=False), code=500)
            return self._send(data, ct, cache="public, max-age=604800")
        if path == "/collections.json":
            with _lock:
                d = read_collections()
            m = d.get("m") or {}
            mags = sum(len((r or {}).get("mags") or []) for r in m.values())
            fav = sum(1 for r in m.values() if (r or {}).get("fav"))
            saved = ""
            if os.path.exists(COLL):
                saved = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(COLL)))
            return self._send(json.dumps({
                "ok": True, "count": len(m), "fav": fav, "magnets": mags,
                "savedAt": saved, "data": d,
            }, ensure_ascii=False))
        if path in ("/apk", "/apk/"):
            return self._send_apk()
        if path == "/ui.json":
            return self._send(json.dumps(self._ui_meta(), ensure_ascii=False))
        if path.startswith("/ui/"):
            return self._send_ui(path[4:])
        return self._send(json.dumps({"error": "not found"}), code=404)

    def do_POST(self):
        path = self.path.split("?")[0]
        q = urllib.parse.parse_qs(self.path.split("?")[1] if "?" in self.path else "")
        if not _auth_ok(self, q):
            return self._send(json.dumps({"error": "token 不对（仅 Tailscale 内网免 token，其它来源带 ?t=）"}, ensure_ascii=False), code=403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            n = 0
        raw = self.rfile.read(n) if n > 0 else b""
        if path != "/collections.json":
            return self._send(json.dumps({"error": "not found"}, ensure_ascii=False), code=404)
        try:
            remote = json.loads(raw.decode("utf-8") or "{}")
        except Exception as e:
            return self._send(json.dumps({"error": "JSON 解析失败：%s" % e}, ensure_ascii=False),
                              code=400)
        if not isinstance(remote, dict) or not isinstance(remote.get("m", {}), dict):
            return self._send(json.dumps({"error": "结构不对"}, ensure_ascii=False), code=400)
        with _lock:
            merged, stat = merge_collections(read_collections(), remote)
            write_collections(merged)
        print("[收藏库] 手机推来 %d 条 → 合并后 %d 条（新增 %d / 更新 %d / 删除 %d）"
            % (len(remote.get("m") or {}), stat["total"],
               stat["added"], stat["changed"], stat["removed"]))
        return self._send(json.dumps({"ok": True, "stat": stat, "data": merged},
                                     ensure_ascii=False))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def log_message(self, *a):
        pass


def lan_ip():
    try:
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sk.connect(("8.8.8.8", 80))
        ip = sk.getsockname()[0]
        sk.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _port_busy(port):
    """端口上是否已有服务在应答。

    不能只靠 bind 失败来判断：Windows 的 SO_REUSEADDR 允许第二个进程照样绑定
    同一个端口，于是"重复启动"看起来成功、实际两个实例抢一个端口。
    直接连一下最准：能连上就说明已经有人在服务了。
    """
    import socket as _s
    for host in ("127.0.0.1", "::1"):
        try:
            fam = _s.AF_INET6 if ":" in host else _s.AF_INET
            sk = _s.socket(fam, _s.SOCK_STREAM)
            sk.settimeout(0.6)
            try:
                if sk.connect_ex((host, port)) == 0:
                    return True
            finally:
                sk.close()
        except OSError:
            continue
    return False


def main():
    global PROXY, PORT, TOKEN, SITE, EXPORT
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--pages", type=int, default=6, help="每个分类抓几页")
    ap.add_argument("--interval", type=int, default=180, help="自动刷新间隔（分钟），0=只抓一次")
    ap.add_argument("--once", action="store_true", help="只抓一次，不起服务")
    ap.add_argument("--no-proxy", action="store_true")
    ap.add_argument("--no-official", action="store_true", help="不抓厂牌官网")
    ap.add_argument("--skip-refresh", action="store_true",
                    help="跳过开局抓取，直接用现有数据起服务（代理不通又要开热更新时用）")
    ap.add_argument("--token", default="", help="给 /codes.json 加个口令，手机地址要带 ?t=")
    ap.add_argument("--site", default="", help="netflav 换域名了用它覆盖，如 netflav9.com")
    ap.add_argument("--export-offline", nargs="?", const="", default=None,
                    help="刷新后导出离线库 offline.js（不跟路径＝写到 app-android/assets）")
    args = ap.parse_args()

    PORT = args.port
    TOKEN = args.token.strip() or _load_or_make_token()
    if args.site.strip():
        SITE = args.site.strip().rstrip("/")
        if not SITE.lower().startswith(("http://", "https://")):
            SITE = "https://" + SITE
    if args.export_offline is not None:
        EXPORT = args.export_offline.strip() or OFFLINE_OUT
    if args.no_proxy:
        PROXY = None

    official = not args.no_official

    # 已经有实例在跑就立刻退出：否则会白抓一轮数据（覆盖 codes.json），
    # 还会和旧实例抢同一个端口，日志里看着像"崩了"
    if not args.once and _port_busy(PORT):
        print("\n[跳过] 端口 %d 上已经有 hub 在跑，本进程不重复启动。" % PORT)
        print("       要重启就先停掉旧的：双击 停止电脑番号站.bat，或任务管理器结束 python.exe\n")
        return 0

    _load_existing()
    if not args.skip_refresh:
        refresh(args.pages, official=official)
    else:
        print("[跳过抓取] 直接用磁盘上现有的 codes.json / 磁力库起服务。")
    if EXPORT:
        print("[离线] 离线库文件：%s\n       手机也可以直接在 App 里点「从电脑更新离线库」" % EXPORT)
    if args.once:
        return

    if args.interval > 0:
        def loop():
            while True:
                time.sleep(args.interval * 60)
                refresh(args.pages, official=official)
        threading.Thread(target=loop, daemon=True).start()

    # 先占端口再打印：抢不到端口说明已有一个实例在跑，直接友好退出，
    # 不抛 traceback（否则每次重复启动都看着像崩了）
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    except OSError as e:
        if getattr(e, "errno", None) in (48, 98, 10048):
            print("\n[跳过] 端口 %d 已被占用 —— 已经有一个 hub 在跑了，本进程直接退出。" % PORT)
            print("       要重启就先停掉旧的（任务管理器结束 python.exe，或点 停止电脑番号站.bat）\n")
            return 0
        raise

    ip = lan_ip()
    print("\n服务已启动：")
    print("  本机  http://127.0.0.1:%d/codes.json" % PORT)
    print("  手机  http://%s:%d/codes.json   ← 填到 App 的「番号源 → 电脑」" % (ip, PORT))
    print("  热更新 http://%s:%d/ui/           ← 改 assets/index.html 后手机重开即生效" % (ip, PORT))
    print("  脱机包 http://%s:%d/mags.json     ← App 里点「同步磁力」拉的就是这个" % (ip, PORT))
    print("  封面   http://%s:%d/cover?u=…     ← 手机连不上 dmm 图床，统一由这台电脑代下" % (ip, PORT))
    print("  装包  http://%s:%d/apk" % (ip, PORT))
    print("  停止  Ctrl+C\n")
    srv.serve_forever()


if __name__ == "__main__":
    sys.exit(main() or 0)
