# -*- coding: utf-8 -*-
"""把 ltxlib（Jasna-LTX 资源库）的目录整本抓下来

做法：不逆向它的 AES-GCM 会话，直接在 document start 把 crypto.subtle.decrypt
包一层，页面自己解出来的明文顺手抄一份；再用"滚到底"触发它的分页（60/页），
每滚一次就把 __CAP 里的密文块取回来、解压、抽 items，按 code 去重落盘。

产物：hub/_tmp/ltx_items.jsonl  每行一个作品（code/title/actors/date/maker/cover/score/...）
"""
import base64
import gzip
import json
import os
import sys
import time
import zlib

from DrissionPage import ChromiumPage, ChromiumOptions

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "_tmp")
JSONL = os.path.join(OUT_DIR, "ltx_items.jsonl")
META = os.path.join(OUT_DIR, "ltx_meta.json")

HOOK = """
window.__CAP=[];
(function(){
 try{
  var s=crypto.subtle, od=s.decrypt.bind(s);
  s.decrypt=function(){var a=arguments;return od.apply(null,a).then(function(buf){
    try{
      if(window.__CAP.length<200){
        var u8=new Uint8Array(buf), n=Math.min(u8.length,600000), out='';
        for(var i=0;i<n;i+=8192){ out+=String.fromCharCode.apply(null,u8.subarray(i,Math.min(i+8192,n))); }
        window.__CAP.push(btoa(out));
      }
    }catch(e){}
    return buf;});};
 }catch(e){}
})();
"""


def inflate(b):
    for fn in (gzip.decompress, zlib.decompress, lambda x: zlib.decompress(x, -15)):
        try:
            return fn(b).decode("utf-8", "replace")
        except Exception:
            pass
    return b.decode("utf-8", "replace")


def drain(page):
    """把页面里攒的密文块取回来，还原成 JSON 对象列表"""
    raw = page.run_js("var a=window.__CAP||[];window.__CAP=[];return a;") or []
    out = []
    for c in raw:
        try:
            txt = inflate(base64.b64decode(c))
            j = json.loads(txt)
            if isinstance(j, dict) and ("items" in j or "total" in j):
                out.append(j)
        except Exception:
            pass
    return out


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    o = ChromiumOptions()
    o.set_paths(browser_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    o.set_argument("--no-sandbox")
    o.set_argument("--disable-gpu")
    o.auto_port()
    o.headless(False)
    o.set_proxy("127.0.0.1:7897")
    page = ChromiumPage(o)
    page.add_init_js(HOOK)

    seen = {}
    total = 0
    meta = {}
    if os.path.exists(JSONL):                     # 支持断点续
        with open(JSONL, encoding="utf-8") as f:
            for line in f:
                try:
                    it = json.loads(line)
                    seen[it["code"]] = it
                except Exception:
                    pass
        print("续跑：已有 %d 条" % len(seen), flush=True)

    try:
        page.get("https://ltxlib.dpdns.org/")
        time.sleep(3)

        def enter():
            """点 18+ 闸门。这一步很容易白点：按钮在骨架屏期间就在了，
            点早了 Vue 还没挂载，页面停在免责声明 —— 之前整轮抓到 0 条就是这原因。
            所以点完必须验卡片数，不行就再来一次。"""
            for attempt in range(4):
                try:
                    page.ele("css:.btn.primary", timeout=3).click()
                except Exception:
                    pass
                for _ in range(8):
                    time.sleep(1.0)
                    n = page.run_js("return document.querySelectorAll('article.card').length") or 0
                    if n > 0:
                        return n
                page.refresh()
                time.sleep(3)
            return 0

        n0 = enter()
        print("进场卡片 %d 张" % n0, flush=True)
        if not n0:
            print("!! 进不去（CF 或渲染失败），先退出", flush=True)
            return 2
        time.sleep(2)

        f = open(JSONL, "a", encoding="utf-8")
        stall = 0
        rounds = 0
        while True:
            rounds += 1
            before = len(seen)
            page.scroll.to_bottom()
            time.sleep(1.3)
            for j in drain(page):
                if j.get("total"):
                    total = j["total"]
                for k in ("subCount", "catalogTotal", "detailsPending", "updated_at"):
                    if j.get(k) not in (None, ""):
                        meta[k] = j[k]
                if j.get("actorTotals"):
                    meta["actorTotals"] = len(j["actorTotals"])
                if j.get("makerCounts"):
                    meta["makers"] = len(j["makerCounts"])
                for it in j.get("items") or []:
                    c = str(it.get("code") or "").strip()
                    if c and c not in seen:
                        seen[c] = it
                        f.write(json.dumps(it, ensure_ascii=False) + "\n")
            f.flush()
            got = len(seen)
            print("第 %d 轮：+%d → %d / %s" % (rounds, got - before, got, total or "?"), flush=True)
            if total and got >= int(total):
                print("抓齐了", flush=True)
                break
            if got == before:
                stall += 1
                if stall >= 6:
                    print("连续 6 轮没有新增，停在 %d（可能到底或需要人工翻页）" % got, flush=True)
                    break
                # 到底了再点一次"加载更多/下一页"这类按钮
                for sel in ("text=下一页", "text=加载更多", "text=更多"):
                    e = page.ele(sel, timeout=0.5)
                    if e:
                        try:
                            e.click()
                            print("  点了", sel, flush=True)
                        except Exception:
                            pass
                        break
            else:
                stall = 0
            time.sleep(0.4)
        f.close()
    finally:
        try:
            page.quit()
        except Exception:
            pass

    meta["collected"] = len(seen)
    with open(META, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print("完成：%d 条 → %s" % (len(seen), JSONL))
    return 0


if __name__ == "__main__":
    sys.exit(main())
