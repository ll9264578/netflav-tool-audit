# -*- coding: utf-8 -*-
"""离线库导出 + /offline.json 接口自测（不联网，用已有的 codes.json 喂数据）

跑法：python test_offline_hub.py
"""
import json
import os
import sys
import threading
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import source_hub as sh   # noqa: E402

PORT = 8902
FAIL = []


def check(name, cond, extra=""):
    print(("  OK   " if cond else "  FAIL ") + name + (("  " + str(extra)) if extra else ""))
    if not cond:
        FAIL.append(name)


def main():
    codes = json.load(open(os.path.join(HERE, "codes.json"), encoding="utf-8"))
    sh._state.update({"at": time.time(), "items": codes["items"],
                      "bySource": codes.get("bySource") or {}, "errors": []})
    print("用例 1：导出文件（base = 内置 offline.js）")
    tmp = os.path.join(HERE, "_off_test.js")
    r = sh.export_offline(codes["items"], None, tmp)
    txt = open(tmp, encoding="utf-8").read()
    check("是 window.__OFFLINE 赋值", txt.startswith("/*") and "window.__OFFLINE={" in txt)
    check("合并后条数 > 内置 2571", r["n"] > 2571, r["n"])
    check("新增+合并 = 输入条数", r["added"] + r["merged"] == len(codes["items"]),
          "%d+%d" % (r["added"], r["merged"]))
    pay = r["payload"]
    check("cats 有 7 类", len(pay["cats"]) == 7)
    check("pool 每行 8 列", all(len(x) == 8 for x in pay["pool"]))
    check("索引都在范围内",
          all(0 <= i < len(pay["pool"]) for c in pay["cats"] for i in c["idx"]))
    bad = [c["n"] for c in pay["cats"] if c["idx"] and
           not all(isinstance(pay["pool"][i][0], str) for i in c["idx"][:50])]
    check("分类抽样行都是字符串番号", not bad, bad)
    os.remove(tmp)

    print("用例 2：/offline.json（无 token）")
    sh.PORT, sh.TOKEN = PORT, ""
    srv = sh.ThreadingHTTPServer(("127.0.0.1", PORT), sh.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    time.sleep(0.6)
    s = requests.Session()
    s.trust_env = False
    try:
        r1 = s.get("http://127.0.0.1:%d/offline.json" % PORT, timeout=10)
        check("HTTP 200", r1.status_code == 200, r1.status_code)
        d = r1.json()
        check("有 pool/cats/at", all(k in d for k in ("pool", "cats", "at")), list(d)[:6])
        check("pool 非空", len(d.get("pool") or []) > 1000, len(d.get("pool") or []))
        check("count 一致", d["n"] == len(d["pool"]))
        r2 = s.get("http://127.0.0.1:%d/codes.json" % PORT, timeout=10)
        check("codes.json 仍然正常", r2.status_code == 200 and r2.json()["count"] == len(codes["items"]))
    finally:
        sh.TOKEN = "abc123"
        try:
            r3 = s.get("http://127.0.0.1:%d/offline.json" % PORT, timeout=10)
            check("带 token 后无 t= 返回 403", r3.status_code == 403, r3.status_code)
            r4 = s.get("http://127.0.0.1:%d/offline.json?t=abc123" % PORT, timeout=10)
            check("带 t= 能取到", r4.status_code == 200)
        finally:
            srv.shutdown()

    print()
    if FAIL:
        print("失败 %d 项：%s" % (len(FAIL), "、".join(FAIL)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
