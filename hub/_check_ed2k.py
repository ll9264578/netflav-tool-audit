# -*- coding: utf-8 -*-
"""校验：pool 新番号 ↔ ed2k 包 ↔ 磁力包 三者对得上。
判据（和前端同一套 key 算法）：
  magOf / edOf 都用 String(code).toUpperCase().replace(/[-\s_]/g,'')
  → 前端只能查到「去掉横线的纯大写」这种 key。
"""
import json
import gzip
import re
import io

A = r'D:/Software/netflav-tool/app-android/assets/'

off = io.open(A + 'offline.js', encoding='utf-8').read()
i = off.index("JSON.parse('") + len("JSON.parse('")
j = off.rindex("')")
raw = off[i:j].replace("\\'", "'").replace('\\\\', '\\')
d = json.loads(raw)
pool = d['pool']
print('pool', len(pool), 'at', d['at'])

ed = json.loads(gzip.open(A + 'seed_ed2k.json.gz', 'rt', encoding='utf-8').read())
mg = json.loads(gzip.open(A + 'seed_mags.json.gz', 'rt', encoding='utf-8').read())
print('ed2k 包', ed['n'], '条 /', len(ed['d']), '番号')
print('mags 包', sum(len(v) for v in mg['d'].values()), '条 /', len(mg['d']), '番号')


def jskey(code):
    return str(code or '').upper().replace('-', '').replace('_', '').replace(' ', '')


pool_keys = set(jskey(r[0]) for r in pool)
ed_keys = set(ed['d'])
mg_keys = set(mg['d'])
print()
print('ed2k 键不在 pool 里的:', len(ed_keys - pool_keys), sorted(ed_keys - pool_keys)[:8])
print('mags 键不在 pool 里的:', len(mg_keys - pool_keys), sorted(mg_keys - pool_keys)[:8])

both = ed_keys & mg_keys
print('既有磁力又有 ed2k 的番号:', len(both))
only_ed = ed_keys - mg_keys
print('只有 ed2k 没有磁力的番号:', len(only_ed))

print()
print('=== 池子里哪些是新加的（无磁力但有 ed2k）===')
newly = [r for r in pool if jskey(r[0]) in only_ed]
print('这类卡片:', len(newly))
n_cover = sum(1 for r in newly if r[4])
n_date = sum(1 for r in newly if r[3])
n_act = sum(1 for r in newly if r[5])
n_title = sum(1 for r in newly if r[1])
print('  有封面 %d · 有日期 %d · 有演员 %d · 有标题 %d' % (n_cover, n_date, n_act, n_title))
print('  样例:', json.dumps(newly[:2], ensure_ascii=False)[:300])

print()
print('=== 一条 ed2k 拼出来的链接 ===')
k = sorted(ed['d'])[0]
h, size, name = ed['d'][k][0]
link = 'ed2k://|file|%s|%d|%s|/' % (name, size, h)
print(' ', k, '->', link[:200])
print('  长度', len(link), '含竖线数', link.count('|'))

print()
print('=== 体积 / 分类 ===')
print('有码分类条数', [len(c['idx']) for c in d['cats'] if c['k'] == 'censored'])
print('全部', len(d['cats'][0]['idx']))
