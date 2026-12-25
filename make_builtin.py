# -*- coding: utf-8 -*-
"""把 hub 的全量番号池 + 磁力库压成 APK 内置资产（不依赖电脑的那一版）

跟 make_offline.py 的区别：
  make_offline.py 读 out_rank/rank_data.json（只有榜单那 2571 条）
  这里直接读 hub 现成的 /full.json + /mags.json（全量 3.5 万番号、4 万磁力）

产物：
  app-android/assets/offline.js         window.__OFFLINE = {at,site,n,cats,pool}   ~6.4MB
  app-android/assets/seed_mags.json.gz  磁力包，Java 首启解压到 files/off/mags    ~2.4MB

体积取舍：
  - pool 每行 8 个字段，cover 占 2.3MB、title 1.3MB、actors 1.2MB —— 都是有用的，
    actors 参与「演员」筛选，cover 是列表图，不能砍。
  - cats 的 idx 数组约 350KB，前端直接拿下标取行，比每次现算快得多，保留。
"""
import gzip
import json
import os
import re
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
HUB = os.path.join(HERE, "hub")
ASSETS = os.path.join(HERE, "app-android", "assets")
FULL = os.path.join(HUB, "_full_tmp.json")
MAGS = os.path.join(HUB, "_mags_tmp.json")
# 收录日期（番号 → 本机入库日），首页「最新」按它排，不用发售日冒充
FRESH = os.path.join(HUB, "_fresh_tmp.json")
# ltx 那 5,104 个池子里没有的番号（由 hub/_build_ed2k.py 生成）。
# 它们只带 ed2k 链接、没有磁力，但不进池子就根本搜不到 —— 而迅雷认 ed2k，
# 对用户来说照样能下，所以必须给卡片。
LTX_POOL = os.path.join(HUB, "_ltx_pool.json")

CAT_BIT = {"trending": 1, "censored": 2, "uncensored": 4, "chinese": 8}
CAT_ORDER = [("all", "全部"), ("trending", "热门"), ("censored", "有码"),
             ("uncensored", "无码"), ("chinese", "中文字幕")]

# ---- 封面升级：必须和 src_adapter.js 的 fixCover / source_hub.py 的 fix_cover 同规则 ----
# DMM 的 ps.jpg 只有 147×200，两列卡片一格 165px，放大就糊成一块。
# awsimgsrc 的 pics_dig/<同名>pt.jpg 是同一张竖版海报的原图，?w=600 → 600×853，
# 实测 14/14 直连可下载、单张 80-180KB。pl.jpg 是横版多图拼贴，卡片里没法用，也归到 pt。
COVER_W = 600
_DMM_PT = (
    re.compile(r"^(?:https?:)?//[^/]*dmm\.co\.jp/pics_dig/(.+?)/([^/]+?)p[tsl]\.jpg(?:\?.*)?$", re.I),
    re.compile(r"^(?:https?:)?//pics\.dmm\.co\.jp/(.+?)/([^/]+?)p[tsl]\.jpg(?:\?.*)?$", re.I),
)


def fix_cover(u):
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


def http_get(url, timeout=120):
    """从本地 hub 拿数据；必须绕开代理，否则 127.0.0.1 也会被 Clash 劫走"""
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(url, timeout=timeout) as r:
        return r.read().decode("utf-8")


def load_json(path, url):
    """优先读本地落盘副本，没有再问 hub —— 落盘副本是我手动 curl 下来的，
    省一次 10MB 传输，也避免 hub 万一没在跑就出不来包"""
    if os.path.isfile(path) and os.path.getsize(path) > 1000:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return json.loads(http_get(url))


def _norm_code(x):
    """和 filter.js 的 normCode 逐字对齐，一步都不能少：

        大写 → 去 [空格 _ -] → 裸 6-8 位数字补 FC2 → 字母段后的数字去前导零

    最后一步以前漏了（只做到前三条），于是 SSIS001 和 SSIS1 被当成两个番号。
    后果不是"显示重复"这么轻：磁力包的键沿用的是站点原始写法（PAKO095 / ABP001），
    前端查询却一律走 normCode（PAKO95 / ABP1），**3,058 个键永远匹配不上** ——
    卡片上写着"有磁力"，点进去是空的。2026-12-14 实测发现的。
    """
    s = str(x or "").strip().upper()
    s = re.sub(r"[\s_\-]", "", s)
    if re.match(r"^\d{6,8}$", s):
        return "FC2" + s
    m = re.match(r"^(.*?[A-Z])(0*)(\d+)$", s)
    if m:
        return m.group(1) + str(int(m.group(3)))
    return s


def merge_ltx_pool(pool):
    """把 ltx 里我们池子没有的番号并进来。

    为什么非并不可：那 5,104 个番号只有 ed2k 链接、没有磁力，前端「有磁力」
    默认把它们挡掉；但池子里没有就是搜不到，用户点半天搜不出东西。
    并进来之后它们出现在「全部」和分类页里，详情页能看到 ed2k 行。
    """
    if not os.path.isfile(LTX_POOL):
        print("! 缺 %s —— 先跑 hub/_build_ed2k.py" % os.path.basename(LTX_POOL))
        return 0
    with open(LTX_POOL, encoding="utf-8") as f:
        extra = json.load(f)
    have = set(_norm_code(r[0]) for r in pool)
    add = 0
    for r in extra:
        if len(r) < 8:
            continue
        k = _norm_code(r[0])
        if not k or k in have:
            continue
        have.add(k)
        r[4] = fix_cover(r[4])
        pool.append(r)
        add += 1
    return add


def main():
    full = load_json(FULL, "http://127.0.0.1:8899/full.json")
    mags = load_json(MAGS, "http://127.0.0.1:8899/mags.json")

    pool = full.get("pool") or []
    at = str(full.get("at") or "")

    # 每行 [code,title,views,date,cover,actors,site,mask]，第 4 位是封面，
    # 就地升级成 DMM 大图（顺手统计换了多少条，方便对体积/清晰度结论）
    up = 0
    for r in pool:
        if len(r) > 4:
            old = r[4] or ""
            new = fix_cover(old)
            if new != old:
                r[4] = new
                if "pt.jpg?w=" in new:
                    up += 1

    n_base = len(pool)
    n_ltx = merge_ltx_pool(pool)
    print("ltx 并入 %d 条（%d → %d）" % (n_ltx, n_base, len(pool)))

    # ---- 番号池：结构跟全量接口完全一致，前端零改动 ----
    cats = []
    for key, name in CAT_ORDER:
        if key == "all":
            idx = list(range(len(pool)))
        else:
            bit = CAT_BIT[key]
            idx = [i for i, r in enumerate(pool) if (int(r[7]) if len(r) > 7 else 0) & bit]
        # 按热度降序，热度相同看日期；和 make_offline.py 保持同一口径
        idx.sort(key=lambda i: (-(pool[i][2] or 0), pool[i][3] or ""))
        cats.append({"k": key, "n": name, "idx": idx})

    # 收录日期跟着内置库一起下发：首页/榜单的「最新」按它倒序，
    # 发售日留在 pool[3] 给详情页显示，两者不混用。
    fresh = {}
    if os.path.isfile(FRESH):
        try:
            fresh = json.load(open(FRESH, encoding="utf-8"))
        except Exception:
            fresh = {}
    payload = {
        "at": at,
        "site": "hub",
        "n": len(pool),
        "cats": cats,
        "pool": pool,
        "fresh": fresh,
    }
    print("收录日期映射 %d 条（供首页按收录时间排）" % len(fresh))
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    # 9.6MB 的对象字面量交给 JS 引擎逐 token 解析很慢（手机 WebView 上实测能到 2 秒+），
    # 而 JSON.parse 走的是手写快路径，快好几倍且不吃编译缓存。代价是要做一层字符串
    # 转义：中文不用 \u 转（ensure_ascii=False 已经保住），只处理反斜杠、单引号、
    # 以及 JS 字符串里非法的行分隔符 U+2028 / U+2029。
    esc = body.replace("\\", "\\\\").replace("'", "\\'")
    esc = esc.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    js = ("/* 内置全量番号库 · 生成于 %s · %d 条 · 不依赖电脑 */\n"
          "window.__OFFLINE=JSON.parse('%s');\n" % (at, len(pool), esc))

    os.makedirs(ASSETS, exist_ok=True)
    out_js = os.path.join(ASSETS, "offline.js")
    with open(out_js, "w", encoding="utf-8") as f:
        f.write(js)

    # ---- 磁力包：Java 首启解压到私有目录，格式和 /mags.json 一致 ----
    #
    # 键必须归一到 normCode 口径。站点给的键是它自己的写法（PAKO095 / ABP001 /
    # SIMO029），前端查询走的是 normCode（PAKO95 / ABP1 / SIMO29），两边对不上
    # 就是"有磁力但点进去空白"。实测 24,694 个键里有 3,058 个（12.4%）对不上。
    _md, _dupkey, _dupmag = {}, 0, 0
    for _k, _v in (mags.get("d") or {}).items():
        _nk = _norm_code(_k) or _k
        _rows = [list(x) for x in _v if isinstance(x, list)]
        if _nk in _md:
            _dupkey += 1
            _seen = set(str(x[0]).lower() for x in _md[_nk] if x)
            for _it in _rows:
                if _it and str(_it[0]).lower() not in _seen:
                    _md[_nk].append(_it)
                    _seen.add(str(_it[0]).lower())
                else:
                    _dupmag += 1
        else:
            _md[_nk] = _rows
    mag_payload = {"at": mags.get("at") or at, "d": _md}
    if _dupkey:
        print("  磁力包键归一：合并 %d 组、丢掉重复链接 %d 条" % (_dupkey, _dupmag))
    raw = json.dumps(mag_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    out_gz = os.path.join(ASSETS, "seed_mags.json.gz")
    with open(out_gz, "wb") as f:
        f.write(gzip.compress(raw, 9))

    # ---- 磁力索引（magset.js）：只含「哪些码有磁力、各有几条」
    #
    # 为什么要有它：全量包解压后约 37MB，JSON.parse 要吃掉 100MB+ 内存、
    # 冷启动时 0.6–1.2 秒。但首页/分类/排序真正需要的只是「有没有磁力」
    # 这个布尔 + 条数，不需要链接本身。把这两样抽成 ~270KB 的小索引，
    # 启动只读它；37MB 全量包改成点开详情页时才加载。
    #
    # 格式用 "码:条数" 换行拼串而不是 JSON 数组：同样内容 JSON 要写
    # ["MIAB473",5]，多出 4 个符号 × 2.5 万条 ≈ 200KB 白费。
    _ks = list(mag_payload["d"].keys())
    _lines = ["%s:%d" % (k, len(mag_payload["d"][k])) for k in _ks]
    _mset = {
        "at": mag_payload["at"],
        "n": sum(len(v) for v in mag_payload["d"].values()),
        "codes": len(_ks),
        "k": "\n".join(_lines),
    }
    _mjs = ("/* 磁力索引 · %d 个番号 / %d 条 · 生成于 %s · 启动只读这个，全量包按需加载 */\n"
            "window.__MAGSET=%s;\n" % (_mset["codes"], _mset["n"], _mset["at"],
                                       json.dumps(_mset, ensure_ascii=False, separators=(",", ":"))))
    with open(os.path.join(ASSETS, "magset.js"), "w", encoding="utf-8") as f:
        f.write(_mjs)

    print("offline.js        %8.2f MB  %d 条  at=%s" %
          (len(js.encode("utf-8")) / 1048576.0, len(pool), at))
    print("  封面升级到 pt.jpg?w=%d：%d 条" % (COVER_W, up))
    print("seed_mags.json.gz %8.2f MB  %d 番号 / %d 条" %
          (os.path.getsize(out_gz) / 1048576.0,
           len(mag_payload["d"]), sum(len(v) for v in mag_payload["d"].values())))
    print("magset.js         %8.1f KB  启动只读这个（全量包按需加载）" %
          (os.path.getsize(os.path.join(ASSETS, "magset.js")) / 1024.0))
    # ed2k 包由 hub/_build_ed2k.py 单独产出，这里只核对它在不在、多大
    ed_gz = os.path.join(ASSETS, "seed_ed2k.json.gz")
    if os.path.isfile(ed_gz):
        print("seed_ed2k.json.gz %8.2f MB  （迅雷 / 115 用，另由 _build_ed2k.py 生成）" %
              (os.path.getsize(ed_gz) / 1048576.0))
    else:
        print("! 缺 seed_ed2k.json.gz —— 先跑 hub/_build_ed2k.py")
    print("  分类：" + " ".join("%s=%d" % (c["n"], len(c["idx"])) for c in cats))


if __name__ == "__main__":
    main()
