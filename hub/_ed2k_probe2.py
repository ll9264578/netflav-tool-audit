# -*- coding: utf-8 -*-
"""二轮摸底：subtitle 内容、maker 分布、新番号形态、能否判有码/无码"""
import json
import io
import re
import collections
import gzip

P = r'D:/Software/netflav-tool/hub/_tmp/ltx_items.jsonl'
rows = [json.loads(l) for l in io.open(P, encoding='utf-8') if l.strip()]
ed = [r for r in rows if str(r.get('link', '')).startswith('ed2k:')]

print('=== subtitle 样例 ===')
sub = [r for r in ed if r.get('subtitle')]
print('有值', len(sub), '/', len(ed))
for r in sub[:6]:
    print('  ', r['code'], '|', repr(r.get('subtitle'))[:120])

print('\n=== subtitle 取值分布 top 15 ===')
c = collections.Counter(str(r.get('subtitle'))[:40] for r in sub)
for k, v in c.most_common(15):
    print('  %-42s %d' % (k, v))

print('\n=== maker top 25 ===')
c = collections.Counter(str(r.get('maker') or '(空)') for r in ed)
for k, v in c.most_common(25):
    print('  %-28s %d' % (k, v))

print('\n=== 番号形态（ed2k）===')
def form(x):
    return re.sub(r'\d+', '#', str(x).upper())
c = collections.Counter(form(r['code']) for r in ed)
for k, v in c.most_common(12):
    print('  %-24s %d' % (k, v))

print('\n=== 新番号（不在 pool 的）===')
def norm(x):
    x = str(x).strip().upper()
    x = re.sub(r'[^A-Z0-9]', '', x)
    if re.match(r'^\d{6,8}$', x):
        return 'FC2' + x
    return x

pool = set(x.strip() for x in io.open(
    r'D:/Software/netflav-tool/app-android/_tmp/pool_codes.txt', encoding='utf-8') if x.strip())
pn = set(norm(x) for x in pool)
j = json.loads(gzip.open(r'D:/Software/netflav-tool/app-android/assets/seed_mags.json.gz',
                         'rt', encoding='utf-8').read())
mn = set(norm(k) for k in j['d'])
edn = set(norm(r['code']) for r in ed)

new = edn - pn
print('新番号', len(new), '（pool 现有 %d）' % len(pn))
print('新番号形态 top:')
c = collections.Counter(form(x) for x in new)
for k, v in c.most_common(8):
    print('  %-24s %d' % (k, v))

# 新番号里有多少与已有磁力库重名（说明只是 pool 没收录但磁力有）
print('\n新番号中磁力库已有链的:', len(new & mn))

# 抽样看新番号元数据完整度
def rec(code_raw):
    for r in ed:
        if norm(r['code']) == code_raw:
            return r
    return None

sample = list(new)[:8]
print('\n=== 新番号抽样 ===')
for s in sample:
    r = rec(s)
    if not r:
        continue
    print('  %-12s date=%s cover=%s actors=%s title=%s' % (
        r['code'], r.get('date'), 'Y' if r.get('cover') else 'N',
        (r.get('actors') or [])[:2], str(r.get('title'))[:36]))

# 看 pool 里 code 的实际写法
print('\n=== pool code 写法样例 ===')
print(list(pool)[:10])
