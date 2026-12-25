"""test_search_parity.py — 服务端 search_engine.py 与手机端 filter.js 语义对账

这是整个远程搜索方案的地基。两边语义一旦分叉，手机上本地模式显示 12 部、
远端模式显示 9 部，用户没法判断哪个是对的。

做法：同一份数据（离线库 2571 + codes.json 866），同一组条件，
一边用 Node 跑 filter.js，一边用 Python 跑 search_engine，比对 total 与结果集。

  python hub/test_search_parity.py
"""

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import search_engine as SE  # noqa: E402

A = os.path.join(ROOT, "app-android", "assets")

CASES = [
    {"name": "空条件（全量）", "st": {}},
    {"name": "单系列 FC2", "st": {"series": {"FC2": True}}},
    {"name": "系列 OR 两值", "st": {"series": {"FC2": True, "SNOS": True}}},
    {"name": "系列 OR 三值", "st": {"series": {"FC2": True, "SNOS": True, "JUR": True}}},
    {"name": "演员单值", "st": {"actors": {"巴ひかり": True}}},
    {"name": "演员 OR 两值", "st": {"actors": {"巴ひかり": True, "あやせ舞菜": True}}},
    {"name": "属性单值 有码", "st": {"tags": {"censored": True}}},
    {"name": "属性 AND 有码+中字", "st": {"tags": {"censored": True, "sub": True}}},
    {"name": "属性 AND 三值", "st": {"tags": {"censored": True, "sub": True, "hot": True}}},
    {"name": "日期范围 2026-12", "st": {"dateFrom": "2026-12-01", "dateTo": "2026-12-31"}},
    {"name": "日期范围 + 系列", "st": {"series": {"FC2": True},
                                   "dateFrom": "2026-06-01", "dateTo": "2026-12-31"}},
    {"name": "系列 AND 属性 AND 日期",
     "st": {"series": {"SNOS": True, "FC2": True}, "tags": {"censored": True},
            "dateFrom": "2026-01-01", "dateTo": "2026-12-31"}},
    {"name": "模糊搜 IPZZ", "st": {"q": "IPZZ"}},
    {"name": "精确番号（多值）", "st": {"q": "SNOS-540, FC2-1234567", "qMode": "exact"}},
    {"name": "不可满足（空结果）", "st": {"series": {"ZZZZ": True}}},
    {"name": "演员 OR + 日期", "st": {"actors": {"巴ひかり": True, "あやせ舞菜": True},
                                  "dateFrom": "2026-01-01", "dateTo": "2026-12-31"}},
    {"name": "题材单值 巨乳", "st": {"genres": {"巨乳": True}}},
    {"name": "题材 OR 两值", "st": {"genres": {"巨乳": True, "制服": True}}},
    {"name": "题材 AND 系列", "st": {"genres": {"OL": True}, "series": {"FC2": True}}},
]

pass_n = 0
fail_n = 0


def ok(name, cond, extra=""):
    global pass_n, fail_n
    if cond:
        pass_n += 1
        print("  ok   " + name)
    else:
        fail_n += 1
        print("  FAIL " + name + ("  -> " + extra if extra else ""))


def read_offline():
    p = os.path.join(A, "offline.js")
    txt = open(p, encoding="utf-8").read()
    i = txt.find("window.__OFFLINE")
    i = txt.find("{", i) if i >= 0 else txt.find("{")
    return json.loads(txt[i:].strip().rstrip(";"))


def run_js():
    cf = os.path.join(HERE, "_cases.json")
    with open(cf, "w", encoding="utf-8") as f:
        json.dump(CASES, f, ensure_ascii=False)
    r = subprocess.run(["node", os.path.join(HERE, "_parity.js")],
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        print("node 跑失败了：\n" + (r.stderr or "")[-2000:])
        sys.exit(1)
    print(r.stdout.strip())
    with open(os.path.join(HERE, "_js.json"), encoding="utf-8") as f:
        return json.load(f)


def main():
    print("=== 读数据 ===")
    base = read_offline()
    pool = base.get("pool") or []
    items = json.load(open(os.path.join(HERE, "codes.json"), encoding="utf-8")).get("items") or []
    print("  离线库 %d 条 / codes.json %d 条" % (len(pool), len(items)))

    idx = SE.build(pool, items)
    print("  合并去重后 %d 条" % len(idx))

    print("\n=== [1] 归一规则（跨源唯一键） ===")
    for a, b in [("SNOS-540", "snos00540"), ("SNOS540", "snos00540"),
                 ("SSIS-001", "ssis00001"), ("ssis_001", "SSIS-001"),
                 ("FC2-PPV-1234567", "fc2ppv1234567")]:
        ok("归一 %s == %s" % (a, b), SE.norm_code(a) == SE.norm_code(b),
           "%s / %s" % (SE.norm_code(a), SE.norm_code(b)))
    ok("归一不等（不同番号）", SE.norm_code("SNOS-540") != SE.norm_code("SNOS-541"))

    print("\n=== [2] 与 filter.js 逐组对账 ===")
    js = run_js()
    bad = 0
    for c, jr in zip(CASES, js):
        st = dict(c["st"])
        r = SE.query(idx, st, page=1, size=10 ** 9)
        py_total = r["total"]
        py_codes = sorted(x["code"] for x in r["items"])
        js_codes = sorted(jr["codes"])
        same = (py_total == jr["total"]) and (py_codes == js_codes)
        if not same:
            bad += 1
            extra = "py=%d js=%d" % (py_total, jr["total"])
            if py_codes != js_codes:
                only_py = [x for x in py_codes if x not in set(js_codes)][:5]
                only_js = [x for x in js_codes if x not in set(py_codes)][:5]
                extra += " | py独有%s js独有%s" % (only_py, only_js)
            ok(c["name"], False, extra)
        else:
            ok("%s（%d 条）" % (c["name"], py_total), True)

    print("\n=== [3] 分页一致性（逐页拼接 == 一次拿全） ===")
    # 用结果集足够大的条件（有码 593 条），否则翻不到两页，测不出分页
    st = {"tags": {"censored": True}}
    full = SE.query(idx, st, page=1, size=10 ** 9)
    for size in (30, 60):
        got = []
        page = 1
        while True:
            p = SE.query(idx, st, page=page, size=size)
            got.extend(x["code"] for x in p["items"])
            if not p["hasMore"] or page > 500:
                break
            page += 1
        ok("size=%d 拼接后 %d 条，与全量 %d 一致" % (size, len(got), full["total"]),
           len(got) == full["total"] and got == [x["code"] for x in full["items"]])
        ok("size=%d 无重复" % size, len(set(got)) == len(got))

    print("\n=== [4] 分页边界 ===")
    p0 = SE.query(idx, st, page=1, size=30)
    ok("page=1 hasMore=true", p0["hasMore"] is True)
    ok("page=1 items=30", len(p0["items"]) == 30, str(len(p0["items"])))
    over = SE.query(idx, st, page=9999, size=30)
    ok("page=9999 返回空 items 但不报错", over["items"] == [] and over["total"] == p0["total"])
    zero = SE.query(idx, st, page=1, size=0)
    ok("size=0 只给计数不给条目", zero["items"] == [] and zero["total"] == p0["total"])
    ok("pages 计算正确", p0["pages"] == (p0["total"] + 29) // 30,
       "%d vs %d" % (p0["pages"], (p0["total"] + 29) // 30))

    print("\n=== [5] 排序单调性 ===")
    r = SE.query(idx, {"tags": {"censored": True}}, page=1, size=10 ** 9)
    ds = [(x["date"] or "", x["dk"] or "") for x in r["items"]]
    ok("日期非递增", all(ds[i][0] >= ds[i + 1][0] for i in range(len(ds) - 1)))
    # 同一天里真发售日排收录日前面（这是「最新发售」这个词的实际含义）
    same = [(ds[i][1], ds[i + 1][1]) for i in range(len(ds) - 1) if ds[i][0] == ds[i + 1][0]]
    ok("同日 rel 优先于 seen",
       all(not (a == "seen" and b == "rel") for a, b in same),
       "同日相邻对 %d 组" % len(same))
    rv = SE.query(idx, {"tags": {"censored": True}, "sort": "views"}, page=1, size=10 ** 9)
    vs = [x["views"] or 0 for x in rv["items"]]
    ok("热度降序", all(vs[i] >= vs[i + 1] for i in range(len(vs) - 1)))

    print("\n=== [6] 分面计数 ===")
    st2 = {"tags": {"censored": True}}
    f = SE.facets(idx, st2)
    ok("facets 给了 series/actors/tags", bool(f["series"]) and bool(f["actors"]) and bool(f["tags"]))
    ok("facets.tags.censored == 命中数",
       f["tags"]["censored"] == SE.query(idx, st2, 1, 10 ** 9)["total"])
    ok("facets.narrowed == 命中数",
       f["narrowed"] == SE.query(idx, st2, 1, 10 ** 9)["total"])
    # 选了 SNOS 之后，SNOS 自身计数不能归零
    f2 = SE.facets(idx, {"series": {"SNOS": True}})
    ok("选了 SNOS 后 SNOS 分面仍 >0", f2["series"].get("SNOS", 0) > 0,
       str(f2["series"].get("SNOS")))

    print("\n=== [7] 字段完整性 ===")
    e = SE.from_item({"code": "SSIS-001", "title": "t", "cover": "c", "date": "2026-01-01",
                      "actors": ["A"], "site": "S1", "src": "off", "genres": ["剧情"]})
    ok("from_item 映射 code/title/cover/date", e["code"] == "SSIS-001" and e["cover"] == "c")
    ok("from_item 映射 actors/genres", e["actors"] == ["A"] and e["genres"] == ["剧情"])
    ok("from_item src=off 不误标 censored", e["censored"] is False)
    s = SE.slim(e)
    ok("slim 不含内部字段", "_n" not in s and "_hay" not in s)

    for p in ("_cases.json", "_js.json"):
        fp = os.path.join(HERE, p)
        if os.path.exists(fp):
            os.remove(fp)

    print("\n%s  通过 %d / 失败 %d" % ("全部通过" if not fail_n else "有失败项", pass_n, fail_n))
    return 1 if fail_n else 0


if __name__ == "__main__":
    sys.exit(main())
