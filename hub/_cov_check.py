# -*- coding: utf-8 -*-
"""抽验 ltx 的 jdbstatic 封面直连可不可用（决定新卡片会不会全是灰块）"""
import json
import random
import urllib.request

P = r'D:/Software/netflav-tool/app-android/assets/offline.js'
off = open(P, encoding='utf-8').read()
i = off.index("JSON.parse('") + len("JSON.parse('")
j = off.rindex("')")
raw = off[i:j].replace("\\'", "'").replace("\\\\", "\\")
d = json.loads(raw)
pool = d['pool']
ltx = [r for r in pool if 'jdbstatic' in str(r[4])]
print('jdbstatic 封面 %d 张（池子 %d 条）' % (len(ltx), len(pool)))

random.seed(1)
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
ok = 0
for r in random.sample(ltx, 6):
    u = r[4]
    try:
        req = urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'})
        with op.open(req, timeout=12) as x:
            b = x.read(2000)
            code = x.status
        print('  OK   %s %dB  %-12s %s' % (code, len(b), r[0], u[:78]))
        ok += 1
    except Exception as e:
        print('  FAIL %-12s %s %s' % (r[0], type(e).__name__, str(e)[:52]))
print('直连成功 %d/6' % ok)
