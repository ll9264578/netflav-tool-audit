# -*- coding: utf-8 -*-
"""任务 A：采集番号（双机协作）。

跟磁力任务分开：这个任务只回答「有什么片子」，不碰磁力。
领活单位不是番号（番号正是要采出来的东西），而是「源×页」：
  nf:<cat>:p<n>   netflav 分类页
  nf:g:<genre>    netflav 题材
  off:<maker>     厂牌官网发售列表
  ltx:all         ltxlib 离线产物（不联网，直接读本地 jsonl）

流程：claim 单位 → 抓 → report（hs 放番号 code，账本天然双机镜像）
     → 元数据另写 _harvest_items.jsonl，供合并进番号池。

用法：
  python code_harvest.py --dry                  只看会领哪些单位
  python code_harvest.py --limit 3              只跑 3 个单位（验证用）
  python code_harvest.py --pages 2              每个分类抓 2 页
  python code_harvest.py --proxy http://127.0.0.1:7897
  python code_harvest.py --export               导出账本里的番号清单
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import coord  # noqa: E402

import source_hub as SH  # noqa: E402  （复用现成的解析函数，不重复造）

TASK = "code-harvest"          # 双机任务名必须逐字一致
ITEMS = os.path.join(HERE, "_harvest_items.jsonl")
OUT = os.path.join(HERE, "_harvest_codes.json")
CARD = "番号采集·" + (os.environ.get("COMPUTERNAME") or "pc")


def _arg(name, default=None):
    a = sys.argv
    if name in a and a.index(name) + 1 < len(a):
        return a[a.index(name) + 1]
    return default


def units(pages=3, with_official=True, with_genre=True):
    """把采集工作切成可领取的单位。顺序固定，两台机器拿到的是同一张清单。"""
    u = ["nf:%s:p%d" % (sid, p) for sid, _, _, _ in SH.CATS for p in range(1, pages + 1)]
    if with_genre:
        u += ["nf:g:%s" % g for g in SH.GENRES]
    if with_official:
        u += ["off:%s" % name for _, name in SH.OFFICIAL]
    u.append("ltx:all")
    return u


def grab(unit, pages, proxy):
    """抓一个单位，返回条目列表。网络失败抛异常（由调用方 release，不记 miss）。"""
    if unit == "ltx:all":
        out = []
        fp = os.path.join(HERE, "_tmp", "ltx_items.jsonl")
        if os.path.isfile(fp):
            for ln in open(fp, encoding="utf-8"):
                try:
                    o = json.loads(ln)
                except Exception:
                    continue
                code = SH.norm_code(o.get("code") or "")
                if not code:
                    continue
                out.append({"code": code, "title": o.get("title") or "",
                            "cover": o.get("cover") or "", "date": (o.get("date") or "")[:10],
                            "actors": o.get("actors") or [], "src": "ltx"})
        return out

    SH.PROXY = proxy            # session() 每次读全局 PROXY，这里覆盖掉会话注入的坏代理
    s = SH.session()
    if unit.startswith("nf:g:"):
        g = unit.split(":", 2)[2]
        url = SH.SITE + "/all?genre=" + __import__("urllib.parse", fromlist=["quote"]).quote(g)
        st = SH.state_of(SH.fetch(s, url)).get("all") or {}
        return [SH.one_doc(x, "gen", g) for x in (st.get("docs") or []) if SH.one_doc(x, "gen", g)]

    if unit.startswith("off:"):
        name = unit.split(":", 1)[1]
        host = next((h for h, n in SH.OFFICIAL if n == name), None)
        if not host:
            return []
        r = s.get("https://%s/works/list/release" % host, timeout=20)
        r.raise_for_status()
        return SH.parse_official(r.text, name)

    if unit.startswith("nf:"):
        sid, tail = unit.split(":", 1)
        p = int(tail.split(":")[1])
        cat = next((c for c in SH.CATS if c[0] == sid), None)
        if not cat:
            return []
        url = SH.SITE + cat[3] if p == 1 else "%s?%s=%d" % (SH.SITE + cat[3], "page", p)
        st = SH.state_of(SH.fetch(s, url)).get(cat[2]) or {}
        return [d for d in (SH.one_doc(x, sid, cat[1]) for x in (st.get("docs") or [])) if d]

    return []


def upload_items(force=False):
    """把本机的番号清单推到状态墙收件箱，自动镜像对端（跟 wls 回传同一条路）。"""
    board, _ = coord._authority()
    if not board or not os.path.isfile(ITEMS):
        return 0
    raw = open(ITEMS, "rb").read()
    if not raw:
        return 0
    name = "code-harvest-%s.jsonl" % coord.SELF.lower()
    try:
        req = __import__("urllib.request", fromlist=["Request"]).Request(
            board + "/upload?name=" + name, data=raw,
            headers={"Content-Type": "application/octet-stream"})
        with coord.NO_PROXY.open(req, timeout=20) as r:
            return 1 if json.loads(r.read().decode("utf-8")).get("ok") else 0
    except Exception as e:
        print("  收件箱推送失败（本机数据仍在 %s）：%s" % (ITEMS, str(e)[:50]), flush=True)
        return 0


def export_codes():
    """从本机 + 收件箱里两台机器的清单文件汇总番号（去重）。"""
    board, _ = coord._authority()
    inbox = os.path.join(HERE, "_stateboard_inbox")
    codes, units = set(), {}
    files = [ITEMS]
    if os.path.isdir(inbox):
        files += [os.path.join(inbox, f) for f in sorted(os.listdir(inbox))
                  if "code-harvest-" in f and f.endswith(".jsonl")]
    for fp in files:
        try:
            fh = open(fp, encoding="utf-8")
        except Exception:
            continue
        with fh:
            for ln in fh:
                try:
                    o = json.loads(ln)
                except Exception:
                    continue
                c = coord.norm(o.get("code") or "")
                if c:
                    codes.add(c)
                    units[o.get("unit") or "?"] = units.get(o.get("unit") or "?", 0) + 1
    res = {"task": TASK, "codes": sorted(codes), "n": len(codes),
           "units": units, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    return OUT, res["n"], len(units)


def main():
    task = _arg("--task", TASK)
    pages = int(_arg("--pages", "3"))
    proxy = _arg("--proxy", "http://127.0.0.1:7897")
    limit = int(_arg("--limit", "0") or 0)
    todo = units(pages)

    if "--dry" in sys.argv:
        print(json.dumps({"task": task, "units": len(todo), "first": todo[:8]}, ensure_ascii=False))
        return
    if "--export" in sys.argv:
        fp, n, un = export_codes()
        print(json.dumps({"out": fp, "codes": n, "units_done": un}, ensure_ascii=False))
        return

    queue = todo[:limit] if limit else todo
    granted = coord.claim(task, queue)
    print("单位 %d，领到 %d，本机 %s，板 %s" %
          (len(queue), len(granted), coord.SELF, coord._authority()[0]), flush=True)
    if not granted:
        return

    done, neterr, consec = [], 0, 0
    fo = open(ITEMS, "a", encoding="utf-8")
    with fo:
        for unit in granted:
            try:
                items = grab(unit, pages, proxy)
            except Exception as e:
                neterr += 1
                consec += 1
                coord.release(task, [unit])     # 网络失败不是「没片子」，还回去下次重来
                print("[    ] %-16s 失败 %s（已还回）" % (unit, str(e)[:50]), flush=True)
                if consec >= 6:
                    print("!! 连续 6 次失败，停跑", flush=True)
                    break
                continue
            consec = 0
            codes = []
            for it in items:
                if not it or not it.get("code"):
                    continue
                c = coord.norm(it["code"])
                codes.append(c)
                fo.write(json.dumps(dict(it, unit=unit, host=coord.SELF,
                                         at=time.strftime("%Y-%m-%d %H:%M:%S")),
                                    ensure_ascii=False) + "\n")
            fo.flush()
            # 账本只记完成状态，hs 留空：番号元数据走收件箱，绝不混进磁力库
            coord.report(task, unit, [], "ok" if codes else "miss")
            done.append(unit)
            print("[%3d] %-16s %d 个番号" % (len(done), unit, len(codes)), flush=True)
            coord.card(CARD, min(99, 100.0 * len(done) / max(len(granted), 1)),
                       "本机采 %d 单位 / %d 番号" % (len(done), sum(1 for _ in open(ITEMS, encoding="utf-8"))))
            time.sleep(0.5)

    coord.pull(task)
    upload_items()
    fp, n, un = export_codes()
    print("收尾：本机 %d 单位，清单镜像已推；导出 %s：%d 个番号" % (un, fp, n), flush=True)


if __name__ == "__main__":
    main()
