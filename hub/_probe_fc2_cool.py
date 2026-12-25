# -*- coding: utf-8 -*-
"""FC2 冷却测试：单线程、慢速，看详情页是否恢复正常

FC2 在批量抓之后会返回「ログイン　FC2」登录页（12,819 字节），
连之前能抓的番号也会 302→404。这里测一下冷却后能否恢复，
以及多慢的频率能稳定拿到 販売日。
"""
import re, time, gzip, urllib.request, random

op = urllib.request.build_opener(urllib.request.ProxyHandler(
    {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}))
op.addheaders = [("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"),
                 ("Accept-Encoding", "gzip"), ("Accept-Language", "ja")]


def g(u, t=30):
    r = op.open(u, timeout=t)
    raw = r.read()
    if r.headers.get("Content-Encoding") == "gzip":
        raw = gzip.decompress(raw)
    return r.status, raw.decode("utf-8", "replace")


# 1) 先看列表页还能不能抓
st, h = g("https://adult.contents.fc2.com/search/?sort=date&page=1")
ids = list(dict.fromkeys(re.findall(r'href="/article/(\d{7})/"', h)))
print("列表页", st, len(h), "字节，卡片", len(ids), "部")

# 2) 隔 2 秒逐个打详情页，看恢复情况
ok = login = gone = 0
for i in ids[:5]:
    time.sleep(2.0)
    try:
        st, h = g("https://adult.contents.fc2.com/article/%s/" % i)
    except Exception as e:
        print("  %s 异常 %s" % (i, str(e)[:50]))
        continue
    tag = ("登录页" if "ログイン" in h[:4000] else
           "已下架" if "お探しの商品が見つかりませんでした" in h else
           "正常" if "販売日" in h else "未知")
    m = re.search(r"販売日[^0-9]{0,80}(\d{4})/(\d{1,2})/(\d{1,2})", h)
    print("  %-9s len%-7d %s %s" % (i, len(h), tag, "-".join(m.groups()) if m else ""))
    ok += tag == "正常"
    login += tag == "登录页"
    gone += tag == "已下架"

print("\n冷却后 5 次抽样：正常 %d 登录页 %d 下架 %d" % (ok, login, gone))
