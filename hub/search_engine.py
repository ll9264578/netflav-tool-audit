"""统一检索引擎（服务端）—— 与 app-android/assets/filter.js 语义逐条对齐

为什么要两份实现：手机端要能离线筛（filter.js 在 WebView 里跑），
电脑端要用同一套语义做组合查询并分页返回。语义一旦分叉，
「手机显示 12 部、电脑显示 9 部」这种对不上就会变成常态。
所以对齐是硬要求，由 test_search_parity.py 逐条比对保证。

对齐清单（改动任何一条都必须同步两边）：
  维度间              AND
  series/actors/quality 组内   OR
  tags 组内           AND（有码 + 中字 = 同时满足）
  日期                字符串比较（YYYY-MM-DD）
  排序 date           日期倒序 → 同日期按 views 降
  排序 views          views 降
  归一               大写 + 去空格/下划线/横线 + 去数字前导零

只做纯函数，不碰文件、不发请求，便于单元测试。
"""

import re

# 分类位（与 make_offline.py / filter.js 的 BIT 一致）
BIT = {"hot": 1, "censored": 2, "uncensored": 4, "sub": 8}

TAG_ORDER = ["hot", "censored", "uncensored", "sub"]

# 维度定义：组内多选是 or 还是 and
DIMS = [
    {"k": "series", "multi": "or"},
    {"k": "tags", "multi": "and"},
    {"k": "actors", "multi": "or"},
    {"k": "genres", "multi": "or"},
    {"k": "quality", "multi": "or"},
    {"k": "years", "multi": "or"},
]

# 年份取 date 前 4 位（ISO YYYY-MM-DD），与前端 filter.js 的 yearOf 一致
def year_of(e):
    d = str(e.get("date") or "")
    if not re.match(r"^\d{4}", d):
        return ""
    # 官网/FC2 里有 date="0000-00-00" 的占位值，直接截前 4 位会多出一个 "0000" 年份
    return d[:4] if 1900 <= int(d[:4]) <= 2100 else ""

QUALITY_RX = re.compile(
    r"(?:^|[^A-Z0-9])(4K|8K|2160P?|FHD|1080P?|720P?|HD|SD)(?:[^A-Z0-9]|$)", re.I
)

# 番号归一：字母前缀 + 数字，数字去前导零。
# 例：SNOS-540 / snos00540 / SNOS540 都归到 SNOS540
# 与 filter.js 的 normCode 必须完全一致（那边已同步改成同一规则）
_DZ = re.compile(r"^(.*?[A-Z])(0*)(\d+)$")


_BARE_FC2 = re.compile(r"^\d{6,8}$")


def norm_code(c):
    s = re.sub(r"[\s_\-]", "", str(c if c is not None else "").upper())
    # FC2 裸号归一：3917388 与 FC2-3917388 是同一部片，库里统一按 FC2+数字 存键。
    # 只处理 6-8 位；9 位的 081326001 这类是素人编号（MMDDYY_NNN），不是 FC2。
    if _BARE_FC2.match(s):
        return "FC2" + s
    m = _DZ.match(s)
    if m:
        return m.group(1) + str(int(m.group(3)))
    return s


def series_of(code, site):
    """系列/厂牌前缀：优先用 site；占位值退回番号字母前缀"""
    s = str(site if site is not None else "").strip()
    if s and s != "其他" and "素人" not in s:
        return s
    m = re.match(r"^([A-Z][A-Z0-9]{1,7})", str(code or "").upper())
    if m and m.group(1) != "FC2":
        return m.group(1)
    if re.match(r"^FC2", str(code or ""), re.I):
        return "FC2"
    return s or "其他"


def quality_of(title):
    m = QUALITY_RX.search(str(title or "").upper())
    if not m:
        return ""
    q = m.group(1).upper()
    if q in ("8K", "2160P", "2160", "4K"):
        return "4K"
    if q == "SD":
        return "SD"
    return "HD"


def _entry(code, title, cover, date, views, actors, site, hot, censored,
           uncensored, sub, genres, src, srcs):
    e = {
        "code": code,
        "title": title,
        "cover": cover,
        "date": date,
        "dk": "rel" if (src == "off" or "off" in (srcs or [])) else "seen",
        "views": views,
        "actors": [a for a in (actors or []) if a and str(a).strip()],
        "site": site,
        "series": series_of(code, site),
        "quality": quality_of(title),
        "hot": bool(hot),
        "censored": bool(censored),
        "uncensored": bool(uncensored),
        "sub": bool(sub),
        "genres": [g for g in (genres or []) if g],
        "src": src,
        "srcs": list(srcs or [src]),
        "_n": norm_code(code),
        "_hay": None,
    }
    return e


def from_pool(r):
    """离线库紧凑数组 [code,title,views,date,cover,actors,site,mask] → 条目"""
    r = list(r) + [""] * 8
    mask = int(r[7] or 0) if str(r[7] or "0").lstrip("-").isdigit() else 0
    acts = r[5] if isinstance(r[5], list) else []
    return _entry(
        code=str(r[0] or ""),
        title=str(r[1] or ""),
        cover=str(r[4] or ""),
        date=str(r[3] or ""),
        views=int(r[2] or 0) if str(r[2] or "0").lstrip("-").isdigit() else 0,
        actors=acts,
        site=str(r[6] or ""),
        hot=mask & BIT["hot"], censored=mask & BIT["censored"],
        uncensored=mask & BIT["uncensored"], sub=mask & BIT["sub"],
        genres=[], src="lib", srcs=["lib"],
    )


def from_item(it):
    """codes.json 一条对象 → 条目（字段名与 filter.js fromJson 对齐）"""
    src = str(it.get("src") or "")
    return _entry(
        code=str(it.get("code") or ""),
        title=str(it.get("title_zh") or it.get("title") or ""),
        cover=str(it.get("cover") or it.get("preview") or ""),
        date=str(it.get("date") or "")[:10],
        views=int(it.get("views") or 0),
        actors=it.get("actors") if isinstance(it.get("actors"), list) else [],
        site=str(it.get("site") or ""),
        hot=src == "hot", censored=src == "cen",
        uncensored=src == "unc", sub=src == "chi",
        genres=it.get("genres") if isinstance(it.get("genres"), list) else [],
        src=src or "json", srcs=it.get("srcs") or [src or "json"],
    )


def from_official(it):
    """official_dump.json 一条对象 → 条目

    官网归档页只给得出五样：番号 / 标题 / 封面 / 发售日 / 厂牌。
    没有演员、题材、磁力 —— 这些留到 Phase B 补，先在库里占位，
    至少让「按发售日排序 + 时间范围 + 厂牌筛选」这条路走得通。
    """
    site = str(it.get("site") or "")
    return _entry(
        code=str(it.get("code") or ""),
        title=str(it.get("title") or ""),
        cover=str(it.get("cover") or ""),
        date=str(it.get("date") or "")[:10],
        views=0,
        actors=it.get("actors") if isinstance(it.get("actors"), list) else [],
        site=site,
        hot=False, censored=True, uncensored=False, sub=False,
        genres=it.get("genres") if isinstance(it.get("genres"), list) else [],
        src="off", srcs=["off"],
    )


def from_fc2(it):
    """FC2 官方补全字段 → 条目

    FC2 官方页面上「出演」出现 0 次，压根没有演员字段，只有販売者 + タグ。
    所以这里不造假演员，把 タグ 当题材、販売者 当系列/卖家，日期用真販売日。
    """
    code = str(it.get("code") or "")
    m = re.match(r"^FC2[_\-]?(\d{6,9})$", code.upper())
    if m:                                  # 统一显示 FC2-5022229，别给用户看 FC25022229
        code = "FC2-" + m.group(1)
    return _entry(
        code=code,
        title=str(it.get("title") or ""),
        cover=str(it.get("cover") or ""),
        date=str(it.get("date") or "")[:10],
        views=0,
        actors=[],
        site="FC2",                        # 让 series_of 归到「FC2」这一档，别单开 FC2-PPV
        hot=False, censored=False, uncensored=False, sub=False,
        genres=it.get("tags") if isinstance(it.get("tags"), list) else [],
        src="off", srcs=["off"],
    )


def _merge(old, new):
    """同番号合并：空字段用新值补，位标记取或，与 filter.js build/put 一致"""
    for f in ("cover", "date", "site", "title"):
        if not old[f] and new[f]:
            old[f] = new[f]
    if not old["actors"] and new["actors"]:
        old["actors"] = new["actors"]
    if not old["genres"] and new["genres"]:
        old["genres"] = new["genres"]
    old["views"] = max(old["views"] or 0, new["views"] or 0)
    for f in ("hot", "censored", "uncensored", "sub"):
        old[f] = old[f] or new[f]
    if not old["quality"] and new["quality"]:
        old["quality"] = new["quality"]
    # srcs 并集：让前端知道这条来自哪几个源
    for s in new["srcs"]:
        if s and s not in old["srcs"]:
            old["srcs"].append(s)
    # 谁有真发售日就用谁的日期，并把类型升级（与 filter.js put 保持一致）
    if new.get("dk") == "rel" and old.get("dk") != "rel":
        old["dk"] = "rel"
        if new.get("date"):
            old["date"] = new["date"]
    old["_hay"] = None
    return old


def build(pool=None, items=None, official=None, fc2=None):
    """合并离线库 + codes.json + 官网归档 + FC2 官方 → 统一条目列表（按归一 key 去重）

    四段合并的优先级：离线库/电脑源在前，官网归档、FC2 在后。
    好处是官网只补空缺不覆盖 —— 离线库已经有的演员、题材、磁力不会被空值冲掉。
    """
    idx, order = {}, []
    for r in (pool or []):
        if not r or not len(r):
            continue
        e = from_pool(r)
        k = e["_n"]
        if not k:
            continue
        if k in idx:
            _merge(idx[k], e)
        else:
            idx[k] = e
            order.append(k)
    for it in (items or []):
        if not it or not it.get("code"):
            continue
        e = from_item(it)
        k = e["_n"]
        if not k:
            continue
        if k in idx:
            _merge(idx[k], e)
        else:
            idx[k] = e
            order.append(k)
    for it in (official or []):
        if not it or not it.get("code"):
            continue
        e = from_official(it)
        k = e["_n"]
        if not k:
            continue
        if k in idx:
            _merge(idx[k], e)
        else:
            idx[k] = e
            order.append(k)
    for it in (fc2 or []):
        if not it or not it.get("code"):
            continue
        e = from_fc2(it)
        k = e["_n"]
        if not k:
            continue
        if k in idx:
            _merge(idx[k], e)
        else:
            idx[k] = e
            order.append(k)
    return [idx[k] for k in order]


def _hay(e):
    if e["_hay"] is not None:
        return e["_hay"]
    # 番号同时放「带横杠」和「去横杠」两份：用户打 ABF378、库里存 ABF-378，
    # 模糊搜索只留一份就永远搜不到（2026-12-13 实测：q=ABF378 命中 0 条）。
    flat = re.sub(r"[-\s_]", "", str(e["code"] or ""))
    parts = [e["code"], flat, e["title"], e["site"], e["series"] or "",
             " ".join(e["actors"]), " ".join(e["genres"])]
    e["_hay"] = re.sub(r"\s+", "", " ".join(str(p or "") for p in parts).lower())
    return e["_hay"]


def _keys(st, dim):
    """state 里某维度的选中集合。前端传 {值: true} 或数组，两种都收"""
    v = (st or {}).get(dim)
    if not v:
        return set()
    if isinstance(v, dict):
        return set(k for k, on in v.items() if on)
    return set(v)


# 「有磁力」过滤用的番号集合，由 source_hub 在建索引/查询前注入。
# 放在模块级是因为 match() 会被 facets 反复调用，逐次传参不现实。
_MAGSET = None


def set_mag_set(codes):
    """codes 为 None 表示还没注入（此时 magOnly 条件不生效，不误伤结果）"""
    global _MAGSET
    _MAGSET = None if codes is None else set(codes)


def match(e, st, skip=None):
    """单条是否命中除 skip 维度以外的全部条件（facets 计数要用）"""
    if not st:
        return True

    q = str(st.get("q") or "").strip()
    if q and skip != "q":
        if st.get("qMode") == "exact":
            want = set(norm_code(x) for x in re.split(r"[\s,;、]+", q) if x)
            if not want or e["_n"] not in want:
                return False
        else:
            needle = re.sub(r"\s+", "", q.lower())
            if needle not in _hay(e):
                return False

    if skip != "series":
        s = _keys(st, "series")
        if s and e["series"] not in s:
            return False

    if skip != "actors":
        a = _keys(st, "actors")
        if a and not (a & set(e["actors"])):
            return False

    if skip != "genres":
        g = _keys(st, "genres")
        if g and not (g & set(e["genres"])):
            return False

    if skip != "quality":
        qu = _keys(st, "quality")
        if qu and (e["quality"] or "") not in qu:
            return False

    if skip != "years":
        ys = _keys(st, "years")
        if ys and year_of(e) not in ys:
            return False

    if skip != "tags":
        t = _keys(st, "tags")
        if t:
            for k in t:
                if not e.get(k):
                    return False

    if skip != "date":
        d = e["date"] or ""
        df = str(st.get("dateFrom") or "")
        dt = str(st.get("dateTo") or "")
        if df and (not d or d < df):
            return False
        if dt and (not d or d > dt):
            return False

    # 有磁力：磁力库里确实有种子（_MAGSET 由 source_hub 注入；未注入时不生效）
    if st.get("magOnly") and skip != "mag" and _MAGSET is not None:
        if e["_n"] not in _MAGSET:
            return False

    # 有封面：条目自带封面地址（不等于已下载到手机）
    if st.get("covOnly") and skip != "cov":
        if not (e.get("cover") or "").strip():
            return False

    return True


def sort_items(arr, how="date"):
    if how == "views":
        return sorted(arr, key=lambda x: -(x["views"] or 0))
    if how == "code":
        return sorted(arr, key=lambda x: x["code"] or "")
    # 有磁力的整体在前（没链的点开是空的），组内日期倒序（发售日优先）；
    # 同日里真发售日排前，再按 views 降。与手机端 filter.js 的 sortItems 一字不差。
    def _key(x):
        m = 1 if (_MAGSET is not None and x["_n"] in _MAGSET) else 0
        return (m, x["date"] or "", 1 if x.get("dk") == "rel" else 0, x["views"] or 0)
    return sorted(arr, key=_key, reverse=True)


def query(idx, st, page=1, size=30):
    """分页查询。size=0 表示只要计数与分面，不返回条目

    返回 total/pages 由这里算，前端不猜：
    要显示「第 2 / 95 页」，除数和被除数都不能由手机自己除。
    """
    hit = [e for e in idx if match(e, st)]
    total = len(hit)
    size = max(0, int(size or 0))
    page = max(1, int(page or 1))
    pages = (total + size - 1) // size if size else 0

    out = []
    if size:
        arr = sort_items(hit, (st or {}).get("sort") or "date")
        start = (page - 1) * size
        out = arr[start:start + size]
    return {"total": total, "page": page, "size": size, "pages": pages,
            "hasMore": bool(size) and page < pages, "items": out}


def facets(idx, st, want=None):
    """分面计数：每个维度每个选项有多少条（排除该维度自身的条件）

    want 可指定只算某几个维度——服务端 facet 是 O(维度数×N)，
    手机上改一个条件只关心那几个就够，没必要全算。
    """
    st = st or {}
    want = set(want or ["series", "actors", "genres", "tags", "quality", "years", "date"])
    res = {"series": {}, "actors": {}, "genres": {}, "tags": {}, "quality": {}, "years": {},
           "dateMin": "", "dateMax": "", "total": len(idx)}

    def tally(dim, pick):
        m = {}
        for e in idx:
            if not match(e, st, dim):
                continue
            v = pick(e)
            if v is None or v == "":
                continue
            if isinstance(v, (list, tuple, set)):
                for x in v:
                    m[x] = m.get(x, 0) + 1
            else:
                m[v] = m.get(v, 0) + 1
        return m

    if "series" in want:
        res["series"] = tally("series", lambda e: e["series"])
    if "actors" in want:
        res["actors"] = tally("actors", lambda e: e["actors"])
    if "genres" in want:
        res["genres"] = tally("genres", lambda e: e["genres"])
    if "quality" in want:
        res["quality"] = tally("quality", lambda e: e["quality"])
    if "years" in want:
        res["years"] = tally("years", year_of)
    if "tags" in want:
        for t in TAG_ORDER:
            res["tags"][t] = sum(1 for e in idx if match(e, st, "tags") and e.get(t))

    if "date" in want:
        lo = hi = ""
        for e in idx:
            if not match(e, st):
                continue
            d = e["date"]
            if not d or d.startswith("0000"):
                continue
            if not lo or d < lo:
                lo = d
            if not hi or d > hi:
                hi = d
        res["dateMin"], res["dateMax"] = lo, hi
        res["narrowed"] = sum(1 for e in idx if match(e, st))

    # 「有磁力」「有封面」两个开关的计数：各自排除自身条件，
    # 这样打开开关前就能看到"放宽能有多少条"
    if _MAGSET is not None:
        res["mag"] = sum(1 for e in idx
                         if match(e, st, "mag") and e["_n"] in _MAGSET)
    else:
        res["mag"] = 0
    res["cov"] = sum(1 for e in idx
                     if match(e, st, "cov") and (e.get("cover") or "").strip())

    return res


def slim(e):
    """输出给手机的字段（去掉 _n/_hay 这类内部字段）"""
    return {k: e[k] for k in ("code", "title", "cover", "date", "dk", "views", "actors",
                              "site", "series", "quality", "hot", "censored",
                              "uncensored", "sub", "genres", "src", "srcs")}
