/* netflav 磁力解析核心 —— 与 Python 版 netflav_magnet.py 逻辑一致
 * 数据来源：页面源码里的 <script id="__NEXT_DATA__"> JSON
 * 注意：站点的磁力不出现在 DOM 上，只在 JSON 里，且多挂在「相关推荐」上
 */
(function (root, factory) {
  var api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.NF = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  /* ===== 站点地址（可在 App 设置里改，防换域名） =====
   * 默认值只是出厂值；运行时用 setSite()/setSk() 覆盖，NF.SITE 走 getter 取实时值，
   * 所以改了之后所有拼 URL 的地方自动跟着变，不用重启。
   */
  var DEFAULTS = { site: 'https://netflav5.com', sk: 'https://sukebei.nyaa.si' };
  var SITE = DEFAULTS.site;
  var SK = DEFAULTS.sk;

  /* 补协议、去尾部斜杠；明显不合法的返回 fallback，免得把设置填坏了整个 App 打不开 */
  function baseUrl(u, fallback) {
    var s = String(u == null ? '' : u).trim();
    if (!s) return fallback;
    if (!/^https?:\/\//i.test(s)) s = 'https://' + s;
    s = s.replace(/\/+$/, '');
    if (!/^https?:\/\/[a-z0-9.-]+(?::\d{1,5})?(?:\/|$)/i.test(s)) return fallback;
    return s;
  }

  function nextData(html) {
    if (!html) throw new Error('页面为空');
    var m = html.match(/<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)<\/script>/);
    if (!m) {
      if (/Just a moment|请稍候|challenge-platform/i.test(html.slice(0, 3000))) {
        throw new Error('被 Cloudflare 拦住了，检查代理是否开启');
      }
      throw new Error('页面结构变了（找不到 __NEXT_DATA__），站点可能改版');
    }
    return JSON.parse(m[1]);
  }

  function searchDocs(json) {
    var st = (json && json.props && json.props.initialState) || {};
    return ((st.search || {}).docs) || [];
  }

  function videoData(json) {
    var st = (json && json.props && json.props.initialState) || {};
    var v = (st.video || {}).data;
    if (!v) throw new Error('详情页没有视频数据，可能该条目已下架');
    return v;
  }

  function parseSize(s) {
    if (!s) return 0;
    var m = String(s).toUpperCase().match(/([\d.]+)\s*([KMGT]B)/);
    if (!m) return 0;
    var n = parseFloat(m[1]), u = m[2];
    var mul = { KB: 1 / 1024, MB: 1, GB: 1024, TB: 1024 * 1024 }[u] || 0;
    return n * mul;
  }

  function btih(src) {
    var m = String(src || '').match(/btih:([a-zA-Z0-9]+)/);
    return m ? m[1].toLowerCase() : null;
  }

  function normCode(code) {
    return String(code || '').toUpperCase().replace(/[-\s_]/g, '');
  }

  /* 从详情数据里收磁力：本条 + related1 + related2，按番号匹配 */
  function collect(data, code) {
    var rows = [], seen = {}, key = normCode(code);
    var buckets = [['本条', data.magnets || []]];
    ['related1', 'related2'].forEach(function (rk) {
      (data[rk] || []).forEach(function (rel) {
        buckets.push([rel.code || rel.uCode || '', rel.magnets || []]);
      });
    });
    buckets.forEach(function (b) {
      var label = b[0], mgs = b[1];
      mgs.forEach(function (m) {
        var src = m && m.src;
        if (!src) return;
        var h = btih(src);
        if (!h || seen[h]) return;
        var blob = normCode((m.title || '') + ' ' + src + ' ' + label);
        if (key && blob.indexOf(key) === -1) return;
        seen[h] = 1;
        rows.push({
          title: m.title || '(未命名)',
          size: m.fileSize || '',
          date: m.lastUpdate || '',
          magnet: src,
          code: label,
          mb: parseSize(m.fileSize)
        });
      });
    });
    rows.sort(function (a, b) { return b.mb - a.mb; });
    return rows;
  }

  /* 标签识别：中文字幕 / 无码 / AI 修复 / 高清 */
  function tagsOf(title) {
    var t = String(title || '').toUpperCase(), raw = String(title || ''), out = [];
    if (raw.indexOf('字幕') > -1 || raw.indexOf('中字') > -1 ||
        /\[CH\]|\bSUB\b|\bCHINESE\b|CH$|-CH\b|_CH\b/.test(t)) out.push('字幕');
    if (/UNCENSORED|-UC\b|_UC\b|UC$/.test(t) || raw.indexOf('无码') > -1 || raw.indexOf('無碼') > -1) out.push('无码');
    if (/\bAI\b|LTX|DECENSOR|破解/.test(t)) out.push('AI');
    if (/\[HD\]|1080|2160|\b4K\b/.test(t)) out.push('HD');
    return out;
  }

  /* ---------- 番号识别：从一堆乱格式里把番号捞出来 ---------- */
  var NOT_CODE = /^(HD|FHD|UHD|SD|UC|CH|AI|LTX|SUB|PPV|MP4|MKV|AVI|WMV|TS|FULL|NEW|VOL|PART|NO|CD|DISC)$/;

  function toHalf(s) {
    return String(s)
      .replace(/[０-９Ａ-Ｚａ-ｚ]/g, function (c) {
        return String.fromCharCode(c.charCodeAt(0) - 0xFEE0);
      })
      .replace(/[‐‑‒–—―－＿]/g, '-')
      .replace(/[／]/g, '/')
      .replace(/[　]/g, ' ');
  }

  function pad(n, w) {
    n = String(n);
    while (n.length < w) n = '0' + n;
    return n;
  }

  /* 返回 [{code, raw}]，已去重、已归一化 */
  function parseCodes(text) {
    var src = toHalf(text).toUpperCase();
    var found = [], seen = {};
    function add(code, raw) {
      code = code.replace(/[\s_]+/g, '-').replace(/-+/g, '-').toUpperCase();
      if (seen[code]) return;
      seen[code] = 1;
      found.push({ code: code, raw: raw });
    }

    // FC2 系
    String(src).replace(/FC2[\s\-_]*(?:PPV[\s\-_]*)?(\d{5,8})/g, function (m, num, i) {
      add('FC2-' + num, m); return m;
    });
    // 六位-三位（如 123456-789）
    String(src).replace(/(?:^|[^\d])(\d{6})[\s\-_](\d{3})(?!\d)/g, function (m, a, b) {
      add(a + '-' + b, a + '-' + b); return m;
    });
    // T28-123 这类字母数字混排前缀
    String(src).replace(/(?:^|[^A-Z0-9])(T28)[\s\-_]?(\d{3})(?!\d)/g, function (m, p, n) {
      add(p + '-' + n, m.trim()); return m;
    });
    // 标准番号：字母前缀 + 数字，分隔符可有可无
    String(src).replace(/(?:^|[^A-Z0-9])([A-Z]{2,6})[\s\-_]?(\d{2,5})(?!\d)/g, function (m, p, n) {
      if (NOT_CODE.test(p)) return m;
      if (p === 'FC2') return m;
      add(p + '-' + n, (p + '-' + n));
      return m;
    });

    // 去掉常见后缀变体：CAWB-073-UC → CAWB-073
    var out = [], seen2 = {};
    found.forEach(function (x) {
      var c = x.code.replace(/-(UC|CH|C|CEN|UNCENSORED|HD|FHD|4K|8K|SUB|A|B)$/, '');
      if (seen2[c]) return;
      seen2[c] = 1;
      out.push({ code: c, raw: x.raw });
    });
    return out;
  }

  /* ---------- 榜单：分类页的列表解析 ---------- */
  /* 每个分类页的 initialState 里，列表挂在同名的键上 */
  var CATS = [
    { key: 'trending',   path: '/trending',    name: '热门' },
    { key: 'censored',   path: '/censored',    name: '有码' },
    { key: 'uncensored', path: '/uncensored',  name: '无码' },
    { key: 'chinese',    path: '/chinese-sub', name: '中文字幕' }
  ];

  function isRealCover(s) {
    s = String(s || '');
    if (!s) return false;
    if (s.slice(0, 5) === 'data:') return false;   // 占位图，1px 透明 png
    return /^https?:\/\//.test(s);
  }

  /* 把不同分类的 doc 归一化成统一结构 */
  function listItems(json, catKey) {
    var st = (json && json.props && json.props.initialState) || {};
    var box = st[catKey] || {};
    var docs = box.docs || [];
    var out = [];
    docs.forEach(function (x) {
      if (!x || !x.videoId) return;
      var cover = isRealCover(x.preview) ? x.preview
                : isRealCover(x.preview_hp) ? x.preview_hp : '';
      out.push({
        code: x.code || x.uCode || '',
        uCode: x.uCode || '',
        title: x.title_zh || x.title || '',
        cover: cover,
        date: (x.sourceDate || '').slice(0, 10),
        /* 列表页没有真实发售日（videoDate 只在详情页），这里给的是入库时间。
           标上来源，界面上不能把它当"发行日期"显示，否则按日期排序全是错的 */
        dateKind: 'source',
        videoId: x.videoId,
        actors: (x.actors || []).map(function (a) {
          return typeof a === 'string' ? a : (a && (a.name_zh || a.name)) || '';
        }).filter(Boolean).slice(0, 3),
        hasMagnets: !!x.hasMagnets,
        views: x.views || 0
      });
    });
    return { items: out, total: box.total || out.length, page: box.page || 1,
             pages: box.pages || 1, limit: box.limit || out.length };
  }

  /* 封面缩略：awsimgsrc 的 pl.jpg 是 1MB+ 原图，换 pics.dmm.co.jp 的 ps.jpg 只要 150KB 左右 */
  /* 列表缩略图地址。
     历史坑：这里原来把 awsimgsrc 的大图改回 pics 的 ps.jpg（147×200），
     等于主动降质 —— 两列卡片一格 165px，屏幕上直接糊成方块。还顺手把
     pl.jpg（800×565 横版拼贴，卡片里根本没法用）降成 ps。
     现在统一升级到 pt.jpg?w=600（竖版单张原图），只给没走过 fixCover
     的地址（电脑库直出的原始行）兜个底。 */
  function thumbUrl(u) {
    u = String(u || '');
    if (!u) return '';
    if (/pt\.jpg\?w=\d+/i.test(u)) return u;          /* 已经是升级过的，原样用 */
    var m = u.match(/^(?:https?:)?\/\/(?:[^\/]*dmm\.co\.jp\/pics_dig|pics\.dmm\.co\.jp)\/(.+?)\/([^\/]+?)p[tsl]\.jpg(?:\?.*)?$/i);
    if (m) return 'https://awsimgsrc.dmm.co.jp/pics_dig/' + m[1] + '/' + m[2] + 'pt.jpg?w=600';
    return u;
  }

  /* 列表标题里常重复番号、还带 [中字]【HD】 前缀，剔掉好让正文有空间 */
  function cleanTitle(title, code) {
    var t = String(title || '').trim();
    /* 先解 HTML 实体：上游列表页把 & 写成 &amp;，不解会直接显示成 "&amp;"
       （FC2 的标题里特别常见："素人&amp;初撮り"） */
    t = unescXml(t);
    /* FC2 的标题以 "fc2-ppv 1234567" 起头，番号本身不该留在标题里 */
    t = t.replace(/^fc2[\s\-_]*ppv[\s\-_]*(\d{5,8})[\s\-_]*/i, '');
    /* 热闹场常见的 +++ 前缀（越多表示评分越高），对阅读没意义 */
    t = t.replace(/^\++\s*/, '');
    t = t.replace(/^(?:\[(?:中字|中文字幕|無碼|无码|字幕|HD|FHD|4K|8K|AI|LTX|破解|UNCENSORED|CH)\]\s*|【(?:中字|中文字幕|無碼|无码|字幕|HD|4K)】\s*)/gi, '');
    if (!code) return t.trim();
    var key = String(code).replace(/[-\s_]/g, '').toUpperCase();
    var head = t.replace(/[-\s_]/g, '').toUpperCase();
    if (head.indexOf(key) === 0) {
      var i = 0, seen = 0;
      while (i < t.length && seen < key.length) {
        if (!/[-\s_]/.test(t.charAt(i))) seen++;
        i++;
      }
      t = t.slice(i);
    }
    return t.replace(/^[\s:\-—·]+/, '').trim();
  }

  /* 检索变体：带横线 / 不带横线，提高命中率 */
  function variants(code) {
    var v = [code];
    var noDash = code.replace(/-/g, '');
    if (noDash !== code) v.push(noDash);
    /* FC2 在站内和 BT 索引里都常写成 FC2-PPV-xxxxxxx / FC2PPVxxxxxxx */
    var m = String(code || '').toUpperCase().match(/^FC2[\s\-_]*(?:PPV[\s\-_]*)?(\d{5,8})$/);
    if (m) {
      ['FC2-PPV-' + m[1], 'FC2PPV-' + m[1], 'FC2PPV' + m[1], m[1]].forEach(function (x) {
        if (v.indexOf(x) === -1) v.push(x);
      });
    }
    return v;
  }

  /* ================= 源二：sukebei.nyaa（公开 BT 索引，RSS 直接给 infoHash） =================
   * netflav 只收录它自己的片源，很多番号在那儿压根不存在；
   * sukebei 是公开种子站，同一部片常有 [FHD]/[Reducing Mosaic]/[中文字幕] 多个版本。
   * RSS 里没有现成磁力，但有 infoHash 和标题，拼一下就是完整磁力。
   */
  function skQuery(code) {
    /* FC2 的标题都写成 FC2-PPV-5021216，用 FC2-5021216 去搜是搜不到的 */
    var q = code, m = String(code || '').toUpperCase().match(/^FC2[\s\-_]*(?:PPV[\s\-_]*)?(\d{5,8})$/);
    if (m) q = 'FC2-PPV-' + m[1];
    return q;
  }
  function skUrl(code) {
    return SK + '/?page=rss&q=' + encodeURIComponent(skQuery(code)) + '&c=0_0&f=0';
  }
  /* 多个 sukebei 镜像：同一个索引的备用域名，RSS 格式完全一致。
     域名被污染/被墙时自动换下一个，谁先返回结果就用谁，最后按 infoHash 去重合并。
     用户可在设置里改主站 SK；镜像是固定的公共备用域名。 */
  var SK_MIRRORS = ['https://sukebei.nyaa.si', 'https://sukebei.nyaa.net'];
  function skUrls(code) {
    var q = encodeURIComponent(skQuery(code)), out = [], seen = {};
    [SK].concat(SK_MIRRORS).forEach(function (base) {
      if (!base) return;
      base = String(base).replace(/\/+$/, '');
      if (seen[base]) return;
      seen[base] = 1;
      out.push(base + '/?page=rss&q=' + q + '&c=0_0&f=0');
    });
    return out;
  }

  /* ================= 源四：FC2 新番号（从 sukebei 的新货倒序里抠） =================
   * FC2 官方站有年龄门 + 动态渲染，抓不动；但 sukebei 上每部 FC2 标题里都带番号，
   * 按 id 倒序翻几页列表页，抠出 FC2-PPV-xxxxxxx 就是一张新番号表，还自带磁力。
   * 注意：sukebei 的 RSS 不认翻页参数（永远返回同一页），所以这儿走 HTML 列表页。
   */
  function skFc2Url(page) {
    return SK + '/?q=FC2-PPV&c=0_0&f=0&s=id&o=desc' + (page > 1 ? '&p=' + page : '');
  }

  /* RSS 只有一页、约 64 部新片，但它是单个小请求（~90KB），比翻 HTML 列表页稳得多，
     手机上先走这条；不够再补 HTML 页。 */
  function skFc2RssUrl() {
    return SK + '/?page=rss&q=FC2-PPV&c=0_0&f=0&s=id&o=desc';
  }

  function skFc2Rows(body) {
    body = String(body || '');
    var out = [], seen = {};
    /* HTML 列表页：一行一块，标题在 title 属性里，磁力在行内的 magnet 链接里 */
    if (/<tr class="/.test(body)) {
      var rows = body.match(/<tr class="(?:default|success)">[\s\S]*?<\/tr>/g) || [];
      rows.forEach(function (tr) {
        var tt = tr.match(/<a href="\/view\/\d+"[^>]*title="([^"]+)"/);
        if (!tt) return;
        var title = unescXml(tt[1]).replace(/\s+/g, ' ').trim();
        var m = title.toUpperCase().match(/FC2[\s\-_]*(?:PPV[\s\-_]*)?(\d{6,8})(?!\d)/);
        if (!m) return;
        var code = 'FC2-' + m[1];
        if (seen[code]) return;               /* 同一部片的多个版本只留最新那条 */
        seen[code] = 1;
        var hash = (tr.match(/magnet:\?xt=urn:btih:([a-fA-F0-9]{32,40})/) || [])[1] || '';
        var size = '', date = '', seed = 0;
        (tr.match(/<td class="text-center">[\s\S]*?<\/td>/g) || []).forEach(function (c) {
          var v = unescXml(c.replace(/<[^>]+>/g, '')).trim();
          var sm = v.match(/^([\d.,]+)\s*([KMGT]i?B)$/i);
          if (sm) size = v;
          else if (/^20\d{2}-\d{2}-\d{2}$/.test(v)) date = v;
          else if (/^\d+$/.test(v) && !seed) seed = parseInt(v, 10) || 0;
        });
        out.push({
          code: code, title: title, cover: '', date: date, videoId: '',
          views: seed, size: size,
          magnet: hash ? 'magnet:?xt=urn:btih:' + hash.toLowerCase() +
                         '&dn=' + encodeURIComponent(title) : '',
          site: 'FC2'
        });
      });
      return out;
    }
    /* RSS 兜底（不翻页，只有最新一页） */
    (body.match(/<item>[\s\S]*?<\/item>/g) || []).forEach(function (it) {
      var title = xmlPick(it, 'title');
      var m = String(title).toUpperCase().match(/FC2[\s\-_]*(?:PPV[\s\-_]*)?(\d{6,8})(?!\d)/);
      if (!m) return;
      var code = 'FC2-' + m[1];
      if (seen[code]) return;
      seen[code] = 1;
      var hash = xmlPick(it, 'nyaa:infoHash').toLowerCase();
      out.push({
        code: code,
        title: title.replace(/^[+\s]+/, '').replace(/\s+/g, ' ').trim(),
        cover: '', date: isoDate(xmlPick(it, 'pubDate')), videoId: '',
        views: parseInt(xmlPick(it, 'nyaa:seeders'), 10) || 0,
        size: xmlPick(it, 'nyaa:size'),
        magnet: /^[a-f0-9]{32,40}$/.test(hash)
          ? 'magnet:?xt=urn:btih:' + hash + '&dn=' + encodeURIComponent(title) : '',
        site: 'FC2'
      });
    });
    return out;
  }

  function unescXml(s) {
    return String(s)
      .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, '$1')
      .replace(/&lt;/g, '<').replace(/&gt;/g, '>')
      .replace(/&quot;/g, '"').replace(/&#34;/g, '"')
      .replace(/&#39;/g, "'").replace(/&apos;/g, "'")
      .replace(/&amp;/g, '&');
  }

  function xmlPick(item, tag) {
    var re = new RegExp('<' + tag + '(?:\\s[^>]*)?>([\\s\\S]*?)</' + tag + '>');
    var m = String(item || '').match(re);
    return m ? unescXml(m[1]).trim() : '';
  }

  function isoDate(s) {
    var d = new Date(s);
    if (isNaN(d.getTime())) return '';
    return d.getFullYear() + '-' + pad(d.getMonth() + 1, 2) + '-' + pad(d.getDate(), 2);
  }

  /* 标题里番号写法五花八门（SDDE-771 / SDDE771 / SDDE_771），一律压平再比，末尾带边界防 SSIS-001 撞 SSIS-0010 */
  function codeInTitle(title, code) {
    var key = normCode(code);
    if (!key) return false;
    var up = String(title || '').toUpperCase();
    /* FC2 的番号里夹着 PPV，压平后是 FC2PPV1234567，直接 indexOf 永远找不到 */
    if (/^FC2\d{5,8}$/.test(key)) {
      var re = new RegExp('FC2[\\s\\-_]*(?:PPV[\\s\\-_]*)?' + key.slice(3) + '(?!\\d)');
      return re.test(up);
    }
    var flat = up.replace(/[-\s_]/g, '');
    var i = flat.indexOf(key);
    if (i === -1) return false;
    if (/\d$/.test(key) && i + key.length < flat.length &&
        /\d/.test(flat.charAt(i + key.length))) return false;
    return true;
  }

  /* 返回 rows，字段与 netflav 的 collect() 对齐，另加 seeders */
  function skRows(xml, code) {
    var items = String(xml || '').match(/<item>[\s\S]*?<\/item>/g) || [];
    var out = [], seen = {};
    items.forEach(function (it) {
      var title = xmlPick(it, 'title');
      var hash = xmlPick(it, 'nyaa:infoHash').toLowerCase();
      if (!title || !/^[a-f0-9]{32,40}$/.test(hash) || seen[hash]) return;
      if (!codeInTitle(title, code)) return;
      var size = xmlPick(it, 'nyaa:size');
      var mb = parseSize(size);
      seen[hash] = 1;
      out.push({
        title: title,
        size: size,
        date: isoDate(xmlPick(it, 'pubDate')),
        magnet: 'magnet:?xt=urn:btih:' + hash + '&dn=' + encodeURIComponent(title),
        code: code,
        mb: mb,
        seeders: parseInt(xmlPick(it, 'nyaa:seeders'), 10) || 0
      });
    });
    /* 有种子的排前面，同种子数看体积 */
    out.sort(function (a, b) { return (b.seeders - a.seeders) || (b.mb - a.mb); });
    return out;
  }

  /* ================= 源三：厂牌官网（up-timely CMS，日本 IP 可直连） =================
   * 这些站的番号直接写在作品 URL 里：/works/detail/SNOS540 → SNOS-540
   * 列表页 /works/list/release 就是「发售中」的新作，页内按「YYYY年M月D日発売」分块
   */
  var OFFICIAL = [
    { d: 's1s1s1.com',        n: 'S1',        p: 'SNOS/OFJE' },
    { d: 'ideapocket.com',    n: 'IdeaPocket', p: 'IDPC' },
    { d: 'www.moodyz.com',    n: 'MOODYZ',    p: 'MIDA' },
    { d: 'www.madonna-av.com', n: 'Madonna',  p: 'JUR/JQJ' },
    { d: 'attackers.net',     n: 'ATTACKERS', p: 'ADN/ATID' },
    { d: 'dasdas.jp',         n: 'DasD',      p: 'DSOD' },
    { d: 'honnaka.jp',        n: '本中',      p: 'HMN' },
    { d: 'fitch-av.com',      n: 'Fitch',     p: 'JUFE/DEAB' },
    { d: 'muku.tv',           n: 'Muku',      p: 'MUDR' }
  ];

  function officialUrl(rec) {
    return 'https://' + rec.d + '/works/list/release';
  }

  /* SNOS540 → SNOS-540；纯数字或不合规的原样返回 */
  function normOfficialCode(raw) {
    var c = String(raw || '').trim().toUpperCase();
    var m = c.match(/^([A-Z]{2,6}?)(\d{2,5})$/);
    return m ? m[1] + '-' + m[2] : c;
  }

  /* 一个列表页 → [{code,title,cover,date}] */
  function parseOfficial(h, rec) {
    h = String(h || '');
    var marks = [], re = /(\d{4})年(\d{1,2})月(\d{1,2})日/g, m;
    while ((m = re.exec(h))) {
      marks.push([m.index, m[1] + '-' + pad(m[2], 2) + '-' + pad(m[3], 2)]);
    }
    var out = [], seen = {};
    var lre = /href="[^"]*\/works\/detail\/([A-Za-z0-9]+)"/g, lm;
    while ((lm = lre.exec(h))) {
      var code = normOfficialCode(lm[1]);
      if (!code || seen[code]) continue;
      /* 最近的前一个发售日 */
      var date = '';
      for (var i = 0; i < marks.length; i++) {
        if (marks[i][0] < lm.index) date = marks[i][1]; else break;
      }
      var seg = h.slice(lm.index, lm.index + 2200);
      var img = seg.match(/<img[^>]+(?:data-src|src)="([^"]+)"/);
      var tt = seg.match(/<p class="text">([\s\S]*?)<\/p>/);
      var title = tt ? unescXml(tt[1].replace(/<[^>]+>/g, '')).replace(/\s+/g, ' ').trim() : '';
      if (!title) {
        var alt = seg.match(/alt="([^"]{6,})"/);
        title = alt ? unescXml(alt[1]) : '';
      }
      seen[code] = 1;
      out.push({
        code: code,
        title: title,
        cover: img ? unescXml(img[1]) : '',
        date: date,
        site: rec ? rec.n : ''
      });
    }
    return out;
  }

  return {
    /* getter：NF.SITE 永远读到当前生效的值 */
    get SITE() { return SITE; },
    get SK() { return SK; },
    setSite: function (u) { SITE = baseUrl(u, DEFAULTS.site); return SITE; },
    setSk: function (u) { SK = baseUrl(u, DEFAULTS.sk); return SK; },
    sites: function () { return { site: SITE, sk: SK, def: { site: DEFAULTS.site, sk: DEFAULTS.sk } }; },
    CATS: CATS,
    listItems: listItems,
    cleanTitle: cleanTitle,
    thumbUrl: thumbUrl,
    parseCodes: parseCodes,
    variants: variants,
    nextData: nextData,
    searchDocs: searchDocs,
    videoData: videoData,
    collect: collect,
    tagsOf: tagsOf,
    parseSize: parseSize,
    btih: btih,
    skUrl: skUrl,
    skUrls: skUrls,
    SK_MIRRORS: SK_MIRRORS,
    skRows: skRows,
    skFc2Url: skFc2Url,
    skFc2RssUrl: skFc2RssUrl,
    skFc2Rows: skFc2Rows,
    codeInTitle: codeInTitle,
    OFFICIAL: OFFICIAL,
    officialUrl: officialUrl,
    parseOfficial: parseOfficial,
    normOfficialCode: normOfficialCode
  };
});
