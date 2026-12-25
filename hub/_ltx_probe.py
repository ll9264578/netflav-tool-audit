# -*- coding: utf-8 -*-
"""ltxlib 明文探测：挂 crypto.subtle.decrypt，拿接口明文（多半是 deflate 压缩的 JSON）

为什么这么做：站点所有 /api/* 都要求 X-LTX-Session 加密会话，
自己去逆向那套 AES-GCM + 签名太重，而页面自己会解密 ——
在 document start 就把 decrypt 包一层，明文顺手抄一份出来。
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
OUT = os.path.join(HERE, "_tmp")
HOOK = """
window.__CAP=[];
(function(){
 try{
  var s=crypto.subtle, od=s.decrypt.bind(s);
  s.decrypt=function(){var a=arguments;return od.apply(null,a).then(function(buf){
    try{
      if(window.__CAP.length<80){
        var u8=new Uint8Array(buf), n=Math.min(u8.length,400000), out='';
        for(var i=0;i<n;i+=8192){ out+=String.fromCharCode.apply(null,u8.subarray(i,Math.min(i+8192,n))); }
        window.__CAP.push(btoa(out));
      }
    }catch(e){}
    return buf;});};
 }catch(e){}
})();
"""


def inflate(b):
    for name, fn in (("gzip", gzip.decompress),
                     ("zlib", zlib.decompress),
                     ("deflate-raw", lambda x: zlib.decompress(x, -15))):
        try:
            return name, fn(b).decode("utf-8", "replace")
        except Exception:
            pass
    return "plain", b.decode("utf-8", "replace")


def main():
    o = ChromiumOptions()
    o.set_paths(browser_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    o.set_argument("--no-sandbox")
    o.set_argument("--disable-gpu")
    o.auto_port()
    o.headless(False)
    o.set_proxy("127.0.0.1:7897")
    p = ChromiumPage(o)
    p.add_init_js(HOOK)
    try:
        p.get("https://ltxlib.dpdns.org/")
        time.sleep(3)
        try:
            p.ele("css:.btn.primary", timeout=5).click()
        except Exception:
            pass
        time.sleep(6)
        for _ in range(3):
            p.scroll.down(2500)
            time.sleep(1.2)
        cap = p.run_js("return window.__CAP") or []
        print("捕获 %d 条" % len(cap))
        out = []
        for i, c in enumerate(cap):
            b = base64.b64decode(c)
            name, txt = inflate(b)
            out.append(txt)
            print("--- #%d %s 原始 %dB → %d 字符" % (i, name, len(b), len(txt)))
            print("    " + txt[:300].replace("\n", " "))
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, "ltx_plain.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
    finally:
        p.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
