# -*- coding: utf-8 -*-
"""从 ed2k 文件名里反推上游站点：文件名里的域名/站标就是压片人留的出处"""
import json
import io
import re
import collections

P = r'D:/Software/netflav-tool/hub/_tmp/ltx_items.jsonl'
rows = [json.loads(l) for l in io.open(P, encoding='utf-8') if l.strip()]
ed = [r for r in rows if str(r.get('link', '')).startswith('ed2k:')]


def name_of(link):
    p = str(link).split('|')
    return p[2] if len(p) > 2 else ''


names = [name_of(r['link']) for r in ed]

print('=== 文件名里的域名 ===')
dom = collections.Counter()
pat = re.compile(r'([a-z0-9][a-z0-9\-]{1,20}\.(?:com|la|net|org|me|cc|tv|info|xyz|top|vip|club|site|cc|to|in|ws|pw|tw|cn|io|co|so|link|online|fun|space|website|shop|store|live|pro|app|dev|press))', re.I)
for n in names:
    for m in pat.findall(n):
        dom[m.lower()] += 1
for k, v in dom.most_common(25):
    print('  %-28s %d' % (k, v))

print('\n=== 文件名里的 @ 前缀（XX@番号.mp4 是本站自压的标记）===')
at = collections.Counter()
for n in names:
    m = re.match(r'^([^@]{1,30})@', n)
    if m:
        at[m.group(1)] += 1
for k, v in at.most_common(20):
    print('  %-28s %d' % (k, v))

print('\n=== 品牌/工作组后缀 ===')
suf = collections.Counter()
for n in names:
    for k in ('LTX', 'restored', 'FHD', 'HD', '4K', 'uncensored', 'UC', 'leak', 'hack', 'AI'):
        if k.lower() in n.lower():
            suf[k] += 1
for k, v in suf.most_common():
    print('  %-16s %d' % (k, v))

print('\n=== 文件名样例（去掉番号前缀后剩什么）===')
seen = 0
for r in ed:
    n = name_of(r['link'])
    # 只挑带域名或 @ 的，看格式
    if ('@' in n or '.' in n.split('.mp4')[0]) and seen < 15:
        print('  ', n[:120])
        seen += 1
