# -*- coding: utf-8 -*-
"""把 ltx 那批 ed2k 做成手机能用的两样东西。

来历：ltxlib 站 8,365 条资源里 7,505 条是 ed2k 链接（不是磁力），早就采下来了，
但一直没进手机包 —— BT 客户端不认 ed2k，所以之前判断"没用"。实际上迅雷认这个协议，
115 离线也认，属于比磁力更省事的一档。2026-12-13 用户要求接上。

产物：
  app-android/assets/seed_ed2k.json.gz   ed2k 包，Java 首启解压到 files/off/ed2k
  hub/_ltx_pool.json                     5,105 个 pool 里没有的番号（pool 行结构）

ed2k 包格式（和 seed_mags 对齐，键都是 filter.js 的 normCode）：
  {"at":"2026-12-13","n":7505,"d":{"MIAB473":[["HASH32",11423131137,"文件名"], ...]}}
  - HASH32 原样保留大小写（迅雷不挑，但原样最保险）
  - size 是字节
  - 文件名里可能带 %XX 编码和中文，原样存，前端拼链接时不二次转义

pool 行：[code,title,views,date,cover,actors,site,mask]
  - title 优先 title_zh（中文），截到 120 字（标题日常混用那份规整还没做）
  - views 用 javdb 的 votes（没有就 0）
  - site 用番号字母前缀（MIAB-473 → MIAB），和现有池子口径一致
  - mask 一律 2（有码）：这 7,505 条的 maker 里一个无码商都没有，实测确认过
"""
import gzip
import io
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(HERE, "_tmp", "ltx_items.jsonl")
ASSETS = os.path.join(ROOT, "app-android", "assets")
POOL_OUT = os.path.join(HERE, "_ltx_pool.json")
ED_OUT = os.path.join(ASSETS, "seed_ed2k.json.gz")
AT = "2026-12-13"
TITLE_MAX = 120
MASK_CENSORED = 2


def norm(x):
    """★ 必须和 app-android/assets/filter.js 的 normCode 逐字一致，
    否则包键与前端查询键对不上，明明有货却显示"无链"。

    filter.js 原文：
        var s = String(c).toUpperCase().replace(/[\\s_\\-]/g, '');
        if (/^\\d{6,8}$/.test(s)) return 'FC2' + s;
        var m = s.match(/^(.*?[A-Z])(0*)(\\d+)$/);
        return m ? m[1] + String(parseInt(m[3], 10)) : s;

    注意两点（2026-12-13 踩过）：
    · 去前导零是**所有**字母+数字，不只是纯字母前缀：
      ABP-00698 → ABP698、SSNI-005 → SSNI5、259LUXU-077 → 259LUXU77
    · FC2 裸号补前缀时**不去**前导零
    """
    s = re.sub(r"[\s_\-]", "", str(x or "").upper())
    if re.match(r"^\d{6,8}$", s):
        return "FC2" + s
    m = re.match(r"^(.*?[A-Z])(0*)(\d+)$", s)
    if m:
        return m.group(1) + str(int(m.group(3)))
    return s


def tidy_code(code):
    """脏前缀已由 clean_code 按 bad_prefix 剥掉，这里只做兜底不再折叠补零。"""
    return str(code or "").strip()


def fix_cover(u):
    """和 make_builtin.fix_cover 一字不差（DMM ps/pl → pt.jpg?w=600）"""
    u = str(u or "").strip()
    if not u:
        return ""
    pats = (
        re.compile(r"^(?:https?:)?//[^/]*dmm\.co\.jp/pics_dig/(.+?)/([^/]+?)p[tsl]\.jpg(?:\?.*)?$", re.I),
        re.compile(r"^(?:https?:)?//pics\.dmm\.co\.jp/(.+?)/([^/]+?)p[tsl]\.jpg(?:\?.*)?$", re.I),
    )
    for pat in pats:
        m = pat.match(u)
        if m:
            return "https://awsimgsrc.dmm.co.jp/pics_dig/%s/%spt.jpg?w=600" % (m.group(1), m.group(2))
    if not re.search(r"\.(?:jpe?g|png|webp)$", u, re.I):
        u += ".jpg"
    return u


def parse_ed2k(link):
    """ed2k://|file|NAME|SIZE|HASH|/  末尾可能多一段 h=AICH"""
    p = str(link).split("|")
    if len(p) < 6 or p[1] != "file":
        return None
    name, size, h = p[2], p[3], p[4]
    if not size.isdigit() or not re.fullmatch(r"[0-9a-fA-F]{32}", h):
        return None
    return h, int(size), name


def series_of(code):
    """MIAB-473 → MIAB，200GANA-1131 → 200GANA，与池子 site 字段口径一致"""
    m = re.match(r"^([A-Za-z0-9]+?)[-_]?\d+$", str(code))
    return m.group(1).upper() if m else ""


def num_prefix_dup(code, have_n, hot_series):
    """数字前缀番号里混着两种东西，必须分开：

    · 真厂牌：200GANA-1131、259LUXU-077、390JNT-111 —— 数字是 javdb 的系列 ID，
      剥掉就查不到了，必须原样留。
    · 站标污染：107SENN-006、20SNIS-774、1KRMV-279 —— 前面的数字是抓取时粘上的
      站内编号，真番号是 SENN-006 / SNIS-774 / KRMV-279。

    判据不看数字，看字母那半：SENN/SNIS/KRMV 在我们池子里本来就是成熟系列
    （几十上百部），而 GANA/LUXU/JNT 在池子里不会作为独立系列成规模存在。
    所以「字母部分在池子里 ≥5 张卡 → 数字是污染」。比硬编码白名单稳，
    以后冒出新的数字前缀厂牌也不会误杀。
    """
    m = re.match(r"^(\d+)([A-Za-z]+[-_]?\d+)$", str(code))
    if not m:
        return False
    if norm(m.group(2)) in have_n:
        return True                      # 剥掉正好撞上已有番号，铁定重复
    base = re.match(r"^([A-Za-z]+)", m.group(2))
    if not base:
        return False
    return hot_series.get(base.group(1).upper(), 0) >= 5


def main():
    rows = [json.loads(l) for l in io.open(SRC, encoding="utf-8") if l.strip()]
    ed = [r for r in rows if str(r.get("link", "")).startswith("ed2k:")]

    # 现有池子：用来判"哪些番号是新的"，也用来做脏前缀判定
    pool_path = os.path.join(ROOT, "app-android", "_tmp", "pool_codes.txt")
    have_raw = [x.strip() for x in io.open(pool_path, encoding="utf-8") if x.strip()]
    have_n = set(norm(c) for c in have_raw)

    # 池子里各系列的规模，用来判数字前缀是厂牌还是站标污染
    hot_series = {}
    for c in have_raw:
        m = re.match(r"^([A-Za-z]+)", str(c))
        if m:
            s = m.group(1).upper()
            hot_series[s] = hot_series.get(s, 0) + 1

    # ★ 旧包作基底：抓取不完整（限流 / 断网 / 站点改版）时绝不能让包缩水。
    #   2026-12-13 踩过：站点加了 429 限流，只抓到 5,197/8,431 条就"正常退出"，
    #   重建把 7,536 砍成 4,405。从那以后一律合并，不下架、不删旧链接。
    def load_existing():
        try:
            with gzip.open(ED_OUT, "rt", encoding="utf-8") as f:
                o = json.load(f)
            d = o.get("d") or {}
            # 旧键按新 norm 折叠迁移：ABP00698 与 ABP698 是同一部片，得并成一个键
            out = {}
            for k, v in d.items():
                k2 = norm(k)
                if not k2 or not v:
                    continue
                bucket = out.setdefault(k2, [])
                for it in v:
                    it = list(it)
                    if not any(x[0].lower() == it[0].lower() for x in bucket):
                        bucket.append(it)
            return out
        except Exception as e:
            print("旧包读取失败（当作首次构建）：%s" % e)
            return {}

    existing = load_existing()
    if existing:
        print("旧包基底：%d 个番号 / %d 条链接" %
              (len(existing), sum(len(v) for v in existing.values())))

    pack, new_rows = existing, []
    skip_dup, skip_bad, skip_prefix = 0, 0, 0
    added_codes, pack_only = 0, 0
    seen_in_pack = set()

    # 先扫一遍：哪几个数字前缀是站标污染。同一前缀只判一次就够了 ——
    # 107SENN-006 撞上了 SENN-006 而 107SENN-019 没撞，但它们是同一种脏，
    # 不能一条丢一条留（会出现"搜 SENN-019 搜不到，却有个 107SENN-019"）。
    bad_prefix = set()
    for r in ed:
        c = str(r.get("code") or "").strip()
        m = re.match(r"^(\d+)[A-Za-z]", c)
        if m and num_prefix_dup(c, have_n, hot_series):
            bad_prefix.add(m.group(1))
    if bad_prefix:
        print("脏数字前缀：%s" % "、".join(sorted(bad_prefix)))
        # 旧包里若残留同一批脏前缀，一并清掉，避免"留下一条搜不到真番号"
        stale = [k for k in pack
                 if (re.match(r"^(\d+)[A-Za-z]", k)
                     and re.match(r"^(\d+)[A-Za-z]", k).group(1) in bad_prefix)]
        for k in stale:
            del pack[k]
        if stale:
            print("  清理旧包脏前缀 %d 个" % len(stale))

    def clean_code(c):
        """剥掉站标数字前缀（20SNIS-774 → SNIS-774）+ 折叠补零写法。
        入库与 votes 两趟必须用同一套，否则 views 会挂到另一个键上。"""
        c = str(c or "").strip()
        m = re.match(r"^(\d+)([A-Za-z].*)$", c)
        if m and m.group(1) in bad_prefix:
            c = m.group(2)
        return tidy_code(c)

    seen_new = set()
    for r in ed:
        raw = str(r.get("code") or "").strip()
        item = parse_ed2k(r.get("link"))
        if not raw or not item:
            skip_bad += 1
            continue
        code = clean_code(raw)
        if norm(code) != norm(raw):
            skip_prefix += 1        # 脏前缀修正的条数（不再丢弃，剥掉后按真番号入库）
        k = norm(code)
        if not k:
            skip_bad += 1
            continue
        if k not in pack:
            pack[k] = []
        h, size, name = item
        if any(x[0].lower() == h.lower() for x in pack[k]):
            skip_dup += 1           # ★ 只跳过这条链接，不能 continue 掉下面的卡片生成
        else:
            pack[k].append([h, size, name])

        # 卡片行只看"池子里有没有"，和链接是新是旧无关。
        # （2026-12-13 这行原先写在去重 continue 之后，合并旧包后全部被跳过，
        #   _ltx_pool.json 被写成 0 条，几万条 ed2k-only 番号全丢。）
        if k not in have_n:
            if k in seen_new:
                continue
            seen_new.add(k)
            title = str(r.get("title_zh") or r.get("title") or "").strip()
            if len(title) > TITLE_MAX:
                title = title[:TITLE_MAX - 1] + "…"
            actors = [str(a).strip() for a in (r.get("actors") or []) if str(a).strip()]
            new_rows.append([
                code,
                title,
                0,
                str(r.get("date") or ""),
                fix_cover(r.get("cover")),
                actors[:6],
                series_of(code),
                MASK_CENSORED,
            ])
            added_codes += 1
        else:
            pack_only += 1

    # views 第二趟补：votes 在，第一趟占位 0 省一次查找
    votes = {}
    for r in ed:
        votes[norm(clean_code(r.get("code")))] = int(r.get("votes") or 0)
    for row in new_rows:
        row[2] = votes.get(norm(row[0]), 0)

    payload = {"at": AT, "n": sum(len(v) for v in pack.values()), "d": pack}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    os.makedirs(ASSETS, exist_ok=True)
    with open(ED_OUT, "wb") as f:
        f.write(gzip.compress(raw, 9))

    with open(POOL_OUT, "w", encoding="utf-8") as f:
        json.dump(new_rows, f, ensure_ascii=False, separators=(",", ":"))

    no_cover = sum(1 for r in new_rows if not r[4])
    no_date = sum(1 for r in new_rows if not r[3])
    no_act = sum(1 for r in new_rows if not r[5])
    print("ed2k 原始 %d 条" % len(ed))
    print("  入库 %d 条 / %d 个番号" % (payload["n"], len(pack)))
    print("  丢弃：解析失败 %d · 包内重复 %d ｜ 脏前缀剥掉后入库 %d" %
          (skip_bad, skip_dup, skip_prefix))
    print("  番号已在池子里（只加 ed2k 链接）%d · 新增番号 %d" % (pack_only, added_codes))
    print()
    print("seed_ed2k.json.gz %.2f MB  原文 %.2f MB" %
          (os.path.getsize(ED_OUT) / 1048576.0, len(raw) / 1048576.0))
    print("_ltx_pool.json    %d 条  %.2f MB" %
          (len(new_rows), os.path.getsize(POOL_OUT) / 1048576.0))
    print("  新卡片缺封面 %d · 缺日期 %d · 缺演员 %d" % (no_cover, no_date, no_act))
    print("  样例：", json.dumps(new_rows[:2], ensure_ascii=False)[:260])


if __name__ == "__main__":
    main()
