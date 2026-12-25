/* 统一检索层 —— 把离线库的紧凑数组归一成统一条目，并提供筛选/分面计数
 *
 * 为什么单独一层：离线库（offline.js，2571 条紧凑数组）和电脑端 codes.json
 * （对象结构、字段命名不同）原本各查各的，筛选没法跨源组合。这里做一次归一，
 * 上层只认一种条目结构。
 *
 * 字段来源（离线库 pool 是 8 元素数组）：
 *   [0] code  [1] title  [2] views  [3] date
 *   [4] cover [5] actors [6] site(番号前缀) [7] 分类位掩码
 *
 * [7] 的位含义（对 cats 交叉验证过：censored 全部含 bit1、uncensored 全部是 4、
 * chinese 全部含 bit3、trending 全部含 bit0）：
 *   bit0=1 热门   bit1=2 有码   bit2=4 无码   bit3=8 中文字幕
 *
 * 派生字段：
 *   series  = site（实测 2485/2571 与 code 前缀一致，其余是"其他/素人编号"，
 *             这类没有前缀可用，就按 code 的字母前缀兜底）
 *   quality = 从标题里抠 4K/8K/FHD/HD/1080p —— 离线库标题里几乎没有画质标记
 *             （带 4K 的仅 25 条 / 1%），有磁力时上层会补 dn 里的标记
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.FILTER = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var BIT = { hot: 1, censored: 2, uncensored: 4, sub: 8 };
  var QUALITY_RX = /(?:^|[^A-Z0-9])(4K|8K|2160P?|FHD|1080P?|720P?|HD|SD)(?:[^A-Z0-9]|$)/i;

  /* 维度定义：t 是界面上的分组标题，multi 表示同组内多选是 OR 还是 AND
   * tags 用 AND——"有码"和"中文字幕"是两个独立属性，要同时满足；
   * 而 series/actors/quality 是"任选其一"，用 OR。 */
  var DIMS = [
    { k: 'series', t: '系列', multi: 'or' },
    { k: 'tags',   t: '属性', multi: 'and' },
    { k: 'actors', t: '演员', multi: 'or' },
    { k: 'genres', t: '题材', multi: 'or' },
    { k: 'quality',t: '画质', multi: 'or' },
    { k: 'years',  t: '年份', multi: 'or' }
  ];

  /* 年份取 date 前 4 位（ISO YYYY-MM-DD）。date 可能是真发售日也可能是收录日，
     这里不区分——用户勾「2024」就是想要日期落在 2024 的作品，语义直白。 */
  function yearOf(e) {
    if (e.year) return e.year;
    var d = String(e.date || '');
    return /^\d{4}/.test(d) ? d.slice(0, 4) : '';
  }

  var TAG_LABEL = { hot: '热门', censored: '有码', uncensored: '无码', sub: '中文字幕' };
  var TAG_ORDER = ['hot', 'censored', 'uncensored', 'sub'];

  var idx = null, builtFrom = 0;
  /* 双数据集：本机离线库 / 电脑全量库缓存。
     两份索引各自缓存，切换时只换指针，不重建 —— 2.6 万条 build 一次几十毫秒，
     来回切 Tab 不该每次都等。 */
  var _sets = { local: { pool: null, idx: null }, pc: { pool: null, idx: null } };
  var _curSet = 'local';

  /* 归一：大写 + 去空格/下划线/横线 + 去掉数字段的前导零。
     必须与服务端 hub/search_engine.py 的 norm_code 完全一致 ——
     DMM 的 content_id 是 snos00540 这种 5 位补零形式，不去零会与 SNOS540 变成两条，
     分页的 total 就会虚高。两边同时改，由 test_search_parity.py 对账保证。 */
  function normCode(c) {
    var s = String(c == null ? '' : c).toUpperCase().replace(/[\s_\-]/g, '');
    /* FC2 裸号归一：3917388 和 FC2-3917388 是同一部片。
       库里现在统一存 FC2+数字 的键（原先两种写法各存一份，pool 里两张卡、
       磁力库 2.4 万条重复）。所以搜索框里输入的裸号必须先补前缀，
       否则明明库里有、搜出来却是空。9 位的 081326001 是素人编号，不算 FC2。 */
    if (/^\d{6,8}$/.test(s)) return 'FC2' + s;
    var m = s.match(/^(.*?[A-Z])(0*)(\d+)$/);
    return m ? m[1] + String(parseInt(m[3], 10)) : s;
  }

  /* 系列：优先用 site 字段；"其他"这类占位值退回番号字母前缀 */
  function seriesOf(code, site) {
    var s = String(site == null ? '' : site).trim();
    if (s && s !== '其他' && s.indexOf('素人') === -1) return s;
    var m = String(code || '').toUpperCase().match(/^([A-Z][A-Z0-9]{1,7})/);
    if (m && m[1] !== 'FC2') return m[1];
    if (/^FC2/i.test(String(code))) return 'FC2';
    return s || '其他';
  }

  function qualityOf(title) {
    var m = String(title || '').toUpperCase().match(QUALITY_RX);
    if (!m) return '';
    var q = m[1].toUpperCase();
    if (q === '8K' || q === '2160P' || q === '2160' || q === '4K') return '4K';
    if (q === 'SD') return 'SD';
    return 'HD';
  }

  /* 离线库一条紧凑数组 → 统一条目 */
  /* 演员别名：同一人的不同写法。
   *
   * 数据源（javdb / dmm）给的多半是日文写法，用户搜和看的往往是简中；不加这一步，
   * 筛选面板里会并排出现「三上悠亜(486)」和「三上悠亞(60)」两个同名的人，
   * 在详情页点演员名也只能看到其中一部分作品 —— 看着像数据丢了一半。
   *
   * 键是"遇到的各种写法"，值是"统一显示成哪个"。加新的一条就在这后面追加。
   * 实测 2026-12-14：4,089 个演员名里只有这一组是真别名，其余都干净。 */
  var ACTOR_ALIAS = {
    '三上悠亜': '三上悠亚',
    '三上悠亞': '三上悠亚'
  };

  /* 归一 + 去重：同一部片里若两种写法同时出现，合并后不能变成两个同名演员 */
  function normActors(list) {
    if (!(list instanceof Array)) return [];
    var out = [], seen = {};
    for (var i = 0; i < list.length; i++) {
      var a = String(list[i] == null ? '' : list[i]).trim();
      if (!a) continue;
      var v = ACTOR_ALIAS[a] || a;
      if (seen[v]) continue;
      seen[v] = 1;
      out.push(v);
    }
    return out;
  }

  /* 反查表：统一名 → 所有已知写法。
     有条目原本就记成「三上悠亚」，它的 actorsRaw 里没有日文写法；
     只靠 actorsRaw 的话，搜「三上悠亜」会少这一部分（实测 546 里少 39）。
     把已知写法全部塞进检索串，搜哪种写法结果都一样。 */
  var ALIAS_REV = (function () {
    var r = {};
    for (var k in ACTOR_ALIAS) {
      var v = ACTOR_ALIAS[k];
      if (!r[v]) r[v] = [];
      r[v].push(k);
    }
    return r;
  })();

  function fromPool(r) {
    var code = String(r[0] == null ? '' : r[0]);
    var title = String(r[1] == null ? '' : r[1]);
    var mask = (+r[7]) || 0;
    var acts = r[5];
    if (!(acts instanceof Array)) acts = [];
    return {
      code: code,
      title: title,
      cover: String(r[4] == null ? '' : r[4]),
      date: String(r[3] == null ? '' : r[3]),
      year: /^\d{4}/.test(String(r[3] == null ? '' : r[3])) ? String(r[3]).slice(0, 4) : '',
      views: (+r[2]) || 0,
      actors: normActors(acts),
      /* 原始写法留一份：归一成"三上悠亚"之后，搜"三上悠亜"还得能命中，
         所以 hayOf 把这一份也拼进检索串。 */
      actorsRaw: acts.filter(function (a) { return a && String(a).trim(); }),
      site: String(r[6] == null ? '' : r[6]),
      series: seriesOf(code, r[6]),
      quality: qualityOf(title),
      hot: !!(mask & BIT.hot),
      censored: !!(mask & BIT.censored),
      uncensored: !!(mask & BIT.uncensored),
      sub: !!(mask & BIT.sub),
      src: 'lib',
      dk: 'seen',                 /* 离线库来自 netflav 采集，date 是收录日 */
      _n: normCode(code),
      _hay: ''
    };
  }

  /* 电脑端 codes.json 一条对象 → 统一条目（字段名不同，尽量映射） */
  /* 日期语义：厂牌官网给的 date 是真发售日；netflav 给的是收录日（上架日）。
     两者被塞进同一个字段，所以必须把来源标出来，否则「按发售排序」名不副实。 */
  function dkOf(it) {
    var s = it.srcs instanceof Array ? it.srcs : [it.src];
    if (it.src === 'off' || s.indexOf('off') >= 0) return 'rel';
    return 'seen';
  }

  function fromJson(it) {
    var code = String(it.code || '');
    var title = String(it.title_zh || it.title || '');
    var g = it.genres || [];
    var mask = 0;
    if (it.hasMagnets) mask |= 0; /* 与分类位无关，不参与 */
    var actors = normActors(it.actors);
    return {
      code: code,
      title: title,
      cover: String(it.cover || it.preview || ''),
      date: String(it.date || '').slice(0, 10),
      year: /^\d{4}/.test(String(it.date || '')) ? String(it.date).slice(0, 4) : '',
      views: (+it.views) || 0,
      actors: actors,
      actorsRaw: it.actors instanceof Array ? it.actors.filter(Boolean) : [],
      site: String(it.site || ''),
      series: seriesOf(code, it.site),
      quality: qualityOf(title) || '',
      hot: it.src === 'hot',
      censored: it.src === 'cen',
      uncensored: it.src === 'unc',
      sub: it.src === 'chi',
      genres: g,
      src: 'json',
      dk: dkOf(it),
      hasMag: !!it.hasMagnets,     /* 接口自带的标记；脱机磁力库注入后以注入集为准 */
      _n: normCode(code),
      _hay: ''
    };
  }

  function hayOf(e) {
    if (e._hay) return e._hay;
    /* 番号同时放「带横杠」和「去横杠」两份：
       用户习惯打 ABF378，库里存 ABF-378，模糊搜时只留一份就永远搜不到。
       这是"同一个番号两种写法"最坑人的地方。 */
    var flat = String(e.code || '').replace(/[-\s_]/g, '');
    /* actorsRaw 是归一前的写法：「三上悠亜」被显示成「三上悠亚」之后，
       拿日文名去搜仍然要能搜到，所以两份都进检索串。 */
    var raw = (e.actorsRaw && e.actorsRaw.length) ? e.actorsRaw.join(' ') : '';
    /* 别名反查：统一显示「三上悠亚」，但用户可能拿「三上悠亜」来搜 */
    var alt = '';
    if (e.actors && e.actors.length) {
      var buf = [];
      for (var ai = 0; ai < e.actors.length; ai++) {
        var ex = ALIAS_REV[e.actors[ai]];
        if (ex) for (var aj = 0; aj < ex.length; aj++) buf.push(ex[aj]);
      }
      if (buf.length) alt = buf.join(' ');
    }
    var parts = [e.code, flat, e.title, e.site, e.series,
                 e.actors.join(' '), raw, alt, (e.genres || []).join(' ')];
    e._hay = parts.join(' ').toLowerCase().replace(/\s+/g, '');
    return e._hay;
  }

  /* 构建索引；pool 传离线库数组，json 传电脑端 items。
   * 按番号合并：同番号保留信息更全的一条（封面、演员、日期逐项补） */
  function build(pool, json) {
    var map = {}, order = [];
    function put(e) {
      var k = e._n;
      if (!k) return;
      var old = map[k];
      if (!old) { map[k] = e; order.push(k); return; }
      /* 合并：空字段用新值补，封面优先保留非空 */
      if (!old.cover && e.cover) old.cover = e.cover;
      if (!old.date && e.date) old.date = e.date;
      if (!old.site && e.site) old.site = e.site;
      if (!old.title && e.title) old.title = e.title;
      if ((!old.actors || !old.actors.length) && e.actors.length) old.actors = e.actors;
      old.views = Math.max(old.views || 0, e.views || 0);
      old.hot = old.hot || e.hot;
      old.censored = old.censored || e.censored;
      old.uncensored = old.uncensored || e.uncensored;
      old.sub = old.sub || e.sub;
      if (!old.quality && e.quality) old.quality = e.quality;
      if (!old.genres && e.genres) old.genres = e.genres;
      /* 谁有真发售日，就用谁的日期，并把类型升级成 rel */
      if (e.dk === 'rel' && old.dk !== 'rel') { old.dk = 'rel'; if (e.date) old.date = e.date; }
      old._hay = '';
    }
    (pool || []).forEach(function (r) { if (r && r.length) put(fromPool(r)); });
    (json || []).forEach(function (it) { if (it && it.code) put(fromJson(it)); });
    idx = order.map(function (k) { return map[k]; });
    builtFrom = idx.length;
    /* 记住这份索引属于当前数据集，供 useSet 来回切 */
    _sets[_curSet].idx = idx;
    _sets[_curSet].pool = pool || null;
    _fc.key = null; _fc.val = null;
    return idx;
  }

  /* 缓存电脑全量库（紧凑数组），但不立刻切过去 —— 拉完数据由用户点 Tab 决定何时用 */
  function setPool(name, pool) {
    var s = _sets[name];
    if (!s) return 0;
    s.pool = pool || [];
    s.idx = null;               // 失效，下次用到时重建
    return s.pool.length;
  }
  function getPool(name) {
    var s = _sets[name];
    return s && s.pool ? s.pool : null;
  }
  /* 切换当前数据集：有缓存索引直接换指针；只有 pool 就现建一次 */
  function useSet(name) {
    if (!_sets[name]) name = 'local';
    _curSet = name;
    var s = _sets[name];
    if (s.idx) { idx = s.idx; return idx; }
    if (s.pool) { idx = build(s.pool); return idx; }
    idx = null;
    return null;
  }
  function curSet() { return _curSet; }

  /* 兜底：没显式 build 过就自己去读内置库 / localStorage，免得使用者忘了调用 */
  function ensure() {
    if (idx) return idx;
    var db = null;
    try {
      var st = JSON.parse(localStorage.getItem('nf_offline_v1') || 'null');
      if (st && st.pool && st.pool.length) db = st;
    } catch (e) { }
    var bi = (typeof window !== 'undefined') ? window.__OFFLINE : null;
    if (!db && bi && bi.pool) db = bi;
    else if (db && bi && bi.pool && String(bi.at || '') > String(db.at || '')) db = bi;
    return build(db && db.pool ? db.pool : []);
  }

  function emptyState() {
    return {
      q: '', qMode: 'fuzzy',
      series: {}, actors: {}, tags: {}, genres: {}, quality: {},
      dateFrom: '', dateTo: '', years: {}, page: 1,
      favOnly: false, magOnly: false, covOnly: false, sort: 'date'
    };
  }

  function cnt(o) { var n = 0; for (var k in o) if (o[k]) n++; return n; }

  /* state 里激活了多少个条件（给按钮上的徽标用） */
  function activeCount(st) {
    if (!st) return 0;
    return (st.q ? 1 : 0) + cnt(st.series) + cnt(st.actors) + cnt(st.tags) +
           cnt(st.genres) + cnt(st.quality) + cnt(st.years) +
           ((st.dateFrom || st.dateTo) ? 1 : 0) + (st.favOnly ? 1 : 0) +
           (st.magOnly ? 1 : 0) + (st.covOnly ? 1 : 0) + (st.catLtx ? 1 : 0) +
           (st.noMag ? 1 : 0) + (st.hasEd ? 1 : 0);
  }

  /* 有磁力的番号集合，由上层（index.html 的 MAG 脱机磁力库）注入。
     不在这里直接读 Android 桥，保持 filter.js 纯计算、可单测。
     键统一走 normCode：脱机磁力库里是 ABF378，条目 _n 也是 ABF378。 */
  var _magSet = null, _magVer = '';
  function setMagSet(set, ver) {
    if (ver !== undefined && ver === _magVer && _magSet) return;
    _magSet = set || null;
    if (ver !== undefined) _magVer = ver;
    _fc.key = null; _fc.val = null;      // 集合变了，分面缓存作废
  }
  function hasMag(e) {
    if (!_magSet) return !!e.hasMag;     // 没注入时退回条目自带标记
    return !!_magSet[e._n];
  }

  /* ed2k 番号集合：有电驴链接的番号（迅雷 / 115 能接）。
     单拎一份是为了让排序认它 —— 「有货优先」的货不只是磁力，
     一部只有 ed2k 的片照样能下，不该沉到没资源那堆里去。 */
  /* 收录日期：番号 → 本机入库日（YYYY-MM-DD），由 offline.js 的 fresh 注入。
     发售日 date 是站点给的真发售日，详情页要照实显示；但「最近收录」问的是
     本机什么时候拿到这条磁力 —— 预售片发售日在半年后，按发售日排会永远沉底。 */
  var _fresh = null;
  function setFresh(m) { _fresh = m || null; }

  var _edSet = null;
  function setEdSet(s) {
    _edSet = s || null;
    _fc.key = null; _fc.val = null;
  }
  function hasEd(e) { return !!(_edSet && _edSet[e._n]); }
  /* 「能下」= 有磁力或有 ed2k。专门给排序和卡片标记用，不做筛选条件 ——
     筛选仍然只认「有磁力」，语义别混。 */
  function hasAny(e) { return hasMag(e) || hasEd(e); }

  /* LTX 专区集合：番号下有 ltx 来源资源（629 个）。由 index.html 从 ltx_set.js 注入。
     和磁力集合分开：一个管"有没有链"，一个管"这批资源是哪来的"。 */
  var _ltxSet = null;
  function setLtxSet(s) {
    _ltxSet = s || null;
    _fc.key = null; _fc.val = null;
  }
  function hasLtx(e) { return !!(_ltxSet && _ltxSet[e._n]); }

  /* 单条是否命中「除了 skipDim 以外」的所有条件。
   * 分面计数要用它：算"系列"的计数时不能把系列自己的条件算进去，
   * 否则选了 SSIS 之后其它系列全都变 0，用户就没法改选了。 */
  function pass(e, st, skipDim, favSet, skipMag) {
    if (!st) return true;

    if (st.q && skipDim !== 'q') {
      var q = String(st.q).trim();
      if (q) {
        if (st.qMode === 'exact') {
          /* 精确：番号归一后全等，或者一段逗号/空格分隔的多个番号里有它 */
          var want = q.split(/[\s,;、]+/).map(normCode).filter(Boolean);
          if (want.length && want.indexOf(e._n) === -1) return false;
          if (!want.length) return false;
        } else {
          var needle = q.toLowerCase().replace(/\s+/g, '');
          if (hayOf(e).indexOf(needle) === -1) return false;
        }
      }
    }
    if (skipDim !== 'series' && cnt(st.series)) {
      if (!st.series[e.series]) return false;
    }
    if (skipDim !== 'actors' && cnt(st.actors)) {
      var hitA = false;
      for (var i = 0; i < e.actors.length; i++) { if (st.actors[e.actors[i]]) { hitA = true; break; } }
      if (!hitA) return false;
    }
    if (skipDim !== 'quality' && cnt(st.quality)) {
      if (!st.quality[e.quality || '']) return false;
    }
    /* 年份：OR，任选其一 */
    if (skipDim !== 'years' && cnt(st.years)) {
      if (!st.years[yearOf(e)]) return false;
    }
    /* 题材：本机库没有这一列（e.genres 恒为空），所以选了题材就会 0 结果。
       这是事实，不是 bug —— 上层会提示「题材条件需要电脑库」。 */
    if (skipDim !== 'genres' && cnt(st.genres)) {
      var g = e.genres || [], hitG = false;
      for (var gi = 0; gi < g.length; gi++) { if (st.genres[g[gi]]) { hitG = true; break; } }
      if (!hitG) return false;
    }
    if (skipDim !== 'tags' && cnt(st.tags)) {
      /* tags 是 AND：每个勾选的属性都必须满足 */
      if (st.tags.hot && !e.hot) return false;
      if (st.tags.censored && !e.censored) return false;
      if (st.tags.uncensored && !e.uncensored) return false;
      if (st.tags.sub && !e.sub) return false;
    }
    if (skipDim !== 'date') {
      var d = e.date || '';
      if (st.dateFrom && (!d || d < st.dateFrom)) return false;
      if (st.dateTo && (!d || d > st.dateTo)) return false;
    }
    if (st.favOnly && skipDim !== 'fav') {
      if (favSet && !favSet[e._n]) return false;
    }
    /* 有磁力：手机脱机磁力库里有没有这个番号的链（离线也能点开）。
       注意这不是"有没有种子"——库里没有的番号可能是没爬到，也可能是没种。
       skipMag 专给"关掉有磁力之后的总数"用：算总数时这一条不能挡人。 */
    if (st.magOnly && skipDim !== 'mag' && !skipMag) {
      if (!hasMag(e)) return false;
    }
    /* 有 ed2k：番号下有电驴链接（迅雷 / 115 能接）。
       和 magOnly 并列，各管各的 —— 按磁力筛的时候要的就是 BT 种子，
       不该把只有 ed2k 的片混进来；反过来也一样。 */
    if (st.hasEd && skipDim !== 'ed') {
      if (!hasEd(e)) return false;
    }
    /* 有封面：条目自带封面地址（在线能加载出图），不要求已下载到手机 */
    if (st.covOnly && skipDim !== 'cov') {
      if (!e.cover) return false;
    }
    /* 分类页专用两个维度：LTX 专区 / 无链（预告片） */
    if (st.catLtx && skipDim !== 'ltx') {
      if (!hasLtx(e)) return false;
    }
    /* 无链：磁力和 ed2k 都没有，点开是真的空。
       以前只判 hasMag，ed2k 那批进来之后会把「迅雷能下」的片也算成无链 ——
       用户进这个分类是想看"什么都没有"的，不能混进能下的。 */
    if (st.noMag && skipDim !== 'nomag') {
      if (hasAny(e)) return false;
    }
    return true;
  }

  function favKeys() {
    /* 收藏集合交给上层注入，避免这里跟 store.js 耦合；没注入就当作没有 */
    return favKeys.set || null;
  }
  favKeys.set = null;
  function setFavSet(s) { favKeys.set = s || null; _fc.key = null; _fc.val = null; }

  function sortItems(arr, sort, allMag) {
    if (sort === 'fresh') {
      /* 按本机收录日倒序；没有收录日的（只有页面没磁力、或只有 ed2k）沉底，
         同日再按真发售日倒序。首页只收有链接的，这一层保证新抓的排最前。 */
      return arr.slice().sort(function (a, b) {
        var x = (_fresh && _fresh[a._n]) || '', y = (_fresh && _fresh[b._n]) || '';
        if (x !== y) return y.localeCompare(x);
        return String(b.date || '').localeCompare(String(a.date || ''));
      });
    }
    if (sort === 'views') {
      return arr.slice().sort(function (a, b) { return (b.views || 0) - (a.views || 0); });
    }
    if (sort === 'code') {
      return arr.slice().sort(function (a, b) { return String(a.code).localeCompare(String(b.code)); });
    }
    /* v2.9.3：默认严格按日期倒序。
       旧版先按「有没有链」分两组，再在各组里按日期倒序 —— 用户问「都是按时间
       倒序吧」时其实不是：一组老片会排在另一组新片前面。可用性交给「有磁力」
       这个显式筛选，不再偷偷混进排序里。同一天里真发售日优先，再按热度；
       没有日期的沉底。 */
    return arr.slice().sort(function (a, b) {
      var x = a.date || '', y = b.date || '';
      if (x !== y) return y.localeCompare(x);
      var ka = a.dk === 'rel' ? 1 : 0, kb = b.dk === 'rel' ? 1 : 0;
      if (ka !== kb) return kb - ka;
      return (b.views || 0) - (a.views || 0);
    });
  }

  function query(st) {
    ensure();
    var fs = favKeys();
    var out = [];
    for (var i = 0; i < idx.length; i++) {
      if (pass(idx[i], st, null, fs)) out.push(idx[i]);
    }
    return { items: sortItems(out, st && st.sort, !!(st && st.magOnly)), total: out.length };
  }

  /* 分面：每个维度的每个选项各有多少条（基于"排除该维度自身条件"之后的集合）
   * 结果缓存：面板一次改一个条件，会重复问同一个 state 的计数，白算 4 遍不值当 */
  var _fc = { key: null, val: null };
  function facets(st) {
    ensure();
    var ck = JSON.stringify(st || {});
    if (_fc.key === ck) return _fc.val;
    var fs = favKeys();
    var res = { series: {}, actors: {}, genres: {}, tags: {}, quality: {}, years: {}, dateMin: '', dateMax: '', total: idx.length };
    var lists = { series: {}, actors: {}, genres: {}, quality: {} };

    var pool = [];
    for (var i = 0; i < idx.length; i++) if (pass(idx[i], st, null, fs)) pool.push(idx[i]);

    /* 每个维度单独走一遍，统计时排除该维度自身的条件 */
    function tally(dim, keyOf) {
      var m = {};
      for (var k = 0; k < idx.length; k++) {
        var e = idx[k];
        if (!pass(e, st, dim, fs)) continue;
        var v = keyOf(e);
        if (v == null || v === '') continue;
        if (v instanceof Array) { for (var t = 0; t < v.length; t++) m[v[t]] = (m[v[t]] || 0) + 1; }
        else m[v] = (m[v] || 0) + 1;
      }
      return m;
    }

    res.series = tally('series', function (e) { return e.series; });
    res.actors = tally('actors', function (e) { return e.actors; });
    res.genres = tally('genres', function (e) { return e.genres; });
    res.quality = tally('quality', function (e) { return e.quality; });
    res.years = tally('years', function (e) { return yearOf(e); });

    /* 「不分有货」的总数：面板显示 12/340 里的 340。
     * tally() 里 mag 条件一直生效，所以打开「有磁力」时它算出来的是 12，
     * 用户看到「SSIS 12」但心里知道 SSIS 有三百多部，就认定面板在骗他。
     * 只有这遍跳过 mag 条件才拿得到真总数；不开「有磁力」时两者相等，直接省掉。 */
    if (st && st.magOnly) {
      var tallyTotal = function (dim, keyOf) {
        var m = {};
        for (var k2 = 0; k2 < idx.length; k2++) {
          var e2 = idx[k2];
          if (!pass(e2, st, dim, fs, true)) continue;
          var v2 = keyOf(e2);
          if (v2 == null || v2 === '') continue;
          if (v2 instanceof Array) { for (var t2 = 0; t2 < v2.length; t2++) m[v2[t2]] = (m[v2[t2]] || 0) + 1; }
          else m[v2] = (m[v2] || 0) + 1;
        }
        return m;
      };
      res.seriesAll = tallyTotal('series', function (e) { return e.series; });
      res.actorsAll = tallyTotal('actors', function (e) { return e.actors; });
    }

    /* tags 计数：四个属性各扫一遍太浪费，合成一趟双通道 ——
       tg 是"当前条件（含只看有磁力）下点它能出几条"，tgAll 是关掉有磁力后的总数。
       面板显示 557/561 就靠这两份，否则用户永远觉得数字对不上。 */
    var tg = {}, tgAll = {};
    TAG_ORDER.forEach(function (t) { tg[t] = 0; tgAll[t] = 0; });
    for (var k = 0; k < idx.length; k++) {
      var e = idx[k];
      var p1 = pass(e, st, 'tags', fs, false);
      var p2 = (st && st.magOnly) ? pass(e, st, 'tags', fs, true) : p1;
      if (!p1 && !p2) continue;
      for (var ti = 0; ti < TAG_ORDER.length; ti++) {
        var tt = TAG_ORDER[ti];
        if (!e[tt]) continue;
        if (p1) tg[tt]++;
        if (p2) tgAll[tt]++;
      }
    }
    res.tags = tg;
    res.tagsAll = (st && st.magOnly) ? tgAll : null;

    /* 「有货」分面：系列/演员各有多少条是"手里有磁力"的。
     *
     * 为什么要多算这一遍：系列几百个、演员几千位，原来按"作品总数"排序，
     * 前 18 位永远是几个最高产的 —— 你想找的那个演员几乎必然不在首屏，
     * 必须打字搜。而用户真正关心的不是"他有多少部片"，是"他有几部我能下的"。
     * 改成按有货数排之后，首屏就是"手里真有资源的那批人"。
     * 成本是又多扫一遍 3 万条（hasMag 是对象查表，整轮 20–40ms），且有 facets 缓存兜底。 */
    var mSer = {}, mAct = {};
    for (var q = 0; q < idx.length; q++) {
      var eq = idx[q];
      if (!hasMag(eq)) continue;
      if (eq.series && pass(eq, st, 'series', fs)) mSer[eq.series] = (mSer[eq.series] || 0) + 1;
      if (eq.actors && eq.actors.length && pass(eq, st, 'actors', fs)) {
        for (var ai = 0; ai < eq.actors.length; ai++) {
          var an = eq.actors[ai];
          if (an) mAct[an] = (mAct[an] || 0) + 1;
        }
      }
    }
    res.magSeries = mSer; res.magActors = mAct;

    /* 「有磁力」「有封面」的计数：各自排除自身条件来算，
       否则打开开关之后数字会变成"当前已筛出多少"，看不出放宽能多多少 */
    var nMag = 0, nCov = 0;
    for (var mi = 0; mi < idx.length; mi++) {
      var em = idx[mi];
      if (pass(em, st, 'mag', fs) && hasMag(em)) nMag++;
      if (em.cover && pass(em, st, 'cov', fs)) nCov++;
    }
    res.mag = nMag; res.cov = nCov;

    /* 日期范围（只在当前其它条件下取，用于给日期控件加提示） */
    var lo = '', hi = '';
    for (var x = 0; x < pool.length; x++) {
      var d = pool[x].date;
      if (!d) continue;
      if (!lo || d < lo) lo = d;
      if (!hi || d > hi) hi = d;
    }
    res.dateMin = lo; res.dateMax = hi;
    res.narrowed = pool.length;
    _fc.key = ck; _fc.val = res;
    return res;
  }

  /* 系列/演员候选：按「有货数」优先排，其次按总作品数。
   * m 是"这个系列/演员名下有几条手里有磁力"，会一起返回给面板显示。
   * 排序键用 (m>0, m, n)：有货的全排前面，没货的沉到后面但仍可搜到。 */
  function seriesList(st) {
    var f = facets(st), arr = [], ms = f.magSeries || {}, ta = f.seriesAll;
    for (var k in f.series) {
      arr.push({ v: k, n: f.series[k], m: ms[k] || 0,
                 t: ta ? (ta[k] || 0) : f.series[k] });
    }
    arr.sort(function (a, b) {
      return (b.m > 0 ? 1 : 0) - (a.m > 0 ? 1 : 0) || b.m - a.m || b.n - a.n || a.v.localeCompare(b.v);
    });
    return arr;
  }

  function actorList(st, limit) {
    var f = facets(st), arr = [], ma = f.magActors || {}, ta = f.actorsAll;
    for (var k in f.actors) {
      arr.push({ v: k, n: f.actors[k], m: ma[k] || 0,
                 t: ta ? (ta[k] || 0) : f.actors[k] });
    }
    arr.sort(function (a, b) {
      return (b.m > 0 ? 1 : 0) - (a.m > 0 ? 1 : 0) || b.m - a.m || b.n - a.n || a.v.localeCompare(b.v);
    });
    return limit ? arr.slice(0, limit) : arr;
  }

  /* 常用条件的存取（命名保存），只存筛选条件本身，不存数据 */
  var SAVE_KEY = 'nf_saved_filters_v1';
  function savedFilters() {
    try { return JSON.parse(localStorage.getItem(SAVE_KEY) || '[]'); } catch (e) { return []; }
  }
  function saveFilter(name, st) {
    var arr = savedFilters();
    var slim = {
      q: st.q || '', qMode: st.qMode || 'fuzzy',
      series: st.series || {}, actors: st.actors || {}, tags: st.tags || {},
      genres: st.genres || {}, quality: st.quality || {}, years: st.years || {},
      dateFrom: st.dateFrom || '', dateTo: st.dateTo || '',
      favOnly: !!st.favOnly, sort: st.sort || 'date'
    };
    var rec = { id: 'f' + Date.now().toString(36), name: String(name || '').slice(0, 30), at: Date.now(), st: slim };
    var i = -1;
    for (var k = 0; k < arr.length; k++) if (arr[k].name === rec.name) { i = k; break; }
    if (i >= 0) { rec.id = arr[i].id; arr[i] = rec; } else arr.unshift(rec);
    try { localStorage.setItem(SAVE_KEY, JSON.stringify(arr.slice(0, 50))); } catch (e) { }
    return rec;
  }
  function dropFilter(id) {
    var arr = savedFilters().filter(function (x) { return x.id !== id; });
    try { localStorage.setItem(SAVE_KEY, JSON.stringify(arr)); } catch (e) { }
  }

  return {
    build: build, ensure: ensure,
    setPool: setPool, getPool: getPool, useSet: useSet, curSet: curSet,
    query: query, facets: facets,
    seriesList: seriesList, actorList: actorList,
    emptyState: emptyState, activeCount: activeCount,
    setFavSet: setFavSet, setMagSet: setMagSet, setLtxSet: setLtxSet,
    setFresh: setFresh,
    setEdSet: setEdSet, hasEd: hasEd, hasAny: hasAny,
    savedFilters: savedFilters, saveFilter: saveFilter, dropFilter: dropFilter,
    normCode: normCode, normActors: normActors, seriesOf: seriesOf, qualityOf: qualityOf,
    TAG_LABEL: TAG_LABEL, TAG_ORDER: TAG_ORDER, DIMS: DIMS, BIT: BIT,
    count: function () { return (idx || []).length; }
  };
});
