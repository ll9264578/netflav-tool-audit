/* 个人资料库 —— 收藏 / 我的磁力 / 备注 / 跨端合并
 *
 * 三条设计原则：
 * 1) 只存"覆盖层"：用户自己产生的东西（收藏、磁力、备注、自定义标签）为主，
 *    外加一份精简的元数据快照，仅在断网或外部取不到时兜底。
 *    外部数据更新永远不会覆盖用户手写的内容。
 * 2) 跨端合并用 per-record LWW（最后写入胜出）+ 墓碑表。
 *    没有墓碑的话，A 端删掉的东西会被 B 端的旧数据"复活"。
 * 3) 磁力按 urn:btih 规范化后去重，同一条信息换个追踪参数不算新的。
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.STORE = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  var KEY = 'nf_store_v1';
  var db = null;

  function normCode(c) {
    return String(c == null ? '' : c).toUpperCase().replace(/[\s_\-]/g, '');
  }
  function normMag(u) {
    var s = String(u == null ? '' : u).trim();
    var m = s.match(/urn:btih:([a-z0-9]+)/i);
    if (m) return 'bt:' + m[1].toLowerCase();
    return s.toLowerCase();
  }
  function clone(o) { return JSON.parse(JSON.stringify(o)); }
  function uniq(a) {
    var seen = {}, out = [];
    a.forEach(function (x) { if (x && !seen[x]) { seen[x] = 1; out.push(x); } });
    return out;
  }
  function rd(k, dflt) {
    try { var v = localStorage.getItem(k); return v ? JSON.parse(v) : dflt; }
    catch (e) { return dflt; }
  }
  function wr(k, v) {
    try { localStorage.setItem(k, JSON.stringify(v)); return true; }
    catch (e) { return false; }
  }

  /* Java 侧落盘备份：file:// 源下的 localStorage 在部分厂商 WebView 上会被清，
     只靠它存收藏等于把数据放在沙子上。每次落库顺手写一份文件，几十 KB 而已。 */
  function fromBackup() {
    try {
      if (typeof Android === 'undefined' || !Android.loadStore) return null;
      var s = Android.loadStore();
      if (!s) return null;
      var o = JSON.parse(s);
      return (o && typeof o === 'object') ? o : null;
    } catch (e) { return null; }
  }
  function doBackup() {
    try {
      if (typeof Android === 'undefined' || !Android.saveStore) return;
      var s = JSON.stringify(load());
      if (s.length > 10) Android.saveStore(s);
    } catch (e) { }
  }
  /* 批量收藏时一秒钟能写几十次，节流 300ms，但尾随那一次必须补上，
     否则最后一次改动只留在内存里、没落盘 */
  var _bt = 0, _bp = null;
  function backup() {
    var now = Date.now();
    if (now - _bt > 300) { _bt = now; doBackup(); return; }
    if (_bp) return;
    _bp = setTimeout(function () { _bp = null; _bt = Date.now(); doBackup(); }, 320);
  }

  function load() {
    if (db) return db;
    var raw = rd(KEY, null);
    /* 区分"读不到"和"内容为空"：用户删光收藏时本地写的是 {m:{}}，
       只有彻底读不到（localStorage 被清）才允许从备份回灌，
       否则备份会把用户手动删掉的记录又救回来 */
    if (raw && typeof raw === 'object') db = raw;
    else {
      var bk = fromBackup();
      db = (bk && bk.m) ? bk : {};
    }
    if (!db.m) db.m = {};
    if (!db.tomb) db.tomb = {};
    if (!db.seq) db.seq = 0;
    return db;
  }
  function flush() { var ok = wr(KEY, load()); backup(); return ok; }

  /* 设备标识：两端在同一毫秒写入时时间戳会撞，需要一个确定性的裁决顺序，
     否则两边各自算出的"赢家"不同，同步后仍然不一致 */
  var DEV = null;
  function devId() {
    if (DEV) return DEV;
    try { DEV = localStorage.getItem('nf_dev_id'); } catch (e) {}
    if (!DEV) {
      DEV = 'd' + Math.random().toString(36).slice(2, 8) + Date.now().toString(36).slice(-4);
      try { localStorage.setItem('nf_dev_id', DEV); } catch (e) {}
    }
    return DEV;
  }

  /* 单调递增的写入序号：即使两端时钟有偏差，也不会出现"新改动序号反而更小" */
  function tick() {
    var d = load();
    d.seq = Math.max(d.seq + 1, Date.now());
    return d.seq;
  }

  /* 元数据只留渲染需要的，防止 actors 把存储撑爆 */
  function slimMeta(m) {
    m = m || {};
    var out = {};
    if (m.title) out.title = String(m.title).slice(0, 220);
    if (m.cover) out.cover = String(m.cover);
    if (m.date) out.date = String(m.date).slice(0, 10);
    if (m.producer) out.producer = String(m.producer).slice(0, 60);
    if (m.duration) out.duration = String(m.duration).slice(0, 20);
    if (m.cat) out.cat = String(m.cat).slice(0, 20);
    if (m.actors && m.actors.length) out.actors = m.actors.slice(0, 6);
    if (m.videoId) out.videoId = String(m.videoId);
    return out;
  }

  function mergeMags(oldList, newList) {
    var out = [], seen = {};
    (oldList || []).concat(newList || []).forEach(function (x) {
      if (!x) return;
      /* 注意：不能写 x.at —— 字符串的 .at 是 String.prototype.at 方法，
         会被当成时间戳存进去，JSON 序列化时又静默丢掉，导致两端记录对不齐。
         磁力条目不需要时间戳，只留链接和备注。 */
      var u = typeof x === 'string' ? x : x.u;
      var n = typeof x === 'string' ? '' : (x.n || '');
      var key = normMag(u);
      if (!key) return;
      if (seen[key]) { if (n && !seen[key].n) seen[key].n = String(n); return; }
      var rec = { u: String(u), n: String(n) };
      seen[key] = rec;
      out.push(rec);
    });
    return out;
  }

  function get(code) {
    var k = normCode(code), d = load();
    return d.m[k] ? clone(d.m[k]) : null;
  }
  function has(code) { return !!load().m[normCode(code)]; }
  function isFav(code) {
    var r = load().m[normCode(code)];
    return !!(r && r.fav);
  }

  function upsert(code, patch) {
    var k = normCode(code);
    if (!k) return null;
    var d = load();
    var rec = d.m[k] || {
      k: k, code: code, fav: 0, at: 0, upd: 0, mags: [], note: '', tags: [], meta: {}
    };
    var fresh = !d.m[k];
    if (fresh) rec.at = Date.now();
    if (!rec.mags) rec.mags = [];
    if (!rec.tags) rec.tags = [];

    Object.keys(patch || {}).forEach(function (p) {
      if (p === 'mags') rec.mags = mergeMags(rec.mags, patch.mags);
      else if (p === 'meta') rec.meta = Object.assign({}, rec.meta || {}, slimMeta(patch.meta));
      else if (p === 'tags') rec.tags = uniq(rec.tags.concat(patch.tags || []));
      else if (p === 'code') { if (patch.code) rec.code = patch.code; }
      else rec[p] = patch[p];
    });

    rec.upd = tick();
    rec.dev = devId();
    delete d.tomb[k];
    d.m[k] = rec;
    flush();
    return clone(rec);
  }

  /* 整组替换磁力：用户在编辑框里删掉的行必须真的消失。
     upsert 是"只增不减"的合并语义，这里单独给一个替换入口 */
  function replaceMags(code, list) {
    var k = normCode(code), d = load();
    if (!d.m[k]) return null;
    d.m[k].mags = mergeMags(list || [], []);
    d.m[k].upd = tick();
    d.m[k].dev = devId();
    flush();
    return clone(d.m[k]);
  }

  function remove(code) {
    var k = normCode(code), d = load();
    var t = tick();
    delete d.m[k];
    d.tomb[k] = t;
    flush();
    return true;
  }
  function unfav(code) {
    var r = get(code);
    if (!r) return null;
    if ((r.mags || []).length || r.note) return upsert(code, { fav: 0 });
    return remove(code);
  }

  /* 列表：order = 'fav'(收藏时间倒序) | 'seen'(最近浏览) | 'upd' */
  function list(opts) {
    opts = opts || {};
    var d = load(), arr = [];
    Object.keys(d.m).forEach(function (k) { arr.push(d.m[k]); });
    if (opts.fav) arr = arr.filter(function (r) { return r.fav; });
    if (opts.hasMag) arr = arr.filter(function (r) { return (r.mags || []).length > 0; });
    if (opts.q) {
      var q = String(opts.q).toUpperCase();
      arr = arr.filter(function (r) {
        if (String(r.code).toUpperCase().indexOf(q) > -1) return true;
        var m = r.meta || {};
        if (String(m.title || '').toUpperCase().indexOf(q) > -1) return true;
        if ((m.actors || []).some(function (a) { return String(a).toUpperCase().indexOf(q) > -1; })) return true;
        if ((r.tags || []).some(function (t) { return String(t).toUpperCase().indexOf(q) > -1; })) return true;
        return false;
      });
    }
    var order = opts.order || 'fav';
    arr.sort(function (a, b) {
      if (order === 'seen') return (b.seen || 0) - (a.seen || 0);
      if (order === 'upd') return (b.upd || 0) - (a.upd || 0);
      return (b.at || 0) - (a.at || 0);
    });
    return arr.map(clone);
  }

  /* 同一条记录两端的字段级合并
   * —— 整条 LWW 会丢数据：手机加了磁力、电脑写了备注，谁的时间戳大另一边就没了。
   * 所以磁力/标签取并集（只增不减），备注/收藏这类单值字段才按时间戳定胜负，
   * 元数据两边都有值时按时间戳那侧为准，缺的字段用另一侧补。 */
  function mergeRecord(l, r) {
    var rWin = (r.upd || 0) > (l.upd || 0) ||
               ((r.upd || 0) === (l.upd || 0) && String(r.dev || '') > String(l.dev || ''));
    var base = clone(rWin ? r : l);
    var other = rWin ? l : r;
    if (!base.mags) base.mags = [];
    if (!base.tags) base.tags = [];
    base.mags = mergeMags(l.mags || [], r.mags || []);
    base.tags = uniq((l.tags || []).concat(r.tags || []));
    base.meta = Object.assign({}, slimMeta(other.meta || {}), slimMeta(base.meta || {}));
    base.at = (l.at && r.at) ? Math.min(l.at, r.at) : (l.at || r.at || 0);
    base.seen = Math.max(l.seen || 0, r.seen || 0);
    base.upd = Math.max(l.upd || 0, r.upd || 0);
    /* 并集要按固定顺序落库：两端合并方向相反，不排序就会出现内容相同、顺序不同的两份，
       下次同步会一直判定为"有变化"，来回重传 */
    base.mags.sort(function (x, y) { return String(x.u || '').localeCompare(String(y.u || '')); });
    base.tags.sort();
    if (base.meta && base.meta.actors) base.meta.actors = base.meta.actors.slice(0, 6);
    return base;
  }

  /* 跨端合并：远端数据整包并入本地
   * 返回合并统计，同时把结果留在本地（下次上传就是并集） */
  function merge(remote) {
    var d = load();
    var rm = (remote && remote.m) || {};
    var rt = (remote && remote.tomb) || {};
    var added = 0, changed = 0, removed = 0;

    Object.keys(rt).forEach(function (k) {
      var t = +rt[k] || 0;
      if (d.m[k] && (d.m[k].upd || 0) <= t) { delete d.m[k]; removed++; }
      if (t > (d.tomb[k] || 0)) d.tomb[k] = t;
    });

    Object.keys(rm).forEach(function (k) {
      var r = rm[k];
      if (!r || !r.k) return;
      if (d.tomb[k] && d.tomb[k] >= (r.upd || 0)) return;
      var l = d.m[k];
      if (!l) { d.m[k] = r; added++; return; }
      var before = JSON.stringify([l.mags, l.tags, l.note, l.fav, l.meta]);
      var out = mergeRecord(l, r);
      if (JSON.stringify([out.mags, out.tags, out.note, out.fav, out.meta]) !== before) changed++;
      d.m[k] = out;
    });

    d.seq = Math.max(d.seq, +(remote && remote.seq) || 0, Date.now());
    flush();
    return {
      added: added, changed: changed, removed: removed,
      total: Object.keys(d.m).length
    };
  }

  function stats() {
    var d = load(), all = list({}), fav = 0, mag = 0;
    all.forEach(function (r) {
      if (r.fav) fav++;
      if ((r.mags || []).length) mag++;
    });
    return { total: all.length, fav: fav, withMag: mag };
  }

  function exportJSON() {
    var d = load();
    return JSON.stringify({ v: 1, at: Date.now(), seq: d.seq, m: d.m, tomb: d.tomb });
  }
  function importJSON(text) {
    var obj = typeof text === 'string' ? JSON.parse(text) : text;
    if (!obj || !obj.m) throw new Error('不是有效的备份文件');
    return merge(obj);
  }
  function clearAll() {
    db = { v: 1, m: {}, tomb: {}, seq: 0 };
    flush();
  }

  return {
    normCode: normCode, normMag: normMag,
    get: get, has: has, isFav: isFav,
    upsert: upsert, remove: remove, unfav: unfav,
    replaceMags: replaceMags,
    list: list, merge: merge, stats: stats,
    exportJSON: exportJSON, importJSON: importJSON,
    clearAll: clearAll,
    _raw: function () { return clone(load()); }
  };
});
