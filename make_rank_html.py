#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把 rank_data.json 渲染成一份可离线打开的榜单页（手机/电脑通用）
用法：python make_rank_html.py [rank_data.json] [输出目录]
"""

import csv
import json
import os
import sys

SRC = sys.argv[1] if len(sys.argv) > 1 else "out_rank/rank_data.json"
OUTDIR = sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(SRC) or "."
data = json.load(open(SRC, encoding="utf-8"))

st = data["stats"]
site = data["site"]


def esc(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# ---------- CSV ----------
def write_csv(path):
    seen = set()
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["番号", "标题", "分类", "题材", "女优", "厂牌", "人气", "更新日期", "有磁力", "封面"])
        for it in data["items"]:
            if it["code"] in seen:
                continue
            seen.add(it["code"])
            w.writerow([it["code"], it["short"] or it["title"], "/".join(it["cats"]),
                        "/".join(it["genres"]), "/".join(it["actors"]), it["brand"],
                        it["views"], it["date"], "是" if it["hasMagnets"] else "否", it["cover"]])


write_csv(os.path.join(OUTDIR, "rank.csv"))

# ---------- 精简数据：只留渲染需要的字段 ----------
def pack(it):
    return {
        "c": it["code"], "t": it["short"] or it["title"], "v": it["views"],
        "d": it["date"], "a": it.get("actors") or [], "m": 1 if it["hasMagnets"] else 0,
        "p": it["cover"], "g": it.get("genres") or [], "b": it.get("brand") or "",
        "s": it.get("cats") or [],
    }


payload = {
    "site": site,
    "at": data["generatedAt"],
    "stats": st,
    "overall": [pack(i) for i in data.get("overall", [])],
    "cats": [{"name": c["name"], "items": [pack(i) for i in c["items"]]}
             for c in data["categories"]],
    "genres": [{"group": g["group"], "name": g["name"],
                "items": [pack(i) for i in g["items"]]} for g in data["genres"]],
    "actorRank": data.get("actorRank", [])[:150],
    "brands": [{"name": b["name"], "count": b["count"], "views": b["views"]}
               for b in data["brands"][:40]],
}

blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>番号榜单</title>
<style>
:root{
  --bg:#0f1216; --bg2:#161b22; --line:#232a33; --fg:#e6edf3; --dim:#8b949e;
  --accent:#e5484d; --ok:#3fb950; --chip:#1f2731;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:var(--bg);color:var(--fg);
  font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
header{position:sticky;top:0;z-index:20;background:rgba(15,18,22,.92);
  backdrop-filter:blur(10px);border-bottom:1px solid var(--line);padding:10px 12px 0}
h1{margin:0 0 2px;font-size:16px;font-weight:600}
.sub{color:var(--dim);font-size:11px;margin-bottom:8px}
nav{display:flex;gap:6px;overflow-x:auto;padding-bottom:8px;scrollbar-width:none}
nav::-webkit-scrollbar{display:none}
nav button{flex:0 0 auto;border:1px solid var(--line);background:var(--bg2);color:var(--dim);
  padding:6px 12px;border-radius:999px;font-size:12.5px;cursor:pointer;white-space:nowrap}
nav button.on{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
main{padding:10px 12px 90px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}
@media(max-width:520px){.grid{grid-template-columns:repeat(2,1fr);gap:8px}}
.card{background:var(--bg2);border:1px solid var(--line);border-radius:10px;overflow:hidden;
  display:flex;flex-direction:column;position:relative}
.card .ph{position:relative;aspect-ratio:16/10;background:#0a0d11;overflow:hidden}
.card img{width:100%;height:100%;object-fit:cover;display:block;opacity:0;transition:.25s}
.card img.ok{opacity:1}
.rank{position:absolute;left:6px;top:6px;background:rgba(0,0,0,.72);color:#fff;
  font-size:11px;padding:1px 6px;border-radius:6px;font-variant-numeric:tabular-nums}
.hm{position:absolute;right:6px;top:6px;font-size:10px;padding:1px 5px;border-radius:5px;
  background:rgba(63,185,80,.9);color:#04170a;font-weight:600}
.body{padding:7px 8px 9px;display:flex;flex-direction:column;gap:4px;flex:1}
.code{font-weight:700;font-size:13px;letter-spacing:.3px;color:#fff;word-break:break-all}
.tt{color:var(--dim);font-size:11.5px;line-height:1.35;display:-webkit-box;
  -webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.meta{display:flex;justify-content:space-between;color:#6e7681;font-size:10.5px;margin-top:auto}
.acts{display:flex;gap:4px;flex-wrap:wrap;margin-top:2px}
.chip{background:var(--chip);color:#9aa4b2;border-radius:4px;font-size:10px;padding:1px 5px}
.bar{position:fixed;left:0;right:0;bottom:0;padding:10px 12px calc(10px + env(safe-area-inset-bottom));
  background:linear-gradient(180deg,transparent,rgba(15,18,22,.96) 40%);display:flex;gap:8px;z-index:30}
.bar button{flex:1;border:1px solid var(--line);background:var(--bg2);color:var(--fg);
  padding:10px;border-radius:9px;font-size:13px;font-weight:600}
.bar button.p{background:var(--accent);border-color:var(--accent);color:#fff}
.stat{display:grid;grid-template-columns:repeat(2,1fr);gap:8px;margin-bottom:12px}
.stat div{background:var(--bg2);border:1px solid var(--line);border-radius:10px;padding:10px}
.stat b{display:block;font-size:19px}
.stat span{color:var(--dim);font-size:11px}
.act{display:flex;align-items:center;gap:10px;padding:7px 0;border-bottom:1px solid var(--line)}
.act img{width:38px;height:38px;border-radius:50%;object-fit:cover;background:#222}
.act .n{flex:1;font-size:13px}
.act .c{color:var(--dim);font-size:11.5px}
.brand{display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--line);font-size:13px}
.brand b{color:#fff}
.sect{color:var(--dim);font-size:11.5px;margin:14px 0 8px;letter-spacing:.5px}
.toast{position:fixed;left:50%;bottom:96px;transform:translateX(-50%);background:#238636;
  color:#fff;padding:9px 16px;border-radius:9px;font-size:13px;opacity:0;transition:.2s;z-index:40}
.toast.on{opacity:1}
</style></head><body>
<header>
  <h1>番号榜单 · 分类版</h1>
  <div class="sub" id="sub"></div>
  <nav id="nav"></nav>
</header>
<main id="main"></main>
<div class="bar" id="bar" style="display:none">
  <button id="btnCopy">复制本榜番号</button>
  <button class="p" id="btnOpen">在站内查磁力</button>
</div>
<div class="toast" id="toast"></div>
<script>
var D = __DATA__;
var cur = {type:'overview', items:[]};

function el(h){var d=document.createElement('div');d.innerHTML=h;return d.firstElementChild}
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}

function toast(t){var x=document.getElementById('toast');x.textContent=t;x.className='toast on';
  clearTimeout(toast._t);toast._t=setTimeout(function(){x.className='toast'},1400)}

function copy(t){
  if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(t).then(function(){toast('已复制 '+t.split('\\n').length+' 条')},fb)}
  else fb();
  function fb(){var a=document.createElement('textarea');a.value=t;a.style.position='fixed';a.style.opacity=0;
    document.body.appendChild(a);a.select();try{document.execCommand('copy');toast('已复制 '+t.split('\\n').length+' 条')}
    catch(e){toast('复制失败，长按选择')}document.body.removeChild(a)}
}

function card(it,i){
  var d=el('<div class="card">'
    +'<div class="ph"><img loading="lazy" src="'+esc(it.p)+'" alt="" onload="this.className=\\'ok\\'" onerror="this.style.display=\\'none\\'">'
    +'<span class="rank">'+(i+1)+'</span>'+(it.m?'<span class="hm">磁力</span>':'')+'</div>'
    +'<div class="body"><div class="code">'+esc(it.c)+'</div>'
    +'<div class="tt">'+esc(it.t)+'</div>'
    +'<div class="acts">'+(it.a||[]).slice(0,2).map(function(a){return '<span class="chip">'+esc(a)+'</span>'}).join('')+'</div>'
    +'<div class="meta"><span>'+esc(it.d)+'</span><span>'+it.v+' 次</span></div>'
    +'</div></div>');
  d.querySelector('.ph').addEventListener('click',function(){copy(it.c)});
  d.querySelector('.code').addEventListener('click',function(){copy(it.c)});
  return d;
}

function renderGrid(items){
  var m=document.getElementById('main');m.innerHTML='';
  var g=el('<div class="grid"></div>');
  items.forEach(function(it,i){g.appendChild(card(it,i))});
  m.appendChild(g);
  cur.items=items;
  document.getElementById('bar').style.display=items.length?'flex':'none';
}

function renderOverview(){
  document.getElementById('bar').style.display='none';
  var s=D.stats,m=document.getElementById('main');
  var h='<div class="stat">'
    +'<div><b>'+s.unique+'</b><span>去重后番号</span></div>'
    +'<div><b>'+s.hasMagnet+'</b><span>带磁力的条目</span></div>'
    +'<div><b>'+s.genres+'</b><span>题材榜</span></div>'
    +'<div><b>'+s.actresses+'</b><span>女优收录</span></div>'
    +'</div>';
  h+='<div class="sect">各分类条数</div>';
  D.cats.forEach(function(c){
    h+='<div class="brand"><span>'+esc(c.name)+'</span><b>'+c.items.length+' 条</b></div>';
  });
  h+='<div class="sect">题材覆盖（前 12）</div>';
  D.genres.slice(0,12).forEach(function(g){
    h+='<div class="brand"><span>'+esc(g.name)+'</span><b>'+g.items.length+' 条</b></div>';
  });
  h+='<div class="sect">说明</div><div class="tt" style="font-size:12px;color:#8b949e">'
    +'数据抓取于 '+esc(D.at)+'，来源 '+esc(D.site)+'。点番号或封面可复制；「在站内查磁力」会用当前榜单前 3 个番号打开站内搜索。</div>';
  m.innerHTML=h;
  cur.items=[];
}

function renderActress(){
  document.getElementById('bar').style.display='none';
  document.getElementById('sub').textContent='按这批榜单里出现的次数排序 · 共 '+(D.actorRank||[]).length+' 位';
  var m=document.getElementById('main');m.innerHTML='';
  (D.actorRank||[]).forEach(function(a,i){
    var d=el('<div class="act"><span class="rank" style="position:static;background:none;color:#6e7681;padding:0;width:22px">'+(i+1)+'</span>'
      +'<img loading="lazy" src="'+esc(a.cover)+'" onerror="this.style.visibility=\\'hidden\\'">'
      +'<div class="n">'+esc(a.name)+'<div class="c">'+(a.known?('站内共 '+a.known+' 部 · '):'')+esc((a.samples||[]).join(' / '))+'</div></div>'
      +'<div class="c" style="text-align:right">'+a.count+' 次<br><span style="font-size:10px">'+a.views+' 热度</span></div></div>');
    m.appendChild(d);
  });
}

function renderBrands(){
  document.getElementById('bar').style.display='none';
  var m=document.getElementById('main');m.innerHTML='<div class="sect">按抓到的条数排序（反映这批数据的片商构成，不是销量）</div>';
  D.brands.forEach(function(b){
    m.appendChild(el('<div class="brand"><span>'+esc(b.name)+'</span><b>'+b.count+' 条 · '+b.views+' 热度</b></div>'));
  });
}

var tabs=[{k:'overview',n:'概览'},{k:'overall',n:'总榜'},{k:'trending',n:'热门'},{k:'censored',n:'有码'},
  {k:'uncensored',n:'无码'},{k:'chinese',n:'中文字幕'},{k:'genre',n:'题材'},
  {k:'actress',n:'女优榜'},{k:'brand',n:'厂牌'}];

var catIndex={};D.cats.forEach(function(c){catIndex[c.name]=c});

function pick(k){
  Array.prototype.forEach.call(document.querySelectorAll('#nav button'),function(b){
    b.className=b.dataset.k===k?'on':''});
  if(k==='overview')return renderOverview();
  if(k==='actress')return renderActress();
  if(k==='brand')return renderBrands();
  if(k==='genre'){return genreMenu()}
  if(k==='overall'){
    document.getElementById('sub').textContent='全站合并去重后按人气排 · 前 '+D.overall.length+' 条';
    return renderGrid(D.overall);
  }
  if(k.indexOf('cat:')===0){
    var c=catIndex[k.slice(4)];
    document.getElementById('sub').textContent=c.name+' · 按站内人气排序 · '+c.items.length+' 条';
    return renderGrid(c.items);
  }
  if(k.indexOf('g:')===0){
    var g=D.genres[+k.slice(2)];
    document.getElementById('sub').textContent=g.group+' / '+g.name+' · '+g.items.length+' 条';
    return renderGrid(g.items);
  }
}

function genreMenu(){
  document.getElementById('bar').style.display='none';
  var m=document.getElementById('main');m.innerHTML='';
  var groups={};D.genres.forEach(function(g){(groups[g.group]=groups[g.group]||[]).push(g)});
  Object.keys(groups).forEach(function(k){
    m.appendChild(el('<div class="sect">'+esc(k)+'</div>'));
    var row=el('<div style="display:flex;flex-wrap:wrap;gap:6px"></div>');
    groups[k].forEach(function(g){
      var b=el('<button style="background:var(--bg2);border:1px solid var(--line);color:var(--fg);padding:7px 11px;border-radius:8px;font-size:12.5px">'
        +esc(g.name)+'<span style="color:#6e7681"> '+g.items.length+'</span></button>');
      b.onclick=function(){pick('g:'+D.genres.indexOf(g))};
      row.appendChild(b);
    });
    m.appendChild(row);
  });
}

document.getElementById('nav').innerHTML=tabs.map(function(t){
  return '<button data-k="'+t.k+'">'+t.n+'</button>'}).join('');
document.getElementById('nav').addEventListener('click',function(e){
  var b=e.target.closest('button');if(b)pick(b.dataset.k)});

document.getElementById('btnCopy').onclick=function(){
  if(!cur.items.length)return;
  copy(cur.items.map(function(i){return i.c}).join('\\n'));
};
document.getElementById('btnOpen').onclick=function(){
  if(!cur.items.length)return;
  var codes=cur.items.slice(0,3).map(function(i){return i.c});
  codes.forEach(function(c){
    window.open(D.site+'/search?keyword='+encodeURIComponent(c),'_blank');
  });
};

document.getElementById('sub').textContent='生成 '+D.at+' · 共 '+D.stats.unique+' 个番号';
pick('overview');
</script></body></html>"""

html = HTML.replace("__DATA__", blob)
path = os.path.join(OUTDIR, "index.html")
with open(path, "w", encoding="utf-8") as f:
    f.write(html)
print("已生成 %s（%.1f KB）与 rank.csv" % (path, len(html.encode()) / 1024))
