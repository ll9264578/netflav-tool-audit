# -*- coding: utf-8 -*-
"""三轮：判定无码/素人番号形态，确认 mask 怎么给"""
import json
import io
import re
import collections

P = r'D:/Software/netflav-tool/hub/_tmp/ltx_items.jsonl'
rows = [json.loads(l) for l in io.open(P, encoding='utf-8') if l.strip()]
ed = [r for r in rows if str(r.get('link', '')).startswith('ed2k:')]

UNC = re.compile(r'^(?:カリビアン| Carib|1pon|10mu|HEYZO|Tokyo.?Hot|無修正|一本道|天然むすめ|'
                 r'Caribbean|Pacopacomama|Gachinco|Muramura|HEY)', re.I)

print('=== maker 里疑似无码商 ===')
c = collections.Counter()
for r in ed:
    mk = str(r.get('maker') or '')
    if UNC.search(mk):
        c[mk] += 1
print(c.most_common(20) or '（无）')

print('\n=== 番号形态异常（前后缀非纯字母+数字）===')
bad = []
for r in ed:
    code = str(r['code'])
    if not re.fullmatch(r'[A-Za-z]+-\d+|[A-Za-z]+\d+', code):
        bad.append(code)
print('异常 %d 个，样例:' % len(bad))
for x in sorted(set(bad))[:20]:
    print('  ', x)

print('\n=== 数字开头形态（素人/FC2/加勒比）===')
numf = [str(r['code']) for r in ed if re.match(r'^\d', str(r['code']))]
print(len(numf), numf[:12])

print('\n=== date 年份分布 ===')
c = collections.Counter(str(r.get('date') or '')[:4] for r in ed)
for k, v in sorted(c.items()):
    print('  %s %d' % (k or '(空)', v))

print('\n=== votes / score 范围 ===')
vs = [r.get('votes') or 0 for r in ed]
ss = [r.get('score') or 0 for r in ed]
print('votes max %d, 中位 %d, 有值 %d' % (max(vs), sorted(vs)[len(vs)//2], sum(1 for x in vs if x)))
print('score max %.2f, 有值 %d' % (max(ss), sum(1 for x in ss if x)))

print('\n=== actors 写法样例（是否需要归一）===')
a = [r for r in ed if r.get('actors')]
for r in a[:10]:
    print('  ', r['code'], r['actors'])
