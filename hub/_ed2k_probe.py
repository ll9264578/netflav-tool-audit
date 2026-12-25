# -*- coding: utf-8 -*-
"""摸底 ltx 的 ed2k 链接结构、体积、文件名特征"""
import json
import io
import re

P = r'D:/Software/netflav-tool/hub/_tmp/ltx_items.jsonl'
rows = [json.loads(l) for l in io.open(P, encoding='utf-8') if l.strip()]
ed = [r for r in rows if str(r.get('link', '')).startswith('ed2k:')]
mg = [r for r in rows if str(r.get('link', '')).startswith('magnet:')]
print('ed2k %d / magnet %d' % (len(ed), len(mg)))


def parse_ed(l):
    p = l.split('|')
    if len(p) < 6:
        return None
    return p[2], p[3], p[4], (p[5][2:] if len(p) > 5 and p[5].startswith('h=') else '')


ok = [parse_ed(r['link']) for r in ed]
bad = [x for x in ok if not x]
ok = [x for x in ok if x]
print('可解析', len(ok), '| 解析失败', len(bad))
print('size 全数字', all(x[1].isdigit() for x in ok))
print('hash 全 32 位 hex', all(re.fullmatch(r'[0-9a-fA-F]{32}', x[2]) for x in ok))
print('name 含竖线', sum(1 for x in ok if '|' in x[0]))
print('带 aich', sum(1 for x in ok if x[3]))

nm = [x[0] for x in ok]
print('\n=== 文件名 ===')
print('平均长度', round(sum(map(len, nm)) / len(nm), 1), '最长', max(map(len, nm)))
print('含 %%XX 编码', sum(1 for s in nm if re.search(r'%[0-9A-Fa-f]{2}', s)))
print('含中文', sum(1 for s in nm if re.search(r'[\u4e00-\u9fff]', s)))
print('带 restored', sum(1 for s in nm if 'restored' in s.lower()))
print('带 _wm/水印', sum(1 for s in nm if re.search(r'_wm|watermark', s, re.I)))
print('带站标 98T/www/LTX', sum(1 for s in nm if re.search(r'98T\.la|www\.|LTX', s, re.I)))
print('纯 番号.mp4', sum(1 for s in nm if re.fullmatch(r'[A-Z0-9]+-\d+\.mp4', s, re.I)))
print('\n最长 3 个:')
for s in sorted(nm, key=len, reverse=True)[:3]:
    print('  ', len(s), s[:160])

print('\n=== 体积 ===')
print('全片总容量 TB', round(sum(int(x[1]) for x in ok) / 1048576 / 1024, 2))
raw = sum(len(r['link']) for r in ed)
pkg = sum(len(x[0]) + len(x[1]) + len(x[2]) for x in ok)
print('存完整链接 %d B = %.2f MB' % (raw, raw / 1048576))
print('只存 name+size+hash %d B = %.2f MB' % (pkg, pkg / 1048576))

print('\n=== 元数据可用性（ed2k 那 7505 条）===')
for k in ('title', 'title_zh', 'actors', 'date', 'cover', 'maker', 'genres', 'subtitle', 'size'):
    n = sum(1 for r in ed if r.get(k))
    print('  %-10s %d / %d' % (k, n, len(ed)))

print('\n=== genres 取值 top 20 ===')
g = {}
for r in ed:
    for x in (r.get('genres') or []):
        g[x] = g.get(x, 0) + 1
for k, v in sorted(g.items(), key=lambda x: -x[1])[:20]:
    print('  %-20s %d' % (k, v))

print('\n=== 封面域名分布 ===')
d = {}
for r in ed:
    u = str(r.get('cover') or '')
    m = re.match(r'https?://([^/]+)/', u)
    k = m.group(1) if m else '(空)'
    d[k] = d.get(k, 0) + 1
for k, v in sorted(d.items(), key=lambda x: -x[1]):
    print('  %-32s %d' % (k, v))
