# -*- coding: utf-8 -*-
"""数据质量诊断：把「疑似脏」的条目分门别类量出来，不删任何东西。

背景（2026-12-13 合并第二台 21 万条之后）：
  · 24,448 个种子挂在 2 个以上的番号下 —— 要分清是「合集种子」（合理）
    还是「搜错挂错」（脏）；
  · 69.9% 的条目没有做种数 —— 要确认这是数据源不给，不是真没种；
  · FC2 存在 FC24540790 / 4540790 两种 key 写法，可能是同一部片两份记录。

判定复用 source_hub._title_has_code，跟爬虫写库时的口径保持一致 —— 两边
各写一套正则，最后必然对不上。
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import magnet_store as MS      # noqa: E402
import source_hub as H         # noqa: E402

CODE_IN_TITLE = re.compile(r"[A-Z]{2,6}-?\d{2,5}")


def btih(x):
    m = str((x or {}).get("magnet") or "")
    if "btih:" not in m:
        return ""
    h = m.split("btih:")[-1].split("&")[0].strip().lower()
    return h if re.fullmatch(r"[0-9a-f]{32,40}", h) else ""


def main():
    conn = MS.conn()
    keys = [r[0] for r in conn.execute(
        "SELECT code FROM magnets WHERE status='ok' AND n>0")]
    form = Counter()
    for k in keys:
        if re.fullmatch(r"\d{6,9}", k):
            form["纯数字(FC2裸号)"] += 1
        elif k.startswith("FC2"):
            form["FC2前缀"] += 1
        elif re.fullmatch(r"\d{4,5}", k):
            form["短数字(素人)"] += 1
        else:
            form["标准番号"] += 1
    print("== magnets 里的番号写法 ==")
    for k, v in form.most_common():
        print("   %-14s %d" % (k, v))

    bare = {k for k in keys if re.fullmatch(r"\d{6,9}", k)}
    fc2 = {k for k in keys if k.startswith("FC2")}
    tail = lambda k: (re.search(r"(\d{6,9})$", k) or [None, ""])[1]  # noqa: E731
    bt = {tail(k) for k in bare}
    ft = {tail(k) for k in fc2}
    print("\n== FC2 重复写法 ==")
    print("   裸号 %d / FC2 前缀 %d → 数字尾号交集 %d（同一部片两条记录）"
          % (len(bare), len(fc2), len(bt & ft)))

    hit = pack = miss = 0
    miss_sample, pack_sample = [], []
    hex_owner = defaultdict(set)
    no_seed_n = no_seed_b = 0
    for code, items in conn.execute(
            "SELECT code, items FROM magnets WHERE status='ok' AND n>0"):
        try:
            arr = json.loads(items or "[]")
        except Exception:                                    # noqa: BLE001
            continue
        for x in arr:
            t = str((x or {}).get("title") or "")
            if not (x or {}).get("seeders"):
                no_seed_n += 1
                if (x or {}).get("mb"):
                    no_seed_b += 1
            h = btih(x)
            if h:
                hex_owner[h].add(code)
            if H._title_has_code(t, code):
                n_in = len({m.replace("-", "") for m in CODE_IN_TITLE.findall(t)})
                if n_in >= 2:
                    pack += 1
                    if len(pack_sample) < 3:
                        pack_sample.append((code, t[:72]))
                else:
                    hit += 1
            else:
                miss += 1
                if len(miss_sample) < 6:
                    miss_sample.append((code, t[:64]))

    print("\n== 条目级判定（%d 条）==" % (hit + pack + miss))
    print("   正常：标题含自身番号且只含一个   %d (%.1f%%)" % (hit, hit * 100.0 / (hit + pack + miss)))
    print("   合集：标题含 ≥2 个番号          %d (%.1f%%)  ← 合理，一个种子装多部" % (pack, pack * 100.0 / (hit + pack + miss)))
    print("   可疑：标题不含自身番号          %d (%.1f%%)  ← 搜错挂错" % (miss, miss * 100.0 / (hit + pack + miss)))
    print("\n   可疑样例：")
    for c, t in miss_sample:
        print("     %-12s %s" % (c, t))
    print("   合集样例：")
    for c, t in pack_sample:
        print("     %-12s %s" % (c, t))

    print("\n== 做种数字段 ==")
    print("   缺做种 %d 条，其中 %d 条有体积（说明不是解析失败，是源不给）"
          % (no_seed_n, no_seed_b))

    multi = [(h, v) for h, v in hex_owner.items() if len(v) > 1]
    print("\n== 一个种子挂多个番号 ==")
    print("   %d 个种子，涉及 %d 个番号组合；最多挂 %d 个番号"
          % (len(multi), len(multi), max((len(v) for _, v in multi), default=0)))
    print("   挂载数分布：", Counter(len(v) for _, v in multi).most_common(6))

    out = {"番号写法": dict(form), "FC2重复": len(bt & ft),
           "条目": {"正常": hit, "合集": pack, "可疑": miss},
           "缺做种": no_seed_n, "缺做种但有体积": no_seed_b,
           "多番号种子": len(multi)}
    with open(os.path.join(HERE, "_qcheck.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
