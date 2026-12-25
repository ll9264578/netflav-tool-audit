/* src_adapter.js — 外部数据源适配层（第 1 步：纯解析，不发请求）
 *
 * 定位：把 DMM / javinfo / r18 三种返回结构压成项目内部统一 item，
 *       再交给现有 renderFeed / store / 离线库。UI 与缓存都不动。
 *
 * 硬约束（务必保持）：
 *   1. 本文件不发任何网络请求。只有解析 + 合并 + 拼 URL 字符串。
 *   2. 不读、不写、不打印任何凭证。拼 URL 时从 window.__CFG 取，
 *      缺 key 直接返回 null —— 宁可失败，也不发出带占位 token 的请求。
 *   3. ES5 语法（var / function，无箭头、无模板串），兼容老 WebView。
 *
 * 统一 item 形状：
 *   { code, key, title, titleJa, titleEn, cover, date, dateKind,
 *     actors[], maker, label, series, tags[], rank, views,
 *     reviews:{count,average}, mags:[{u,n}], src, srcs[], srcId }
 */
(function (G) {
  'use strict';

  /* ---------- 内部小工具 ---------- */
  function s(v) { return v == null ? '' : String(v); }
  function arr(v) { return Object.prototype.toString.call(v) === '[object Array]' ? v : (v ? [v] : []); }
  function first(a) { a = arr(a); return a.length ? a[0] : null; }
  function nm(o, k) {
    if (!o || typeof o !== 'object') return '';
    var v = o[k];
    if (v == null) return '';
    if (typeof v === 'object') return s(v.name || v.name_en || v.name_ja || '');
    return s(v);
  }

  function pad3(n) {
    n = s(n);
    while (n.length < 3) n = '0' + n;
    return n;
  }

  /* ---------- 番号归一 ---------- */

  /* 去横线空格下划线、转大写 —— 与 app.js 的 normCode 同规则，
     用作跨源去重 key（SSIS-001 / ssis 001 / ssis_001 都落 SSIS001） */
  function normCode(code) {
    return s(code).toUpperCase().replace(/[-\s_]/g, '');
  }

  /* 任意写法 → 标准番号（SSIS-001 这种带横线形式）。
     已经是合法形式就原样返回；无横线形式去前导零并补到 3 位。 */
  function stdCode(raw) {
    var t = s(raw).trim().toUpperCase();
    if (!t) return '';
    if (/^[A-Z]{2,8}-\d{2,6}$/.test(t)) return t;
    var flat = t.replace(/[\s_]/g, '');
    var m = flat.match(/^([A-Z]{2,8})(\d{1,6})$/);
    if (m) return m[1] + '-' + pad3(s(parseInt(m[2], 10)));
    return t;                                  /* 不认识就原样回去，至少不丢 */
  }

  /* DMM 的 content_id（ssis00123）→ SSIS-123。
     旧式 content_id 形如 h_068mxgs00123，规则不适用，返回 '' 让调用方兜底。 */
  function dmmCode(cid) {
    var t = s(cid).trim().toLowerCase();
    if (!t) return '';
    var m = t.match(/^([a-z]{2,8})(\d{3,6})$/);
    if (!m) return '';
    return m[1].toUpperCase() + '-' + pad3(s(parseInt(m[2], 10)));
  }

  /* ---------- 封面 ---------- */

  /* DMM 官方封面升级：pics 的 ps.jpg 只有 147×200，两列卡片一放大就糊。
     awsimgsrc 的 pics_dig/<同名>pt.jpg 是同一张竖版海报的原图，?w=600 约 600×853，
     实测 14/14 可直连、单张 80-180KB。pl.jpg 是横版多图拼贴（三个女优 + 小图），
     卡片里没法用，所以这里一并归到 pt。
     注意：这个函数同时是本地封面缓存的 key 生成器（covHydrate 用它归一），
     规则必须和 hub/source_hub.py 的 fix_cover、make_builtin.py 的 fix_cover
     一字不差，否则两边 md5 对不上，缓存永远命不中。 */
  var COV_W = 600;
  var PT1 = /^(?:https?:)?\/\/[^\/]*dmm\.co\.jp\/pics_dig\/(.+?)\/([^\/]+?)p[tsl]\.jpg(?:\?.*)?$/i;
  var PT2 = /^(?:https?:)?\/\/pics\.dmm\.co\.jp\/(.+?)\/([^\/]+?)p[tsl]\.jpg(?:\?.*)?$/i;
  function fixCover(u) {
    u = s(u).trim();
    if (!u) return '';
    var m = u.match(PT1) || u.match(PT2);
    if (m) return 'https://awsimgsrc.dmm.co.jp/pics_dig/' + m[1] + '/' + m[2] + 'pt.jpg?w=' + COV_W;
    if (!/\.(?:jpe?g|png|webp)$/i.test(u)) u += '.jpg';
    return u;
  }

  /* 封面优先级：官方 DMM 大图 > r18 官方 jacket > 其余 CDN。
     同一档内取更长的 URL（通常是大尺寸）。 */
  var COVER_HOSTS = [
    ['pics.dmm.co.jp', 1],
    ['awsimgsrc.dmm.co.jp', 1],
    ['r18.dev', 2],
    ['javdatabase.com', 3],
    ['javbus.com', 4]
  ];
  function coverRank(u) {
    if (!u) return 99;
    var host = s(u).toLowerCase();
    for (var i = 0; i < COVER_HOSTS.length; i++) {
      if (host.indexOf(COVER_HOSTS[i][0]) > -1) return COVER_HOSTS[i][1];
    }
    return 10;
  }
  function betterCover(a, b) {
    if (!a) return b || '';
    if (!b) return a;
    var ra = coverRank(a), rb = coverRank(b);
    if (ra !== rb) return ra < rb ? a : b;
    return s(b).length > s(a).length ? b : a;
  }

  /* ---------- item 工厂 ---------- */
  function mkItem(src, o) {
    o = o || {};
    var code = stdCode(o.code || '');
    return {
      code: code,
      key: normCode(code),
      title: s(o.title || ''),
      titleJa: s(o.titleJa || ''),
      titleEn: s(o.titleEn || ''),
      cover: fixCover(o.cover || ''),
      date: s(o.date || '').slice(0, 10),
      dateKind: s(o.dateKind || 'release'),      /* release=发行日, source=收录日 */
      actors: arr(o.actors).filter(function (x) { return !!x; }).slice(0, 6),
      maker: s(o.maker || ''),
      label: s(o.label || ''),
      series: s(o.series || ''),
      tags: arr(o.tags).filter(function (x) { return !!x; }),
      rank: o.rank || 0,
      views: o.views || 0,
      reviews: o.reviews || null,
      mags: arr(o.mags),
      src: src,
      srcs: [src],
      srcId: s(o.srcId || '')
    };
  }

  /* ---------- DMM / FANZA Affiliate v3: ItemList ----------
   * GET https://api.dmm.com/affiliate/v3/ItemList
   *   ?api_id=&affiliate_id=&site=FANZA&service=digital&floor=videoa
   *   &hits=100&offset=0&sort=rank&output=json
   * 返回 { result: { status, items:[...] } }
   * sort=rank 时数组顺序即榜位，rank 由 index 推。
   */
  function fromDMM(json) {
    var items = (json && json.result && json.result.items) || [];
    if (!items.length) return [];
    var out = [];
    for (var i = 0; i < items.length; i++) {
      var it = items[i] || {};
      var info = it.iteminfo || {};
      var img = it.imageURL || {};
      var code = dmmCode(it.content_id);
      if (!code) continue;
      out.push(mkItem('dmm', {
        code: code,
        title: it.title,
        cover: img.large || img.list || img.small,
        date: it.date,
        actors: arr(info.actress).map(function (a) { return s(a && (a.name || a.ruby)); }),
        maker: nm(first(info.maker), 'name') || s(first(info.maker) && first(info.maker).name),
        label: s(first(info.label) && first(info.label).name),
        series: s(first(info.series) && first(info.series).name),
        tags: arr(info.genre).map(function (g) { return s(g && g.name); }),
        rank: i + 1,
        reviews: it.review ? { count: it.review.count || 0, average: it.review.average || 0 } : null,
        srcId: s(it.content_id)
      }));
    }
    return out;
  }

  /* ---------- javinfo: POST /movie ----------
   * 头 x-javinfo-key；body { q:'SSIS-001', providers?:'fanza,javdb,magneto' }
   * 返回 { q, source, result:{ dvdId, titleEn, titleJa, actresses[],
   *        makers[], label, series, releaseDate, runtimeMins,
   *        jacketFullUrl, galleryFull, extra:{ torrents[], downloadLinks[] } } }
   */
  function fromJavinfo(json) {
    var r = json && json.result;
    if (!r) return [];
    var src = s(json.source || 'javinfo') || 'javinfo';
    var ex = r.extra || {};
    var mags = [];
    arr(ex.torrents).forEach(function (t) {
      if (t && t.magnetUri) mags.push({ u: s(t.magnetUri), n: t.seeds || 0 });
    });
    arr(ex.downloadLinks).forEach(function (d) {
      if (d && d.magnet) mags.push({ u: s(d.magnet), n: d.seeds || 0 });
    });
    return [mkItem(src === 'javdb' ? 'javdb' : 'javinfo', {
      code: r.dvdId || json.q,
      title: r.titleJa || r.titleEn,
      titleJa: r.titleJa,
      titleEn: r.titleEn,
      cover: r.jacketFullUrl,
      date: r.releaseDate,
      actors: arr(r.actresses),
      maker: s(first(r.makers) || r.maker || ''),
      label: s(r.label || ''),
      series: s(r.series || ''),
      tags: arr(r.categories || r.tags),
      mags: mags,
      srcId: s(r.dvdId)
    })];
  }

  /* ---------- r18.dev: /detail/-/dvd_id=<CODE>/json ----------
   * 先拿 content_id，再 GET /detail/-/combined=<content_id>/json。
   * 返回对象本身（无外层包裹），字段形如：
   *   dvd_id, title_en, title_ja, release_date, runtime_mins,
   *   maker_name_en, label_name_en, series_name_en,
   *   actresses[{name_romaji,name_kanji}], categories[{name_en}],
   *   jacket_full_url, sample_url
   */
  function fromR18(json) {
    if (!json || !(json.dvd_id || json.content_id)) return [];
    var act = arr(json.actresses).map(function (a) {
      if (!a) return '';
      return s(a.name_romaji || a.name_kanji || a.name);
    });
    return [mkItem('r18', {
      code: json.dvd_id,
      title: json.title_ja || json.title_en,
      titleJa: json.title_ja,
      titleEn: json.title_en,
      cover: json.jacket_full_url,
      date: json.release_date,
      actors: act,
      maker: s(json.maker_name_en || ''),
      label: s(json.label_name_en || ''),
      series: s(json.series_name_en || ''),
      tags: arr(json.categories).map(function (c) { return s(c && c.name_en); }),
      srcId: s(json.content_id || '')
    })];
  }

  /* ---------- 合并 ----------
   * 规则（与 store.js 的字段级合并同思路，但不含墓碑，因为这是「抓取结果」不是「用户数据」）：
   *   - 同 key 合并，srcs 并集
   *   - 封面按 host 优先级择优，绝不因为「后到的源」就把 DMM 官方大图顶掉
   *   - 日期：release 优先于 source；同 kind 保留先到的
   *   - 演员/标签并集，maker/label/series 取首个非空
   *   - rank 取最小（多个源都带榜位时取更靠前的）
   *   - 磁力按 URI 去重
   */
  function absorb(dst, it) {
    var i;
    for (i = 0; i < it.srcs.length; i++) {
      if (dst.srcs.indexOf(it.srcs[i]) === -1) dst.srcs.push(it.srcs[i]);
    }
    dst.cover = betterCover(dst.cover, it.cover);
    if (it.date) {
      if (!dst.date) { dst.date = it.date; dst.dateKind = it.dateKind; }
      else if (dst.dateKind === 'source' && it.dateKind === 'release') {
        dst.date = it.date; dst.dateKind = 'release';
      }
    }
    if (!dst.title && it.title) dst.title = it.title;
    if (!dst.titleJa && it.titleJa) dst.titleJa = it.titleJa;
    if (!dst.titleEn && it.titleEn) dst.titleEn = it.titleEn;
    it.actors.forEach(function (a) {
      if (dst.actors.indexOf(a) === -1 && dst.actors.length < 6) dst.actors.push(a);
    });
    it.tags.forEach(function (t) {
      if (dst.tags.indexOf(t) === -1) dst.tags.push(t);
    });
    if (!dst.maker && it.maker) dst.maker = it.maker;
    if (!dst.label && it.label) dst.label = it.label;
    if (!dst.series && it.series) dst.series = it.series;
    if (!dst.rank || (it.rank && it.rank < dst.rank)) dst.rank = it.rank || dst.rank;
    if ((it.views || 0) > (dst.views || 0)) dst.views = it.views;
    if (!dst.reviews && it.reviews) dst.reviews = it.reviews;
    var seen = {};
    dst.mags.forEach(function (m) { seen[m.u] = 1; });
    it.mags.forEach(function (m) { if (m.u && !seen[m.u]) { seen[m.u] = 1; dst.mags.push(m); } });
    if (!dst.srcId && it.srcId) dst.srcId = it.srcId;
    return dst;
  }

  function merge(lists) {
    var map = {}, order = [], out = [];
    arr(lists).forEach(function (list) {
      arr(list).forEach(function (it) {
        if (!it) return;
        var key = it.key || normCode(it.code);
        if (!key) return;
        if (!map[key]) {
          map[key] = it;
          order.push(key);
        } else {
          absorb(map[key], it);
        }
      });
    });
    for (var i = 0; i < order.length; i++) out.push(map[order[i]]);
    /* 有榜位的排前面，其余按日期倒序 */
    out.sort(function (a, b) {
      var ra = a.rank || 9999, rb = b.rank || 9999;
      if (ra !== rb) return ra - rb;
      return s(b.date) > s(a.date) ? 1 : (s(b.date) < s(a.date) ? -1 : 0);
    });
    return out;
  }

  /* ---------- 转到现有离线库结构 ----------
   * pool 8 元组：[code, title(<=60), views, date(10), cover, actors(2), brand, mask]
   * 与 make_offline.py 完全一致，可直接喂 offdb().pool。
   */
  var CAT_BIT = { trending: 1, censored: 2, uncensored: 4, chinese: 8, off: 16, gen: 32 };

  function maskOf(cats) {
    var m = 0;
    arr(cats).forEach(function (c) { m |= (CAT_BIT[c] || 0); });
    return m;
  }

  function toPool(items, cats) {
    var out = [];
    arr(items).forEach(function (it) {
      if (!it || !it.code) return;
      var title = s(it.title).replace(/\s+/g, ' ').slice(0, 60);
      out.push([
        s(it.code).toUpperCase(),
        title,
        it.views || 0,
        s(it.date).slice(0, 10),
        s(it.cover),
        arr(it.actors).slice(0, 2),
        s(it.maker || ''),
        maskOf(cats)
      ]);
    });
    return out;
  }

  /* ---------- 只拼 URL，不发请求 ----------
   * 凭证从 window.__CFG 读；缺失返回 null（不要发半成品请求）。
   */
  function cfg(k) {
    var c = (G.__CFG || {});
    return s(c[k] || '');
  }

  function qs(o) {
    var parts = [];
    for (var k in o) {
      if (!Object.prototype.hasOwnProperty.call(o, k)) continue;
      if (o[k] === undefined || o[k] === null || o[k] === '') continue;
      parts.push(encodeURIComponent(k) + '=' + encodeURIComponent(o[k]));
    }
    return parts.join('&');
  }

  var endpoints = {
    /* DMM 榜单：sort=rank，hits<=100，offset<=9900 */
    dmmList: function (opt) {
      opt = opt || {};
      var id = cfg('dmmApiId'), aff = cfg('dmmAffiliateId');
      if (!id || !aff) return null;
      var q = qs({
        api_id: id, affiliate_id: aff,
        site: opt.site || 'FANZA',
        service: opt.service || 'digital',
        floor: opt.floor || 'videoa',
        hits: Math.min(opt.hits || 100, 100),
        offset: Math.min(opt.offset || 0, 9900),
        sort: opt.sort || 'rank',
        keyword: opt.keyword || '',
        output: 'json'
      });
      return 'https://api.dmm.com/affiliate/v3/ItemList?' + q;
    },
    javinfoMovie: function (code, providers) {
      return cfg('javinfoKey') ? { url: 'https://api.javinfo.dev/movie', q: s(code), providers: providers || '' } : null;
    },
    r18ByDvd: function (code) {
      var c = stdCode(code);
      return c ? 'https://r18.dev/videos/vod/movies/detail/-/dvd_id=' + encodeURIComponent(c) + '/json' : null;
    },
    r18ByContent: function (cid) {
      return cid ? 'https://r18.dev/videos/vod/movies/detail/-/combined=' + encodeURIComponent(s(cid)) + '/json' : null;
    }
  };

  /* ---------- 覆盖率统计（验证用，不发请求） ---------- */
  function stats(items) {
    var n = 0, cover = 0, date = 0, actors = 0, maker = 0, mags = 0, bySrc = {};
    arr(items).forEach(function (it) {
      if (!it) return;
      n++;
      if (it.cover) cover++;
      if (it.date) date++;
      if (it.actors && it.actors.length) actors++;
      if (it.maker) maker++;
      if (it.mags && it.mags.length) mags++;
      arr(it.srcs).forEach(function (x) { bySrc[x] = (bySrc[x] || 0) + 1; });
    });
    return { n: n, cover: cover, date: date, actors: actors, maker: maker, mags: mags, bySrc: bySrc };
  }

  G.__SRC = {
    normCode: normCode,
    stdCode: stdCode,
    dmmCode: dmmCode,
    fixCover: fixCover,
    fromDMM: fromDMM,
    fromJavinfo: fromJavinfo,
    fromR18: fromR18,
    merge: merge,
    toPool: toPool,
    maskOf: maskOf,
    stats: stats,
    endpoints: endpoints,
    CAT_BIT: CAT_BIT
  };
})(typeof window !== 'undefined' ? window : this);
