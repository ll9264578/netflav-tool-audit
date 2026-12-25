# 手机端 App 页面结构审计（只读）

> 审计对象：`D:\Software\netflav-tool\app-android`（Android 单 Activity + WebView 单页应用）
> 版本口径：`AndroidManifest.xml` → `versionCode=41 / versionName=2.9.4`；`assets/ui_version.txt` → `2026-12-20 20:52 · 视觉统一 / 243 张拼图换 DMM 竖版海报 / 首页只显示有磁力+按收录时间`
> 审计时间：2026-12-24
> 审计方式：纯静态通读源码 + 用无头 Chrome（390×844 @2x）加载本地 `assets/` 实拍界面，**未修改任何代码、数据库、配置、样式，未启停任何服务，未安装依赖**
> 说明：本文件只做「现状是什么」的事实记录与问题归类，**不含改版方案**。第 7 节截图均为本轮实拍，文件在 `docs/audit_shots/`。

---

## 0. 一页结论（给分析者的入口）

1. **一个 Activity 装下一整个 App**：`MainActivity.java`（838 行）只有一个 WebView，全部界面是 `assets/index.html`（7134 行，内联脚本约 5800 行）+ `offline.js / app.js / store.js / filter.js / ltx_set.js / magset.js`。启动先探电脑端 `/ui.json` 做热更新，探不到就退回 `file:///android_asset/index.html`。
2. **一级导航只有 5 个标签**：首页 / 搜索 / 分类 / 榜单 / 我的；「更多」是左上角汉堡抽屉里的 4 个手风琴（电脑与数据源 / 站点地址 / 维护 / 我的资料库）。另有 3 个全屏浮层：筛选抽屉（fSheet）、磁力面板（mgSheet）、侧边抽屉（drawer）。
3. **「搜索」标签里还藏着 3 个旧模式**：搜索 / 单个 / 批量（顶部 `#segS` 分段），旧的「单个查询」「批量查询」并没有删除，只是变成了分段页；旧的「榜单/番号源」页（`p-list`、`p-src` 里的 `srcStatus/libRow/pickRow/pcRow`）仍留在 DOM 里但已无入口。
4. **数据是「本机库为主、电脑库为加分项」**：本机离线库 34,978 条随包/seeded 落盘，搜索默认走本机库，点「电脑库」才走 8899 的 `/search.json`；磁力面板按「本机脱机磁力库 → 电脑 `/magnet.json` → 手机直连 sukebei」三级降级。
5. **本轮发现的高价值事实**（详见 §5 / §8）：
   - 底部选择栏 `#sSelBar` 只在 `SELMODE=true` 时渲染，但 `go()` 与返回手势都不清 `SELMODE`，**选择模式会跨标签残留**（截图 10、13 可见它出现在「我的」「演员」页上）；
   - `pcBase()` **在同一个脚本里声明了两次**（L3569 读输入框、L5970 只读 localStorage），后者覆盖前者，前一份是死代码；
   - `go('one') / go('many')` 时 `out.hidden` 不会置 true，**搜索结果网格与底栏会从旧页面残留在批量/单个页下方**（截图 14 实证）；
   - 抽屉底部版本写死「v2.6.1」，与 Manifest 的 2.9.4、`ui_version.txt` 的 2026-12-20 全部对不上；
   - `dist/` 里最新 APK 是 `magnet-query-v2.9.4.apk`（2026-12-15 00:18 构建），而 `assets/` 在 12-20 20:46–20:52 又改过一轮，**APK 与 assets 不同步**，12-20 那轮视觉统一只能靠热更新下发或重新打包才到手机；
   - 这是个**没有 git 的目录**（`fatal: not a git repository`），无法报告分支/提交。

---

## 1. 完整页面树

```
磁力查询 App（MainActivity → WebView）
├─ 全局外壳（index.html <body>）
│  ├─ .hdr 顶栏：☰（#menuBtn） + 品牌「磁力查询」 + 5 个 .tab
│  │   └─ #segS（仅搜索标签、非演员页可见）：搜索 / 单个 / 批量
│  ├─ #out 共享结果区（p-one / p-many / p-list 复用；home/cat/mine/actor/set 时 hidden）
│  ├─ #toast 提示条
│  ├─ #fMask 筛选遮罩 + #fSheet 筛选抽屉
│  ├─ #dwMask 抽屉遮罩 + #drawer 侧边抽屉
│  └─ #mgSheet 磁力面板
│
├─ ① 首页 p-home
│  ├─ .hero：slogan + #hSearch（点→搜索页并聚焦 sQ）
│  ├─ #hTabs 二级分段（6 个）：最新 / 有磁力 / 热门 / 有码 / 无码 / 中字
│  └─ #homeBody：计数行 + 2 列卡片网格（.grid.g3）+ #bEnd 到底提示（每批 BROWSE_STEP=24 滚动追加）
│
├─ ② 搜索 p-search
│  ├─ #dash 家底条（4 格：电脑数据源 / 手机番号 / 脱机磁力 / 封面；点→go('set') 打开抽屉）
│  ├─ #dsrc 数据源条：本机库(#dsLocal) / 电脑库(#dsPc) / 缓存(#dsRefresh)
│  ├─ .sbar：#sQ 搜索框 + #sFilter 筛选按钮（带 #sFC 徽标）
│  ├─ #qRow 快捷筛选：全部 / 有磁力 / 有封面 / 有码 / 无码 / 字幕 / 更多…（带 #qMoreN）
│  ├─ #sSum 已生效条件 chips（可单删，>1 个出现「清空」）
│  ├─ #out 结果区：结果头（共 N 部 · 第 x/y 页 · 本机库/电脑库 · 排序 · 选择/退出选择）+ 卡片网格 / 空态 + 分页器（上一页/页码/下一页/跳页/脚注）
│  └─ 浮层 #fSheet 筛选抽屉：顶栏（✕ / 标题+条件数 / 重置）→ #fState → #fTabs（分类/年份/演员/系列/更多）→ #fBody → #saveRow → 底栏（存条件 / 查看结果）
│
├─ ③ 分类 p-cat
│  ├─ #catWrap：总数说明 + 7 张分类卡（热门 / 有码 / 无码 / 中文字幕 / LTX 专区 / ed2k 专区 / 无链）
│  └─ #catView（隐藏态切换）：分类标题 + 年份横滑 chips + 演员 chips（展开全部）+ 列表 + #catMore
│
├─ ④ 榜单 p-src
│  ├─ #rankCats：热门榜 / 最新榜 / 有磁力榜
│  ├─ #rankIntro：本机库离线排行说明 + 「数据源」链接（→go('set')）
│  └─ #rankBody 排行列表
│  └─（历史遗留，初始 hidden、无入口）：#srcStatus #libRow #offRow #pickRow #pcRow
│
├─ ⑤ 我的 p-mine
│  ├─ #mineCats：收藏 / 有磁力 / 最近浏览 / 搜索历史
│  ├─ 搜索行：#mineQ + 「同步」(#mineSync)
│  ├─ #mineBody：卡片列表 / 搜索历史列表 / 导入备份的 textarea 面板
│  ├─ #out（共享容器）：点卡片后在这里渲染「我的」详情 openMineItem（含返回 #mBack）
│  ├─ #mineBar（多选条，按需）
│  ├─ 底部：「导出备份」#mineExp + 「导入备份」#mineImp
│  └─ #mineMsg 状态行
│
├─ ⑥ 演员 p-actor
│  ├─ .ahero：头像字 #aAv + #aName + #aSub + 三统计（#aTotal 全部 / #aMag 有磁力 / #aFav 我收藏的）
│  ├─ #aSeg：全部 / 仅有磁力
│  └─ #actorBody：卡片网格（同 #homeBody 渲染器，滚动追加）
│
├─ ⑦ 侧边抽屉 #drawer（手风琴）
│  ├─ accNet「电脑与数据源」→ #setSrc（renderSrcStatus 动态渲染）
│  ├─ accSite「站点地址」→ #setSite / #setSk / #setSave / #setTest / #setMsg
│  ├─ accMaint「维护」→ #setStore 存储自检 / #setReset 恢复默认地址 / #storeMsg
│  ├─ accMine「我的资料库」→ 4 个入口按钮（→go('mine') 并切到对应分类）
│  └─ #dwVer 页脚文案（写死 v2.6.1）
│
├─ ⑧ 磁力面板 #mgSheet
│  ├─ .mghd：#mgBack ‹ / #mgCode / #mgRefresh ↻ / #mgFav ☆
│  └─ #mgBody：加载态 → 英雄区（封面 + 标题 + 演员/收录/标签）+ 排序条 + 磁力行 + ed2k 行 + 空/错态
│
├─ ⑨ 旧入口页（仍在 DOM、仍可达）
│  ├─ p-one（单个）：#kw + #go + #selfcheck 网络自检 + #out
│  ├─ p-many（批量）：#batchIn + #paste + #clear + #runMany + #codes + #prog + #out
│  ├─ p-list（旧榜单）：#cats（热门/有码新片/无码/中文字幕）+ #out（仅 go('list') 可达，无 UI 入口）
│  └─ p-set（设置）：空壳 <div>，go('set') 被拦截改为开抽屉
│
└─ 外部出口
   ├─ 磁力/ed2k → Android.openMagnet → 系统 Intent（失败 toast 提示复制）
   ├─ 剪贴板读写 → Android.copy / Android.readClip
   └─ 深链 hash：#home #search #one #many #cat #cat:<id> #actor:<名> #src #mine（无 hash 默认 home）
```

---

## 2. 逐页功能明细

> 列含义：**联网** = 该操作会发 HTTP(S)；**依电脑** = 必须 8899 的 `source_hub` 在线；**离线** = 关掉电脑、断掉电脑也能正常用。
> 「本机库 34978 条 / 内置离线 .js」等数字来自 2026-12-20 assets 与截图实测（截图见 §7）。

### 2.1 全局外壳

| 元素 | 位置 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|---|
| ☰ `#menuBtn` | index.html:1032 | 切换 `#drawer`：加 `.on`、锁背景（body.fixed + top 偏移）、`aria-expanded` | — | 仅 DOM/滚动位置 `_dwY` | 否 | 否 | 是 |
| 5 个 `.tab` | 1036-1040 | `go(SUB_OF[tab] \|\| tab)`：切面板、切 `.on`、记忆 `SUB_OF`、滚回顶 | `SUB_OF` (6362) | `SUB_OF[tab]=k`（内存） | 否 | 否 | 是 |
| `#segS` 搜索/单个/批量 | 1042-1046 | `go('search' \| 'one' \| 'many')`；仅 `tab==='search' && k!=='actor'` 显示 | `mode` | `mode=k` | 否 | 否 | 是 |
| `#out` | 1229 | 共享结果容器；`go()` 中 `out.hidden = (mine\|cat\|home\|actor\|set)`（6399），**one/many 不隐藏** | — | — | — | — | — |
| `#toast` | 1304 | 2 秒提示 | — | — | 否 | 否 | 是 |
| 返回键 | MainActivity:820 → `window.__nfBack` (7084) | 逐层：mgSheet → drawer → fSheet → actor→来源页 → 非 search/home 回 search → false 交系统退出 | — | 关层 | 否 | 否 | 是 |
| 深链 hash | 7095-7104 | `#cat[:id]` `#actor:名` `#home/#search/#one/#many/#cat/#src/#mine`；无 hash → `go('home')` | `location.hash` | `go()` | 否 | 否 | 是 |

### 2.2 首页 `p-home`

| 元素 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|
| 顶部 slogan | 纯展示 | 静态 | — | 否 | 否 | 是 |
| `#hSearch` 搜索入口 | `go('search')` + 60ms 后聚焦 `#sQ`、滚到可见 | — | `mode='search'` | 否 | 否 | 是 |
| `#hTabs` 6 段 | `HOME.tab=k`，重算 `FILTER.query(browseCond(k))` 并把 `HOME.shown` 重置为 24 | `window.__OFFLINE.pool`（或 localStorage `nf_offline_v1`） | `HOME.tab/HOME.items/HOME.shown`；计数缓存 `HOME_CNT`（按库版本+磁力版本失效） | 否 | 否 | 是 |
| 分段「最新」 | `sort='fresh'`（按收录日倒序）+ `magOnly=true` | 同上 | — | 否 | 否 | 是 |
| 分段「有磁力」 | `magOnly=true` + `sort='date'`；**与「最新」只差排序字段** | 同上 | — | 否 | 否 | 是 |
| 分段「热门」 | `tags.hot=1` | 同上 | — | 否 | 否 | 是 |
| 分段「有码/无码/中字」 | `censored=1` / `uncensored=1` / `sub=1` | 同上 | — | 否 | 否 | 是 |
| 卡片网格 | 2 列 `.grid.g3`；标题清洗（`NF.cleanTitle`）、封面走 `coverBox`/`covHydrate`、右下 ☆ 收藏 | 条目字段 | ☆ → `STORE.upsert/fav` | 封面图本身走网络（有缓存则本地） | 否 | 是（有缓存封面时完整） |
| 点卡片 | 委托到 `.gc[data-i]` → `mgOpen(it)` 打开磁力面板 | — | 见 §2.5 | 否（进入面板后见面板） | — | — |
| 滚动追加 | `BROWSE_STEP=24`，`browseAppend()` 追加到 `#bEnd` 显示「往下滑，继续载入 N 部」/「已经到底了」 | `HOME.items` | `HOME.shown += 24` | 否 | 否 | 是 |

### 2.3 搜索页 `p-search`

| 元素 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|
| `#dash` 4 格 | `renderDash()`（4065）：电脑状态 / 手机番号数 / 脱机磁力番号数 / 封面缓存张数；**点整条 → `go('set')` 开抽屉** | `pcBase()`、`offdb().pool.length`、`FILTER.getPool('pc')`、`MAG.n`、`Android.covStat()` | 无 | 否（只读本地状态） | 否 | 是 |
| dash「电脑数据源」状态 | 文案：有地址且 20s 内没失败 →「已连接」；有地址但刚失败 →「连不上」；无地址 →「未设置」。**只是"配了地址且没记到失败"，并没有真的探测** | `RFAILAT`、`pcBase()` | 失败时 `RFAILAT=Date.now()` | 否 | 否 | 是 |
| `#dsLocal` 本机库 | `setDsrc('local')` → `SS.page=1` → `renderSearch()`；按钮数字 `dsLocalN` = 本机库条数 | `offdb().pool` | `DSRC='local'`，写 `localStorage.nf_dsrc` | 否 | 否 | 是 |
| `#dsPc` 电脑库 | `setDsrc('pc')`；按钮数字 `dsPcN` = 已缓存电脑库条数（`FILTER.getPool('pc')`） | `nf_pcpool` 缓存（`pcPoolPull` 写入） | `DSRC='pc'` | 取数时联网（`/search.json`） | 是（取数那一步） | 有缓存时离线可翻页（标记「电脑库·缓存」） |
| `#dsRefresh` 缓存 | `pcPoolPull()`：GET 电脑 `/full.json` 全量写 `pcpool` 缓存 | 8899 `/full.json` | 写 `pcpool`（localStorage/桥） | 是 | 是 | 否 |
| `#sQ` 搜索框 | `input` 180ms 防抖 → `SS.q`，`SS.page=1` → `renderSearch()`；回车收键盘 | `SS.q`，写入 `nf_search_state_v1` | 条件变化 | 否（本机）/ 是（电脑库） | 否 | 是 |
| `#sFilter` 筛选按钮 | `openSheet()` 打开 `#fSheet`；`#sFC` 显示生效条件数 `FILTER.activeCount(SS)` | `SS` | — | 否 | 否 | 是 |
| `#qRow` 快捷 chips | 全部（清空条件，保留 q 与 sort）/ 有磁力（`magOnly` 反选）/ 有封面（`covOnly`）/ 有码 / 无码（与有码互斥）/ 字幕（`tags.sub`）/ 更多…（开筛选抽屉）；各 chip 右上数字来自 `quickCounts()`；选中震动 8ms | `FILTER` 计数，`quickCounts` 按库+磁力版本缓存 | `SS.*`、`SS.page=1`、`persistSS()` | 否 | 否 | 是 |
| 「有码/无码互斥」 | `bindQuick` 里点有码会把 `uncensored=0`，反之亦然 | 代码 4013-4020 | `SS.tags` | 否 | 否 | 是 |
| `#sSum` 条件 chips | `sumChips()` 列出所有生效条件；点单个 ×→`dropCond(k)`；>1 个出现「清空」（清空保留 `q` 与 `sort`） | `SS` | `SS` 改、`persistSS()` | 否 | 否 | 是 |
| 结果头 | 「共 N 部 · 第 x/y 页 · [本机库/电脑库/电脑库·缓存] · 排序名 · 选择/退出选择」 | `SLOCAL/RMODE/SRTOTAL/RPAGE` | — | 否 | 否 | 是 |
| 卡片网格 | 2 列；卡片含封面/番号/标题/日期/收藏☆；选择模式下左上出现选中圈 | `SRES` | ☆ `STORE`；选择模式 → `SELS` | 封面图网络 | 否 | 是 |
| 点卡片 | 普通模式 → `mgOpen(it)`；选择模式 → 切换 `SELS[_n]` 并重绘 | — | `SELS` | 否 | 否 | 是 |
| 滑动连选 | 选择模式下 `touchmove` 用 `elementFromPoint` 划过即选中（只增不减） | — | `SELS` | 否 | 否 | 是 |
| 分页器 | 上一页/下一页（`gotoPage`）、页码输入框跳到指定页、脚注「共 N 部 · 本机库/电脑库」；电脑实时模式走 `loadPage(n)` 请求 `/search.json?page&size&cond`，失败降级本机库并给标记 | `SPAGE=30` | `SS.page` 持久化 | 电脑库时是 | 是 | 本机库时是 |
| 远端结果缓存 | 条件签名 `condQuery(SS)+page+size`，`RPATC` 最多 `RPATC_MAX` 条，切条件/翻页复用 | — | 内存 | — | — | — |
| 空态 | `renderEmpty`（空库/无结果/电脑不可用各自文案） | — | — | 否 | 否 | 是 |
| 选择模式底栏 `#sSelBar` | 固定浮层：已选 N 部 / 全选已载入 / 收藏 / 复制 / 查磁力；「查磁力」= 把番号填入 `#batchIn` → 退出选择 → `go('many')` → `recognize()` | `SELS`、`SRES` | 收藏→`STORE.upsert`；复制→剪贴板；查磁力→`batchIn` | 否 | 否 | 是 |

### 2.4 筛选抽屉 `#fSheet`

| 元素 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|
| 遮罩/✕/返回键 | `closeSheet(false)` 丢弃草稿 `DRAFT`（点「查看结果」才 `SS=DRAFT` 生效） | — | `DRAFT` 丢弃 | 否 | 否 | 是 |
| 顶栏 | 标题「筛选」+ 副标题「草稿 N 个条件」；「重置」= `fClear`（清空 `DRAFT` 并重绘） | `DRAFT` | `DRAFT=emptyState()` | 否 | 否 | 是 |
| `#fState` | 词/范围/条件数/结果数 chips | `DRAFT`、`FILTER.query` | — | 否 | 否 | 是 |
| `#fTabs` | 5 个 tab：分类 / 年份 / 演员 / 系列 / 更多；每组右上角有已选数 | `FTABS` (5351) | `FTAB` | 否 | 否 | 是 |
| 排序条 | 最新收录(`date`) / 热度(`views`) / 番号(`code`) 三选一 | `SORT_LABEL` | `DRAFT.sort` | 否 | 否 | 是 |
| 「分类」组 | 热门 / 有码 / 无码 / 中文字幕 / 有磁力 / 有封面 / LTX 专区（多选；有码无码同时勾会提示互斥）；注释说明「有磁力=手机脱机磁力库已有链，LTX=ltxlib 专有」 | `FILTER.facets` + `window.__LTX.n` | `DRAFT.tags/magOnly/covOnly/catLtx` | 否 | 否 | 是 |
| 「年份」组 | 横滑 chips，2026→2010 倒序，显示条数 | `facets.years` | `DRAFT.years` | 否 | 否 | 是 |
| 「演员」组 | 搜索框 + 按「有货数」排序的 chips（显示「有货/总数」）；「展开全部」；注释「只有首屏这几个是真有货的」 | `facets.actors`、`magActors` | `DRAFT.actors`（OR） | 否 | 否 | 是 |
| 演员 chip 短点/长按 | 短点 = `openActor(name)` 进演员主页；长按 = 勾选条件（见 `bindChipsIn`） | — | `ACTOR` / `DRAFT.actors` | 否 | 否 | 是 |
| 「系列」组 | 同演员，按有货排序 | `facets.series` | `DRAFT.series` | 否 | 否 | 是 |
| 「更多」组 | 画质、日期范围、仅收藏、番号精确匹配(`qMode='exact'`)、题材(`genres`)、常用条件（已存条件列表） | `facets.quality` 等 | `DRAFT.*` | 否 | 否 | 是 |
| 题材（genres） | `filter.js:pass` 注释明说：**本机库没有这一列，`e.genres` 恒为空，选了题材必然 0 结果**，上层会提示「题材条件需要电脑库」 | `DRAFT.genres` | 0 结果 | 否 | 否 | 是（但等于无效条件） |
| 「存条件」 | 显示 `#saveRow` 输入名字 → `saveOk` → `FILTER.saveFilter(name, DRAFT)` | `localStorage` 已存条件 | 写已存条件列表 | 否 | 否 | 是 |
| 「查看结果」 | `SS = DRAFT`、`SS.page=1`、`persistSS()`、关闭抽屉、`renderSearch()` | — | `SS` 生效 | 按当前数据源 | 电脑库时是 | 是 |

### 2.5 磁力面板 `#mgSheet`

| 元素 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|
| `#mgBack ‹` / 返回键 | `mgClose()` 关面板 | — | 清 `MGS` 状态 | 否 | 否 | 是 |
| `#mgCode` | 显示番号 | `MGS.it.code` | — | 否 | 否 | 是 |
| `#mgRefresh ↻` | 强制重查（`refresh=1`） | 三级来源 | 重写 `MGS.items/eds` | 可能 | 可能 | 否 |
| `#mgFav ☆` | 收藏切换 `STORE.upsert/unfav`，星变 ★ | `STORE.isFav` | 写收藏 | 否 | 否 | 是 |
| 加载态 | 先查 `mags` 脱机库，失败提示「本地库没有，正在找电脑 XXX 的磁力…」 | 截图 06 | — | — | — | — |
| 三级取数 | ① 本机 `Android.offGet('mags')` + `magOf(code)`；② 电脑 `/magnet.json?code=&refresh=`；③ 手机直连 sukebei（多镜像、按 infoHash 去重） | 见 `mgFetch` | ②③ 成功写回脱机库 `mgRemember` | ②③ 是 | ②是 | ①是 |
| 英雄区 | 封面（`coverBox`/缓存）、清洗后标题、演员、收录/发售日期、最多 6 个题材标签 | `MGS.it` | — | 封面图 | 否 | 是 |
| 排序 | 做种优先(`seed`) / 最新 / 大小 | `mgSortRows` | `MGS.sort`，重绘 | 否 | 否 | 是 |
| 磁力行 | 做种/大小/来源/名称；「复制」→ `copyText(magnet)`；「打开」→ `Android.openMagnet(url)` | `MGS.items` | 剪贴板 / 外部 App | 否 | 否 | 是（有行时） |
| ed2k 行 | 「复制」/「迅雷」（`openMagnet(ed2k://…)`，无应用时 toast「…先复制再粘到迅雷里」） | `MGS.eds` | 剪贴板 / 外部 App | 否 | 否 | 是（有行时） |
| 空态/错态 | `mgTip` 显示「本地与电脑都没有」等 | — | — | — | — | — |

### 2.6 分类 `p-cat`

| 元素 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|
| 7 张分类卡 | `CAT_DEF`：热门(561) / 有码(24468) / 无码(558) / 中文字幕(615) / LTX 专区(629) / ed2k 专区(数据未就绪→0) / 无链(10284)；每卡显示当前库条数 | `catTotal()` + `FILTER.hasEd/hasLtx` | `CS` 进入该分类 | 否 | 否 | 是（ed2k 需桥/脱机包，无则 0） |
| 分类列表头 | `‹ 分类 热门` + 右侧总数 | `CS` | — | 否 | 否 | 是 |
| 年份 chips | 「不限」+ 各年份（含条数），单选收窄 | `FILTER.facets` 基于 `yearOf` | `CS.year` | 否 | 否 | 是 |
| 演员 chips | 「不限」+ 演员（含条数），单选收窄 | `facets.actors` | `CS.actor` | 否 | 否 | 是 |
| 列表卡片 | 同首页卡片；点 → `mgOpen(it)`；样式里带分类标签（如「热门」） | `CS.items` | — | 封面图 | 否 | 是 |
| `#catMore` | 点一次 `CS.shown = min(len, shown + 30)` 后 `renderCatList()` 重绘（一次 +30 部） | — | `CS.shown` | 否 | 否 | 是 |
| `#catBack` | 列表头 `‹ 分类` 按钮：清空 `CS.cat/base/items` 回分类卡首页（**注意：只有这个页内按钮回分类卡；系统返回键走 `__nfBack` 会回搜索页**） | — | `CS` 清空 | 否 | 否 | 是 |
| 分类页与搜索页状态 | 独立 `CS`，不读写 `SS`（代码注释 1086 明说） | — | — | — | — | — |

### 2.7 榜单 `p-src`

| 元素 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|
| `#rankCats` 3 段 | 热门榜(`hot`) / 最新榜(`new`) / 有磁力榜(`mag`) → `RANK.tab` 重绘 | 本机库 `FILTER.query(rankCond)` | `RANK.tab` | 否 | 否 | 是 |
| 说明条 | 「本机库离线排行 · 点卡片直接看磁力」+「数据源」按钮 → `go('set')` | 静态 | — | 否 | 否 | 是 |
| 列表 | 排行卡片（序号 + 封面 + 番号 + 标题 + 日期）；点 → `mgOpen` | `RANK.items` | — | 封面图 | 否 | 是 |
| 遗留子区 | `#srcStatus / #libRow(#libQ #libCats #libPull #libDrop) / #offRow / #pickRow(#pickTitle #pickAll #pickNone #pickInfo #pickChips) / #pcRow` 在 DOM 里全部 `hidden`，由 `openSrc(k)` 才渲染；本轮未找到任何可见入口 | — | — | — | — | — |

### 2.8 我的 `p-mine`

| 元素 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|
| `#mineCats` 4 段 | 收藏(`fav`) / 有磁力(`mag`) / 最近浏览(`seen`) / 搜索历史(`hist`) → `MINE.k`，写 `nf_mine_k`，`renderMine()` | `STORE`、`RECENT_KEY` | `MINE.k` | 否 | 否 | 是 |
| `#mineQ` | 180ms 防抖过滤 `MINE.q`（搜番号/标题/演员） | `MINE.q` | — | 否 | 否 | 是 |
| `#mineSync` 同步 | `syncMine()`：GET 电脑 `/collections.json` → `STORE.merge`（新增/更新/删除计数）→ POST 本机 `STORE._raw()` 回写 → 成功回显「双向同步完成：电脑端现在 N 条」；失败给 403(token)/404(旧版)/超时/解析失败分型提示 | 8899 `/collections.json` | 合并进 `STORE`；电脑端收藏库被覆盖为合并结果 | 是 | 是 | 否 |
| 卡片列表 | `mineCardHtml`：封面/番号/标题/日期/磁力条数/收藏★（选择模式变勾选圈）；右上「选择」按钮 `#minePick` 进入 `MINE.sel={}` 多选；点卡片 → `openMineItem(r)` | `STORE.list` | — | 封面图 | 否 | 是 |
| 「我的」详情 `openMineItem` | **渲染进共享容器 `#out`**（`out.hidden=false`、`#mineBody.hidden=true`），内容：← 返回 `#mBack` + 大封面卡（番号/标题/演员/厂牌/时长）+ `myCardHtml`：收藏切换 / 磁力文本框（可选中复制）/ 备注输入+保存 / 复制磁力 | `STORE` | 收藏、备注写 `STORE.upsert`；`#mBack` 时 `out.hidden=true`、恢复 `mineBody` 并 `renderMine()` | 否 | 否 | 是 |
| 搜索历史列表 `renderHist` | `recent()`（`RECENT_KEY='nf_recent_v1'`）逐行：番号 + 「再查」+ 「删除」。「再查」= 填 `#kw` → `go('one')` → `runOne()`（**跳到旧「单个」页做在线查询，不是回到搜索页**）；「删除」= 过滤后写回 localStorage 并重绘 | `nf_recent_v1` | 删条目写回 | 「再查」是 | 否 | 「删除」是 |
| 多选 `#mineBar` | `renderSelBar(list)`：显示「已选 N · 有磁力 X · 无磁力 Y」+「全选」/「复制 N 条」（`copyMags(picked)` 拼磁力文本）/「取消」（`MINE.sel=null`）；选择模式下点卡片切换选中 | `MINE.sel`、`STORE` | 剪贴板 | 否 | 否 | 是 |
| `#mineExp` 导出备份 | `STORE.exportJSON()` → `copyText` → `#mineMsg`：「备份已复制到剪贴板：N 条 / X KB…」 | localStorage | 剪贴板 | 否 | 否 | 是 |
| `#mineImp` 导入备份 | `#mineBody` 内替换成 textarea + 导入/取消 → `STORE.importJSON(文本)` → toast「导入成功，共 N 条（新增 X）」 | 剪贴板粘贴的 JSON | 写 `STORE`（合并，带墓碑规则） | 否 | 否 | 是 |
| 空态 | 「这里还空着 / 查到作品后点☆收藏，就会收进来」 | — | — | 否 | 否 | 是 |

### 2.9 演员页 `p-actor`

| 元素 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|
| 头像字/名/副标 | `#aAv` 取名字首字、`#aName`、`#aSub` 显示最近收录日期 | `ACTOR` | — | 否 | 否 | 是 |
| 三统计 | 全部作品 / 有磁力 / 我收藏的 | `ACTOR.all/mags`、`STORE.fav` | — | 否 | 否 | 是 |
| `#aSeg` | 全部 / 仅有磁力 切换 → `renderActor()` | — | `ACTOR.mag` | 否 | 否 | 是 |
| 网格 | 同首页卡片渲染器 + 滚动追加 24；点 → `mgOpen` | 本机库按演员名过滤 | — | 封面图 | 否 | 是 |
| 来源记忆 | `ACTOR.from` 记录 `search`/`home`，返回键回来源页 | — | — | 否 | 否 | 是 |
| 入口 | 筛选抽屉「演员」组短点 chip；深链 `#actor:<名>` | — | — | — | — | — |

### 2.10 抽屉 `#drawer`

| 元素 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|
| 4 个 `.acc-hd` | `accOpen(id)` 手风琴（展开互斥，展开后 `scrollIntoView`） | — | `FOLD_OPEN`（内存） | 否 | 否 | 是 |
| accNet `#setSrc` | `renderSrcStatus()` 动态渲染：说明卡 + **电脑端地址**（输入 +「保存并连一次」） + 本机离线库卡（条数/更新时间/封面有值数） + 脱机包卡（重铺脱机包 / 缓存封面 / 清封面 + 说明） + 各源卡片（热门=netflav 等，含状态点/徽标/缓存条数/测速/清缓存） + 底部逐个测速 | 见 §2.10 说明 | — | — | — | — |
| 「保存并连一次」 | 归一化地址 → 写 `localStorage.nf_pc_url` → `pushHub(v)` 交 Java `Android.setHub` → `renderSrcStatus()`；成功后可能触发拉取 | 用户输入 | `nf_pc_url`（含 `?t=` 时被 Java 侧归一丢掉 query） | 可能 | 是 | 否 |
| 本机离线库卡 | 条数、更新时间、封面有值数（`window.__OFFLINE` 或 `nf_offline_v1`） | `offdb()` | — | 否 | 否 | 是 |
| 脱机包卡 | 「重铺脱机包」→ `Android.seedNow()` 从 APK 内置 gz 解压重铺；「缓存封面」→ `covSyncAll` 批量 `Android.covSync`（每批进度回调）；「清封面」→ `Android.covClear()`；无桥环境显示「这个包还不支持脱机存储，装 v2.6.1 以上才有」 | Java `files/off`、`files/cov` | 文件落盘/删除 | 封面缓存时是 | 否（直连图床失败才用电脑 `/cover`） | 是（重铺/清封面） |
| 各源卡片 | netflav「热门」等缓存条数、状态点、`refreshFeed`/测速/清缓存 | 电脑 hub `/codes.json` 等 | 写 `nf_feed_v2_*` 缓存 | 是 | 是 | 否 |
| accSite 站点地址 | `#setSite`（netflav）、`#setSk`（sukebei）两个输入 + 保存/测试连通；保存 → `NF.setSite/NF.setSk` 写 `nf_site_url/nf_sk_url`；测试 → `testSites()` | 出厂默认见 `app.js` `NF.sites()` | 自定义站点地址 | 测试时是 | 否 | 是（保存）；测试否 |
| accMaint 维护 | 「存储自检」→ `storeCheck()`（localStorage 可写?、收藏库统计、占用 KB、Java 文件备份大小、设备号）；「恢复默认地址」→ 清 PC_KEY 并恢复默认 | localStorage、`Android.loadStore`、`nf_dev_id` | 清 `nf_pc_url` | 否 | 否 | 是 |
| accMine 资料库 | 4 个按钮 → 设 `MINE.k`、关抽屉、`go('mine')` | — | `MINE.k`、`nf_mine_k` | 否 | 否 | 是 |
| `#dwVer` | 写死「磁力查询 v2.6.1 · 菜单已改为就地展开 · 数据存本机，电脑关着也能查」 | 静态文本 | — | 否 | 否 | 是 |

### 2.11 旧的单个 / 批量页（现在挂在「搜索」标签的分段里）

| 元素 | 真实行为 | 数据来源 | 操作后数据变化 | 联网 | 依电脑 | 离线 |
|---|---|---|---|---|---|---|
| `#segS` 分段 | 见 §2.1；真机/浏览器中在搜索页可见，可直接进「单个」「批量」 | — | `mode` | 否 | 否 | 是 |
| 单个 `#kw` | 输入自动转大写；回车或「查询」→ `runOne()` | 用户输入 | 写最近查询 `nf_recent_v1`；渲染到 `#out` | — | — | — |
| 单个 `#go` 查询 | `runOne` → `queryCode(code)`：先看本机脱机库（`mags`/`ed2k` 有就本地出），再并发 `queryNetflav` + `querySukebei` 在线查，按 infoHash 跨源去重；结果渲染到 `#out` | 本机脱机库 / netflav / sukebei | 历史、可能的自动保存 | 是（本地无结果时） | 否 | 否（本地无结果时） |
| 「网络自检」`#selfcheck` | `selfCheck()` 逐项探：netflav、sukebei、镜像、hub 等，输出诊断文本 | 网络 | — | 是 | — | 否 |
| 批量 `#batchIn` | `input` 450ms 防抖自动 `recognize()` 识别番号 → `#codes` chips | 文本 | `detected` | 否 | 否 | 是 |
| 「读剪贴板」`#paste` | `Android.readClip()` 填进 `#batchIn` 并 `recognize()`；空则 toast「剪贴板是空的」 | 系统剪贴板 | `batchIn` | 否 | 否 | 是 |
| 「清空」`#clear` | 清 `batchIn/#codes/#prog/detected` | — | 清内存 | 否 | 否 | 是 |
| 「识别并查询」`#runMany` | `runMany()` 并发池逐条 `queryCode`，写 `#prog` 进度，结果渲染到 `#out` | 同单个 | 历史、进度 | 是 | 否 | 否 |
| 页面残留 | **`go('one') / go('many')` 不隐藏 `#out`，上一步的搜索网格与 `#sSelBar` 会留在下方**（截图 14 可见批量页下方仍是 SSIS 搜索结果） | — | — | — | — | — |

### 2.12 遗留页 `p-list` / `p-set` / 旧「番号源」

| 页面 | 当前状态 | 说明 |
|---|---|---|
| `p-list`（旧榜单） | **无 UI 入口** | `go('list')` 可进：`loadList(LS.cat,1,false)` 拉 netflav 在线 `/censored` 等页解析 `__NEXT_DATA__`，`renderGrid` 渲染到 `#out`；`#cats` 4 个分类按钮有绑定。深链 hash 里也没有 `#list`。属于「代码还在、界面进不去」的旧路径。 |
| `p-set`（旧设置） | **空壳** | DOM 是空 `<div>`；`go('set')` 在 6367 被拦截：`fillSet(); renderSetSrc(); drawOpen(true); accOpen('accNet')` → 改成开抽屉并展开「电脑与数据源」。 |
| 旧「番号源」页（`#srcStatus/#libRow/#offRow/#pickRow/#pcRow`） | **无入口、默认 hidden** | `openSrc(k)`、`renderSrcStatus`、`pullOffline`、`renderLib`、`libQ` 等函数都还活着，但 `p-src` 现只渲染 `rankBody`；这些容器在 `go('src')` 时保持隐藏。 |
| `src_adapter.js`（421 行） | **死文件** | `assets/` 里存在，但 `index.html` 与其它脚本均未 `<script>` 引用或调用（全目录 grep 无命中）。 |

---

## 3. 页面跳转关系（Mermaid）

```mermaid
flowchart TD
  subgraph TABS[一级标签 5 个]
    HOME[首页 p-home]
    SEARCH[搜索 p-search]
    CAT[分类 p-cat]
    RANK[榜单 p-src]
    MINE[我的 p-mine]
  end

  subgraph LEGACY[搜索页内旧模式 + 无入口旧页]
    ONE[单个 p-one]
    MANY[批量 p-many]
    LIST[旧榜单 p-list · 无入口]
    SET[p-set 空壳]
  end

  DRAWER[侧边抽屉 drawer<br/>4 个手风琴]
  FSHEET[筛选抽屉 fSheet]
  MGSHEET[磁力面板 mgSheet]
  ACTOR[演员页 p-actor]
  RANKDETAIL[榜单 / 搜索结果<br/>写进 #out]

  HOME -- "点 hSearch" --> SEARCH
  HOME -- "点卡片" --> MGSHEET
  SEARCH -- "点卡片 / 长按演员" --> MGSHEET
  SEARCH -- "短点演员 chip" --> ACTOR
  SEARCH -- "点 筛选 / 更多…" --> FSHEET
  SEARCH -- "点 选择→查磁力" --> MANY
  SEARCH -- "segS 分段" --> ONE
  SEARCH -- "segS 分段" --> MANY
  SEARCH -- "深链 #one/#many" --> ONE
  SEARCH -- "深链 #one/#many" --> MANY
  CAT -- "点分类卡" --> CATDETAIL[catView 列表]
  CATDETAIL -- "点卡片" --> MGSHEET
  RANK -- "点卡片" --> MGSHEET
  MINE -- "点卡片" --> MINEDETAIL["我的详情(openMineItem)"]
  MINEDETAIL -- "返回 mBack" --> MINE
  ACTOR -- "点卡片" --> MGSHEET

  HOME -- "☰ menuBtn" --> DRAWER
  SEARCH -- "☰ menuBtn" --> DRAWER
  SEARCH -- "点 dash" --> DRAWER
  RANK -- "点 数据源" --> DRAWER
  DRAWER -- "accMine 4 按钮" --> MINE
  DRAWER -- "保存并连一次 / 测试" --> DRAWER

  FSHEET -- "查看结果" --> SEARCH
  MGSHEET -- "‹ 返回" --> PREV[回到来源页]
  ACTOR -- "返回" --> PREV

  SEARCH -.->|"go list 仅代码可达"| LIST
  SEARCH -.->|"go set 被拦截"| DRAWER
  SET -.->|"空壳，实际开抽屉"| DRAWER

  classDef overlay fill:#2b2135,stroke:#8a6fc0;
  class DRAWER,FSHEET,MGSHEET overlay;
```

**叠层与返回优先级**（`window.__nfBack`，7086-7093；MainActivity:820）：

```
mgSheet（磁力面板）
  → drawer（侧边抽屉）
    → fSheet（筛选抽屉）
      → actor（回 ACTOR.from：home / search）
        → 非 search/home 的 mode（如 mine/cat/src/one/many/list）→ 回 search
          → 返回 false → 系统退出 App
```

---

## 4. 八条关键业务流程

> 每条都标注：触发 → 主链路 → 写的存储 → 失败/降级 → 代码位置。

### A. 启动与热更新回退

1. `MainActivity.onCreate`（L60）→ `boot()`（L139）：先把 APK 内置 `seed_mags.json.gz` / `seed_ed2k.json.gz` 解压到 `files/off/`（签名取 gz 未压缩长度，变化才重播，覆盖前留 `.bak`，L185-236）。
2. 读 SharedPreferences `nf/hub`，为空直接 `file:///android_asset/index.html`。
3. 非空：线程里 `GET {hub}/ui.json`（800ms 超时），`ok && ver>0` → 加载 `{hub}/ui/?v=ver`（电脑上的前端热更新）；异常/`ver=0` → 退回内置 assets。
4. WebView 里 `onReceivedError` 主文档失败且还没回退过 → 强制回 `file:///android_asset/index.html`（L95-101），防白屏。
5. 页面内（`<script>` 结尾）：读 hash 深链 → `go(...)`；无 hash → `go('home')`；`mode` 初值 `'search'` 时先 `renderSearch()` 一次。

**失败/降级**：`/ui.json` 401（token 策略；8899 目前对 Tailscale 网段免 token，所以手机经 Tailscale 不受影响）、超时、电脑关机 → 全部退内置页；内置 `offline.js` 加载失败时由 `Android.loadOffline()` 兜底 `evaluateJavascript` 注入。

**相关存储**：Java `files/off/{mags,ed2k}` 及其 `.seeded`、`files/cov/*`、`files/store.json`；Web `localStorage`（origin 相关：`file://` 与 `http://ip:8899` 各一份，互不相通——注释 3064/545 已说明这是脱机包要落 Java 文件的原因）。

### B. 首页浏览 → 卡片 → 磁力面板 → 复制/打开/收藏

1. 进首页：`renderHome()` → `browseCond(HOME.tab)` → `FILTER.query()`（本机库）→ `HOME.items`；`HOME.shown=24` 分批渲染；滚到底 `browseAppend()` 每次 +24。
2. 点卡片（`.gc[data-i]` 委托）→ `mgOpen(it)`：写 `MGS.it`、面板加 `.on`、锁 `body.overflow`、`mgFetch()`。
3. `mgFetch` 顺序：`magLoad` 已载入的 `mags` 脱机库有该番号 → 直接渲染；否则有电脑地址 → `GET /magnet.json?code=&refresh=`；再否则 `mgSukebei(it)` 直连 sukebei 多镜像。
4. 渲染：英雄区 + 排序条 + 磁力行 + ed2k 行；「复制」→ `copyText`（先 `Android.copy`，无桥走剪贴板 API）；「打开」→ `Android.openMagnet` → `Intent.ACTION_VIEW`，无应用用 toast 兜底（ed2k 专用文案）。
5. ☆/★：`STORE.isFav` → `STORE.upsert(code,{fav:1}) / STORE.unfav(code)`；`syncFav()` 把收藏键集合注入 `FILTER.setFavSet`，并触发脱机持久化。
6. 查到的在线结果会 `mgRemember(code, items)` 写回脱机磁力库，下次断网也能看。

**离线**：有脱机磁力库时整条链路离线可用；无则面板停在「正在查…」直到超时/报错（截图 06 即浏览器无桥环境下的降级态）。

### C. 搜索 / 筛选 / 分页（本机库 vs 电脑库）

1. 默认 `DSRC = localStorage.nf_dsrc || 'local'`；首次启动还会把 `DEFAULT_PC_URL = http://100.120.69.20:8899` 写进 `nf_pc_url`（若为空）。
2. 本机库：`renderSearchLocal()` → `filterReady()` → `FILTER.query(effState(SS))` → `SLOCAL` 全量 → `showLocalPage()` 按 `SPAGE=30` 切页 → `renderSearchCards()`。
3. 电脑库：`canRemote()`（有地址 && 非「仅收藏」&& 20s 内没失败）→ `loadPage(n)` GET `/search.json?page&size&condQuery(SS)`；成功 `applyRemote`（标记 `RMODE='pc'`，结果头写「电脑库」）；失败 `RFAILAT=now`、降级本机库并改徽标文案；返回体若带缓存则写 `pcpool`。
4. 筛选：`openSheet()` 快照 `DRAFT = clone(SS)`；每个 chip 改 `DRAFT`，`FILTER.facets(DRAFT)` 实时算每个选项计数（「有货/总数」双数字）；「查看结果」才 `SS=DRAFT` 并 `renderSearch()`；关闭则丢弃草稿。
5. `persistSS()` 把 `SS` 写到 `localStorage.nf_search_state_v1`，下次启动恢复上次条件（含 `page`）。
6. 分页：本机模式只切片纯内存；电脑实时模式每页发请求（`RPATC` 按 `cond+page+size` 缓存）。

**离线**：本机库全程离线；电脑库/同步/缓存三类操作需要 8899。

### D. 单个 / 批量查询（旧入口，仍在「搜索」分段）

1. 搜索标签顶部分段点「单个」→ `go('one')`：`#kw` 输入 → `runOne()`。
2. `queryCode(code)`（1486）：先查本地（`mags`/`ed2k` 命中即本地返回，`netOk=false`）；否则 `queryNetflav(code)` + `querySukebei(code)` 并发，跨源按 `btih` 去重；返回 `groups/total/errors/netOk/skOk/...`。
3. `runOne/renderSingle` 把结果写进 `#out`（共享容器），写 `nf_recent_v1`（最近查询）。
4. 「批量」：`#batchIn` 粘贴 → 450ms 防抖 `recognize()` 识别番号 chips（`#codes`）→ `runMany()` 并发池逐条 `queryCode`，`#prog` 进度，成功/失败条数汇总，结果进 `#out`。
5. 选择模式底栏「查磁力」= 快捷入口：把已选番号塞 `#batchIn` → `go('many')` → `recognize()`。

**已知界面问题**：进入 one/many 时 `#out` 未隐藏，会露出上一页的搜索结果网格与 `#sSelBar`（截图 14）。

### E. 分类 → 年份/演员收窄 → 点卡

1. `go('cat')` → `renderCat()` 渲染 7 卡（每卡条数由 `catTotal` 现算）。
2. 点卡 → `openCat(id)`：`CS = {cat:id, year:'', actor:'', n:step}`，隐藏 `catWrap` 显示 `catView`。
3. `renderCatList()`：`FILTER.query` + `catCover` 等；年份 chips 点选 → `applyCatFilters()` 写 `CS.year`；演员同理；`#catMore` 增 `CS.n`。
4. 点卡 → `mgOpen(it)`（同流程 B）。
5. 返回：页内「‹ 分类」（`#catBack`）回到分类卡首页；**系统返回键走 `__nfBack` 的非 search/home 分支直接回 `search`**——两条返回路径终点不一致。
6. 分类页独立 `CS`，不污染搜索的 `SS`。

### F. 榜单

1. `go('src')` → `renderRank()`；三 chip 改 `RANK.tab`（热门/最新/有磁力）。
2. `rankCond(tab)` 生成本机条件（热度排序/收录时间/有磁力优先），`FILTER.query` 取前 N 渲染 `#rankBody`；点卡 → `mgOpen`。
3. 「数据源」按钮 `go('set')` → 开抽屉展开 accNet。
4. 旧榜单（`p-list`）仍可由 `go('list')` 触发 `loadList()`（在线抓 netflav 分类页），但无 UI 入口。

### G. 我的资料库：收藏 / 历史 / 同步 / 导出导入

1. `renderMine()`：按 `MINE.k`（fav/mag/seen/hist）与 `MINE.q` 过滤 `STORE` 得到列表；`mineCardHtml` 渲染；空态文案。
2. 收藏：卡片星标或磁力面板星标 → `STORE.upsert(code,{fav:1...}) / STORE.unfav(code)`；`STORE.backup()` 300ms 节流调 `Android.saveStore(json)`，落 `files/store.json`；`STORE.fromBackup()` 启动时若 localStorage 空则从 Java 回灌。
3. `seen` 最近浏览来自 `STORE` 的 `seen` 字段（打开详情/卡片时写）；`hist` 搜索历史来自 `nf_recent_v1`，「再查」= 填 `#kw` → `go('one')` → `runOne()`（跳去旧「单个」页在线查），「删除」= 过滤写回 localStorage。
4. 卡片列表点一项 → `openMineItem(r)`：把「我的详情」**渲染进共享的 `#out`**（`#mineBody` 暂时隐藏），含收藏切换 / 磁力文本框 / 备注 / 复制磁力；`#mBack` 返回列表。多选：`#minePick` 进选择 → `#mineBar` 全选 / 复制 N 条 / 取消。
5. 「同步」`syncMine()`（5988）：GET `base + '/collections.json' + pcTok()` → `STORE.merge(obj.data)` → POST `STORE._raw()` 回去；`403` 提示「token 不对 —— 地址后面要带 ?t=那串口令」；`404` 提示电脑端程序是旧版。
6. 「导出备份」：`STORE.exportJSON()` 整包复制到剪贴板并提示条数/KB；「导入备份」：把 `#mineBody` 内替换成 textarea + 导入/取消，粘贴后 `STORE.importJSON` 合并。

**离线**：收藏/浏览/历史/导出导入全离线；只有「同步」需要电脑在线。

### H. 抽屉设置：地址、站点、维护、脱机包

1. `#menuBtn` → `drawOpen(true)`；展开某手风琴 `accOpen(id, only)`。
2. accNet：「保存并连一次」→ `normPc()` 归一地址 → 写 `nf_pc_url` → `pushHub()`（`Android.setHub`，Java `normalizeHub` 又去一次文件名与 query）→ `renderSrcStatus()` 重新渲染各卡状态。`pcBase()`/`pcTok()` 从这里读地址与 token。
3. 脱机包卡：`seedNow()`（Java 同步解压内置 gz 到 `files/off`，覆盖前 `.bak`）、`covSyncAll`（批量下封面到 `files/cov`，进度回调 `__covProg/__covDone`）、`covClear`；浏览器无桥时整卡显示「不可用」。
4. accSite：`#setSave` → `NF.setSite/setSk` 写 `nf_site_url/nf_sk_url`；`#setTest` → `testSites()` 逐个打日志到 `#setMsg`。
5. accMaint：`storeCheck()` 输出「localStorage 可写？/ 收藏条数 / 占用 KB / 文件备份大小 / 设备号」；`#setReset` 清 `nf_pc_url`。
6. accMine：4 个入口跳 `mine` 对应分类。

**注意点**：`pushHub()` 把 localStorage 原值交给 Java，而 `MainActivity.normalizeHub` 会砍掉 `?t=…`（L134），所以存在 pref 的地址**不带 token**；`/ui.json` 探测因此是无 token 请求。8899 对 Tailscale 网段免 token，手机正常；若是局域网 IP 直连（非 100.64/10），`/ui.json` 会 403 → 热更新失效但内置页仍能打开。**此点未在真机验证，属代码推断。**

---

## 5. 重复与交互问题分析（只陈述事实与证据，不含改法）

| # | 问题 | 证据 / 位置 | 影响 |
|---|---|---|---|
| P1 | **选择模式跨页残留** | `SELMODE` 仅由 `#sSelMode`（4667）切换、由「查磁力」（4780）清除；`go()` 不重置；`__nfBack` 也不处理。`renderPickBar` 在 `SELMODE=true` 时把 `#sSelBar` 挂到 `document.body` | 截图 10（我的）、13（演员）底部都出现「已选 0 部 / 全选已载入 / 收藏 / 复制 / 查磁力」；按返回键不会退出选择模式，切标签也不退 |
| P2 | **进入「单个/批量」时旧结果与底栏不隐藏** | `go()` 6399：`out.hidden = (k==='mine'\|\|k==='cat'\|\|k==='home'\|\|k==='actor'\|\|k==='set')`，`one/many` 不在列 | 截图 14：批量页下方仍是上一次搜索的 SSIS 卡片；且 `#out` 同时被 `runOne/runMany` 写入，两套结果会叠在同一个容器上下文里 |
| P3 | **`pcBase()` 重复声明** | 3569 版读 `$('pcUrl').value`（输入框即时值）与 localStorage；5970 版只读 localStorage，并在「空地址 + http 热更新源」时返回 `location.origin`。同脚本后者覆盖前者 | 3569 版成死代码；输入框改了未触发 change/save 时，依赖 `pcBase()` 的 `canRemote/searchUrl/magUrl/offUrl/syncMine` 拿不到新值；「热更新源即电脑」的兜底会让某些场景下 `pcBase()` 永远非空（截图里 dash 误显「已连接」就是这个逻辑在本地 http 预览下的表现） |
| P4 | **dash「已连接」不是真连接** | 4068：`pcOn = !!base && (Date.now() - RFAILAT > 20000)`，没有探测 | 用户看到绿点「已连接」，实际电脑可能已关机；20s 冷却期内失败也仍显示已连接 |
| P5 | **版本号三处不一致** | Manifest `2.9.4`；`ui_version.txt` `2026-12-20 20:52`；`#dwVer` 文本写死 `v2.6.1`（1301）；`pullMags` 缺失提示「装 v2.6.1 以上的包」（3610 附近）；脱机包卡「装 v2.6.1 以上才有」 | 测试/用户对版本的判断没有可信来源；也说明热更新只改 assets、不改 Java 常量 |
| P6 | **APK 与 assets 不同步** | `dist/magnet-query-v2.9.4.apk` 时间 `12-15 00:18`、`_build.log` 同时间；`assets/index.html` 12-20 20:46、`ui_version.txt` 12-20 20:52、`magset/offline/seed_*.gz` 12-20 20:52 | 12-20 的「视觉统一 / 竖版海报 / 首页排序」只存在于 assets；不重新打包、也不靠 8899 热更新，手机就看不到 |
| P7 | **首页「最新」与「有磁力」近乎重复** | browseCond 6138：`new` → `sort='fresh'`+`magOnly`；`mag` → `sort='date'`+`magOnly` | 两个 tab 结果集合相同、只差排序；标签语义（「最新 vs 有磁力」）与实现（都是「有磁力」）不一致 |
| P8 | **同一内容三套卡片、两套「详情」** | 搜索页/首页/分类/演员/榜单都用 `cardHtml2` + `mgOpen`；「我的」用 `mineCardHtml` → `openMineItem`（写进 `#out`，含磁力文本框+备注） | 用户点同一部片，在首页/搜索是弹磁力面板，在「我的」是整页详情；收藏/备注只在后者可编辑 |
| P9 | **题材(genres)是空条件** | filter.js 410-414 注释：本机库无 `genres` 列，选了必 0 | 筛选「更多」里若仍展示题材，会是陷阱；代码注释称上层会提示，但默认仍可勾 |
| P10 | **分类列表返回层级断点** | 页内有 `#catBack`（‹ 分类）回分类卡首页；但 `__nfBack` 只看 `mode`：非 search/home 一律 `go('search')`（7090） | 在「分类→某分类列表」按系统返回键会回搜索页而不是分类卡首页，与页内返回按钮终点不一致；「我的→详情」由 `#mBack` 自己处理，返回层级规则不统一 |
| P11 | **旧代码/旧容器长期残留** | `p-list`、`p-set`、`p-src` 里 5 个 hidden 容器、`src_adapter.js`（未引用）、旧函数 `renderFeed/openSrc/loadList/refreshFeed`、`offline.js` + `magset.js` 两份大数据快照（11.6MB 级） | 首包体积、维护成本；静态读代码时极易把旧路径当现行功能 |
| P12 | **`ed2k 专区` 数字依赖桥** | 分类卡 `ed2k 专区` 在无 Android 桥的浏览器里显示「数据未就绪」（截图 07）；真机 `Android.offStat('ed2k')` 有值才显示数 | 功能存在，但状态与 `ed2k` 脱机包是否已解压强绑定；不说明原因时像坏了 |
| P13 | **底部固定栏与页面内容重叠风险** | `#sSelBar` 固定挂 body；`#mineBar` 在 `#mineBody` 后；两者无互斥/偏移约定 | 截图 10 在「我的」页同时存在空态内容 + `#sSelBar`，覆盖在底部；移动端需注意安全区/手势条 |
| P14 | **搜索页状态恢复只存 `SS`** | `persistSS()` 存 `nf_search_state_v1`；不存 `DSRC`?（`DSRC` 另存 `nf_dsrc`）、不存 `MINE.k`（另存 `nf_mine_k`） | 多份 localStorage 键各自恢复，容易出现「条件恢复了但数据源/模块不一致」的组合 |
| P15 | **`p-one/p-many` 在搜索页仍可见，文档/文案却按旧版** | `#segS` 在 `tab==='search'` 始终显示（截图 02/03 顶部「搜索｜单个｜批量」）；`dwVer` 说「菜单已改为就地展开」 | 一级信息架构里塞了两套并行的查询入口（搜索页 vs 单个/批量），用户需要自己理解区别 |

---

## 6. 数据结构与功能边界

### 6.1 本机存储键

| 键 / 文件 | 位置 | 谁写 | 谁读 | 丢了会怎样 |
|---|---|---|---|---|
| `nf_offline_v1` | localStorage | `pullOffline()`（从电脑 `/offline.json`）/ `bootOffline` / `libDrop` 移除 | `offdb()`、`filter.js ensure()` | 回退内置 `window.__OFFLINE`（`offline.js`） |
| `window.__OFFLINE` | `offline.js`（11.5MB，键：`at, site, n, cats, pool, fresh, __src`） | 构建时生成 | 首页/搜索/分类/榜单/演员 | 无（脚本加载失败时由 Java `loadOffline()` 兜底） |
| `window.__LTX` | `ltx_set.js`（629 个番号） | 构建时生成（2026-12-13） | `hasLtx` → LTX 专区/筛选 | LTX 筛选失效 |
| `nf_pc_url` | localStorage | 首次启动写默认值；`保存并连一次` | `pcBase()/pcTok()`、sync、搜索、磁力 | 电脑库/同步/热更新链路不可用；本机库不影响 |
| `nf_dsrc` | localStorage | `setDsrc` | 启动恢复数据源 | 默认本机库 |
| `nf_search_state_v1` | localStorage | `persistSS` | 启动恢复 `SS` | 条件重置 |
| `nf_mine_k` | localStorage | 点分类/抽屉入口 | 启动恢复「我的」当前分类 | 默认收藏 |
| `nf_recent_v1` | localStorage | `runOne/runMany` 等 | 我的-搜索历史 | 历史清空 |
| `nf_store_v1` | localStorage | `STORE.backup()` | `STORE` 启动读 | 收藏/备注/浏览记录；有 Java 备份时 `fromBackup()` 回灌 |
| `nf_dev_id` | localStorage | `STORE.devId` | 存储自检、合并 | 重新生成 |
| `nf_site_url` / `nf_sk_url` / `nf_pick_v1` / `nf_feed_v2_*` | localStorage | 站点地址保存 / 旧筛选 / 旧 feed 缓存 | 分别由 `applySites` / 旧代码读 | 对应旧功能重置 |
| `files/store.json` | Java 私有目录 | `Android.saveStore`（`STORE.backup` 300ms 节流） | `Android.loadStore` | 同 `nf_store_v1` 的冗余备份 |
| `files/off/mags`、`files/off/ed2k`（+`.seeded`/`.bak`） | Java 私有目录 | `seedOnePackage` 解压内置 gz；`offPut` 前端写回（`mgRemember`） | `Android.offGet/offStat`、`magLoad/edLoad` | 脱机磁力/ed2k 列表为空；本机库不受影响 |
| `files/cov/*`（jpg/webp/png/gif，key=md5(原图URL)） | Java 私有目录 | `Android.covGet/covSync`（`coverDataUri`） | `covStat/covClear`、封面 hydrator | 封面需重新联网 |
| `localStorage.nf_offline_v1` vs `files/off/mags` | 两套 | — | — | **两套「离线」概念并存**：`off` = 番号库；`mags`/`ed2k` = 磁力/电驴链接库 |

### 6.2 数据源与边界

| 数据 | 权威来源 | 手机侧副本 | 降级顺序 |
|---|---|---|---|
| 番号/标题/演员/年份/封面 URL | 电脑 `hub/magnet.sqlite`（见 `hub/DATA_SCHEMA.md`） | `offline.js`（内置）/ `nf_offline_v1`（拉取） | 内置 |
| 电脑库全量 | 8899 `/full.json` | `pcpool`（`FILTER.getPool('pc')`） | 无缓存 → 不可选电脑库 |
| 搜索结果（电脑条件查询） | 8899 `/search.json` | 内存 `RPATC`（页缓存） | 失败 → 本机库 |
| 番号磁力 | 8899 `/magnet.json`（内部再查 sqlite + 源） | `files/off/mags`（`mgRemember` 回写） | 本地 → 电脑 → 手机直连 sukebei |
| ed2k | 同 sqlite | `files/off/ed2k` | 本地 → 电脑（如有） |
| 收藏/备注 | 用户本机 | `nf_store_v1` + `store.json` | 与电脑双向同步 `/collections.json` |
| 封面 | 源站图床 / 电脑 `/cover?u=` | `files/cov` | 直连 → 电脑代理 |
| UI 资源 | 电脑 `assets/`（热更新） | APK `assets/` | 8899 `/ui/` → 内置 |

### 6.3 关键常量

- `SPAGE=30`（搜索每页）、`BROWSE_STEP=24`（首页/演员滚动追加）
- `DEFAULT_PC_URL = 'http://100.120.69.20:8899'`（2073）
- `PC_KEY='nf_pc_url'`、`OFFSTORE='nf_offline_v1'`、`RECENT_KEY='nf_recent_v1'`
- 磁力面板排序：`seed`（做种优先）/`new`/`size`
- 搜索排序：`date`（最新收录）/`views`（热度）/`code`（番号）/`fresh`（首页专用按收录时间）
- 归一化函数三处：`index.html normCode`（旧）/`filter.js normCode`(64)/`MainActivity` 不涉及；**规则必须一致**（ltx_set.js 注释亦提醒）
- 服务端口：App 只用 **8899**（`source_hub`）；**不访问 8901**（状态墙/协作层，与 App 无关）

---

## 7. 真实截图索引（2026-12-24 实拍）

> 拍摄方式：无头 Chrome，390×844，deviceScaleFactor=2，把 `assets/` 挂在本机临时 HTTP（127.0.0.1:8962-8964）上打开 `index.html`，脚本通过点击/调用 `window.__APP` 切页。**这是浏览器环境，没有 Android 桥**，因此以下三处与真机不同：① 抽屉里脱机包卡显示「不可用（装 v2.6.1 以上）」，真机走 Java 桥可用；② dash「封面」为 0（无 `covStat`）；③ 分类「ed2k 专区」显示「数据未就绪」（无 `offStat('ed2k')`）。其余布局/文案/数量来自当前 assets 实测。

| 文件 | 截的是什么 | 支撑的结论 |
|---|---|---|
| `audit_shots/01-home.png` | 首页：slogan、hSearch、6 个分段（最新/有磁力/热门/有码/无码/中字）、计数「24694 部 · 本机库 · 按收录时间倒序」、2 列卡片 | §2.2；首页默认只显示有磁力的「最新」 |
| `audit_shots/02-search.png` | 搜索页首屏：顶部分段（搜索/单个/批量）、dash 四格、数据源条、搜索框+筛选、快捷 chips、结果头 | §2.1/2.3 |
| `audit_shots/03-search-result.png` | 搜「SSIS」后的结果：条件 chip `SSIS×`、筛选徽标 1、共 930 部 第 1/31 页、卡片（封面+番号+标题+日期+☆） | §2.3 搜索/条件摘要/分页 |
| `audit_shots/04-filter-sheet.png` | 筛选抽屉「分类」tab：排序三选、分类 7 个 chip（有货/总数）、说明文案、底栏「存条件 / 查看 930 部」 | §2.4 |
| `audit_shots/05-filter-actor.png` | 筛选抽屉「演员」tab：搜索框、按有货排序的演员 chips（如 蒼井すず 399、吉高寧々 275/276、桜みお 204/205）、「展开全部」 | §2.4 演员组 |
| `audit_shots/06-magnet-sheet.png` | 磁力面板打开后的降级态：「本地库没有，正在找电脑 SSIS960 的磁力…」+ 顶栏返回/刷新/收藏 | §2.5 三级取数；无桥环境无磁力库 |
| `audit_shots/07-cat.png` | 分类页 7 卡：热门 561 / 有码 24468 / 无码 558 / 中文字幕 615 / LTX 专区 629 / ed2k 专区 数据未就绪 / 无链 10284 | §2.6；ed2k 依赖脱机包 |
| `audit_shots/08-cat-list.png` | 分类「热门」列表：年份 chips（不限/2026 558/2025 1/2023 1…）、演员 chips、卡片带「热门」标签 | §2.6 收窄 |
| `audit_shots/09-rank.png` | 榜单页：三 chip、说明条+「数据源」、按热度排序卡片（HND-357 等） | §2.7 |
| `audit_shots/10-mine.png` | 我的-收藏空态 + 同步/导出导入按钮 + **底部残留选择栏「已选 0 部…」** | §2.8；**P1 证据** |
| `audit_shots/11-drawer.png` | 抽屉展开：4 个手风琴 + 页脚「磁力查询 v2.6.1 · …」 | §2.10；**P5 证据** |
| `audit_shots/12-drawer-net.png` | 抽屉「电脑与数据源」：电脑地址 `http://100.120.69.20:8899` + 保存并连一次、本机离线库 34978 条/更新于 2026-12-20 19:05、脱机包卡、热门源卡 | §2.10 |
| `audit_shots/13-actor.png` | 演员页「美園和花」：全部 2227 / 有磁力 2227 / 我收藏的 0、全部/仅有磁力分段、卡片带选中圈、**底部同样残留选择栏** | §2.9；**P1 证据** |
| `audit_shots/14-many.png` | 批量页：textarea + 读剪贴板/清空/识别并查询 + **下方残留搜索网格与选择栏** | §2.11；**P2 证据** |
| `audit_shots/15-one.png` | 单个页：#kw + 查询 + 网络自检（同为旧页面，下方同样残留 #out） | §2.11 |
| `audit_shots/16-select-mode.png` | 搜索页选择模式：结果头变「退出选择」，卡片左上出现选择圆圈，底部选择栏（已选 0 部/全选已载入/收藏/复制/查磁力） | §2.3 选择模式 |
| `audit_shots/17-mine-hist.png` | 我的-搜索历史 tab（空态） | §2.8 |

**历史截图（旧版 UI，仅供对照，不代表当前版本）**：`app-android/_shots/`（2026-12-10 ~ 12-11，标题含 `v22_*`、`m1~m6_*`、`search_v3_*` 等，共 18 张）；`app-android/` 根目录下还有 `ui_*.png`（v2.x 早期）；这些早于 12-20 视觉统一，**不要当成当前界面**。

---

## 8. 当前工程真实情况

### 8.1 版本与构建

- `app-android/AndroidManifest.xml`：`package="com.phmagnet"`、`versionCode="41"`、`versionName="2.9.4"`。
- 最近构建：`app-android/_build.log` 末尾时间为 **2026-12-15 00:18**，签名校验通过（APK Signature Scheme v2/v3）。
- 最新安装包：`dist/magnet-query-v2.9.4.apk`（15,550,173 字节，12-15 00:18）；另有 `app-android/build/magnet-unsigned-signed.apk` 同大小。`dist/` 里还有 v2.8.2 / v2.9.0~2.9.3 历史包、`statuswall-v1.0/v1.1.apk`。
- **assets 比 APK 新**：`index.html` 12-20 20:46、`ui_version.txt` 12-20 20:52（`2026-12-20 20:52 · 视觉统一(一套字号/圆角/间距) / 243张横版拼图换DMM竖版海报 / 首页只显示有磁力+按收录时间`）、`magset.js/offline.js/seed_mags.json.gz` 12-20 20:52。
- 无 `package.json`/`build.gradle` 依赖清单可谈；构建走 `app-android/build.sh` + SDK `aapt2/d8/apksigner`（从 `_build.log` 签名段可见，未逐行读 `build.sh`）。

### 8.2 Git 状态

```
$ git -C D:/Software/netflav-tool status
fatal: not a git repository (or any of the parent directories): .git
$ ls -d D:/Software/netflav-tool/.git
No such file or directory
```

- **该项目不是 git 仓库**，没有 `.git`，无分支、无提交、无远端可报。
- 变更留痕靠同目录 `.bak.*` 备份文件（如 `index.html.bak.before-fresh-sort`、`index.html.bak.before-unify`、`index.html.bak.before-wide-cover`、`source_hub.py.bak.before-token`、`stateboard.py.bak.before-token` 等）与 `_build.log`。

### 8.3 文件清单（手机端）

| 文件 | 行数 / 大小 | 角色 |
|---|---|---|
| `app-android/src/com/phmagnet/MainActivity.java` | 838 行 | 唯一 Activity；WebView 宿主 + Java 桥 |
| `app-android/assets/index.html` | 7134 行 / 339 KB | 全部 DOM + 样式（约 1027 行）+ 内联应用脚本（约 5800 行） |
| `app-android/assets/app.js` | 545 行 / 22.7 KB | `NF`：站点/SUKEBEI 地址、列表解析、`__NEXT_DATA__` 解析、标题清洗、封面 URL、磁力行/镜像、官方源解析、`CATS` |
| `app-android/assets/store.js` | 326 行 / 12.3 KB | `STORE`：`nf_store_v1` LWW 合并、墓碑、收藏/备注/浏览、导入导出、Java 备份节流 |
| `app-android/assets/filter.js` | 693 行 / 31 KB | `FILTER`：本机池索引、归一、多条件 pass、facets、已存筛选、`fresh` 排序 |
| `app-android/assets/ltx_set.js` | 6 行（单行巨串）/ 7.9 KB | `window.__LTX`：629 个 LTX 番号 |
| `app-android/assets/magset.js` | 292 KB | `MAGSET`：脱机磁力库索引/数据（构建产物） |
| `app-android/assets/offline.js` | 11.5 MB | `window.__OFFLINE`：内置番号库（pool/fresh/cats） |
| `app-android/assets/seed_mags.json.gz` / `seed_ed2k.json.gz` | 11.6 MB / 361 KB | 首启解压到 `files/off/` 的磁力包/ed2k 包 |
| `app-android/assets/src_adapter.js` | 421 行 / 15.8 KB | **未被引用（死文件）** |
| `app-android/assets/ui_version.txt` | 1 行 | 热更新版本描述 |
| `hub/source_hub.py` | 1853 行 | 电脑端 8899：`/ui.json`、`/ui/*`、`/codes.json`、`/search.json`、`/magnet.json`、`/stats.json`、`/magnet-db.json`、`/offline.json`、`/full.json`、`/mags.json`、`/cover`、`/collections.json`（GET+POST）、`/apk`；`_auth_ok`：回环与 `100.64.0.0/10` 免 token，其它要 `?t=` 或 `X-Token` |
| `hub/stateboard.py` | 884 行 | 8901 状态墙/文件快传/协作裁判（**与 App 无关**，App 不访问 8901） |
| `hub/magnet.sqlite` | — | 权威库（`DATA_SCHEMA.md` 定义） |

### 8.4 组件关系（运行时）

```
Android APK
├─ MainActivity (Java)
│  ├─ WebView ← assets/index.html（或热更新 http://电脑:8899/ui/?v=N）
│  ├─ Bridge @JavascriptInterface（window.Android）
│  │   get/post（8s+20s / 8s+24s 超时）、setHub、copy、readClip、openMagnet、toast、
│  │   loadOffline、saveStore/loadStore、offPut/offGet/offStat/offDel、seedNow、
│  │   covGet/covSync/covStat/covClear、diag
│  ├─ files/off/{mags,ed2k}(+.seeded/.bak)
│  ├─ files/cov/*.jpg|webp|png|gif
│  ├─ files/store.json
│  └─ SharedPreferences "nf" → hub
└─ 前端（单页）
   ├─ offline.js (window.__OFFLINE)  ── 本机番号库（内置）
   ├─ app.js (NF)                    ── 站点/解析/清洗
   ├─ store.js (STORE)               ── 收藏/备注/历史
   ├─ filter.js (FILTER)             ── 索引/检索/分面
   ├─ ltx_set.js (window.__LTX)      ── LTX 番号集合
   ├─ magset.js (MAGSET) + seed 包   ── 脱机磁力库
   └─ index.html 内联脚本            ── 所有页面/浮层/事件
            │  HTTP (经 Java 桥或 fetch)
            ▼
电脑 8899 source_hub.py
   ├─ /ui.json /ui/*        热更新前端
   ├─ /search.json /magnet.json /full.json /offline.json /stats.json /cover
   ├─ /collections.json     收藏库双向同步（GET 读，POST 合并写回）
   └─ magnet.sqlite         权威库
```

### 8.5 技术栈

- Android 原生壳：Java（无 Kotlin、无第三方库，仅 android.* 与 org.json）、`minSdk/targetSdk` 未在本次读取（不知道）、`versionCode 41`。
- 前端：原生 ES5 风格 JavaScript（大量 `var`/`function`，少量 `async/await`、`Promise`、`fetch` 兜底），无框架、无构建、无 npm；CSS 全部内联在 `index.html` 的 `<style>`（约 1027 行），一套 CSS 变量（`--u-*` 等 12-20 统一过的字号/圆角/间距）。
- 存储：localStorage + Java 私有目录文件 + SharedPreferences。
- 电脑端：Python `http.server`（`ThreadingHTTPServer`）、sqlite；`source_hub.py` 可选 `--token`。
- 没有 TypeScript、没有自动化测试目录（`app-android/test_*.py`、`test_*.js` 是开发期验证脚本，非 CI 单测）。

### 8.6 未完成 / 遗留 / 已知问题清单

| 类别 | 项 | 说明 |
|---|---|---|
| 已废弃但仍在 | `p-set` 空壳 | 兼容 `go('set')`，实际改开抽屉 |
| 已废弃但仍在 | `p-list` 旧榜单 | 无入口，代码/样式/事件绑定仍在 |
| 已废弃但仍在 | `p-src` 内 `srcStatus/libRow/offRow/pickRow/pcRow` | 默认 hidden，无入口 |
| 未引用文件 | `assets/src_adapter.js` | 全项目无引用 |
| 旧常量文案 | `#dwVer`「v2.6.1」、脱机包「v2.6.1 以上」 | 与 2.9.4 不一致 |
| 重复代码 | `pcBase()` ×2 | 后者生效，前者死代码（**P3**） |
| 交互缺陷 | 选择模式跨页残留（**P1**）、单个/批量下结果残留（**P2**） | 截图 10/13/14 |
| 交互缺陷 | 分类列表返回跳回搜索而非分类首页（**P10**） | `__nfBack` |
| 状态语义 | dash「已连接」不探测（**P4**） | 只看 20s 冷却 |
| 信息架构 | 搜索页内仍挂「单个/批量」分段（**P15**）；首页两 tab 近似重复（**P7**）；同一内容两套详情（**P8**） | 见 §5 |
| 数据边界 | 题材(genres)恒 0（**P9**）；ed2k 分类卡依赖脱机包（**P12**） | 见 §5 |
| 发布不一致 | APK 12-15 vs assets 12-20（**P6**） | 需重打包或热更新才到手机 |
| 无法确认是否"故意" | 单个/批量/旧 feed 的保留、`p-src` 旧区保留 | 代码注释显示是历次重构留下的兼容层，但没有书面废弃说明 |

---

## 9. 未能确认的事项（不知道 / 未验证，不做推测）

1. **真机/模拟器实拍**：本轮无 Android 模拟器或真机，全部截图基于桌面 Chrome 390×844。真机 WebView（厂商 ROM 对 `file://` localStorage、`Android` 桥、剪贴板、Intent 的行为）下的实际渲染与差异**未验证**。
2. **热更新 + token 的实机行为**：`MainActivity.normalizeHub` 丢弃 `?t=` 后 `/ui.json` 无 token 请求、8899 对 Tailscale 网段免 token 这一组合是**读代码推断**；未用真机经 Tailscale 打开 `http://100.120.69.20:8899` 验证热更新成功/失败两条路径。
3. **`MainActivity` 的 `minSdkVersion/targetSdkVersion`、权限清单、横竖屏/键盘/刘海屏处理**：只确认了 `versionCode/versionName/package`，manifest 其余未逐行读。
4. **`source_hub.py` 内部实现细节**：`/search.json` 的查询/分面算法、`/magnet.json` 的缓存与 `magnet_search` 细节、`/cover` 的代理与缓存、`/full.json` 的构建与字段、`/collections.json` 的 `merge_collections` 冲突规则——只读到了路由、鉴权与调用边界，**未逐行核对**。
5. **`magset.js` / `offline.js` 的数据结构全貌**：只确认了 `window.__OFFLINE` 的顶层键（`at, site, n, cats, pool, fresh, __src`）与 `MAG` 的使用方式；`fresh` 的内部结构与 `MAGSET` 的索引格式未完整展开。
6. **旧函数是否真的完全不可达**：`renderFeed / openSrc / refreshFeed / loadList / renderGrid / openFromList / renderEmptyItem` 等静态上没有调用入口（除 `go('list')`），但没有做运行时全量覆盖测试；`p-src` 的 5 个 hidden 容器是否有其它 JS 会去掉 `hidden`，未逐一穷举调用链。
7. **`runOne / runMany` 在线解析在真实网络下的表现**（netflav 页面结构变更、sukebei 镜像可用性、代理环境、超时率）——本轮没有真的发起在线查询。
8. **`app.js` 中 `OFFICIAL` 九厂牌的解析函数是否仍被页面使用**（`parseOfficial/normOfficialCode/officialUrl`）：只通读了文件，未追调用点。
9. **无障碍/字号/对比度/性能（首屏时间、11.5MB offline.js 解析耗时、内存）**：未测。
10. **`dist/` 里的旧 APK 与当前 assets 的差异清单**：只对比了时间戳与版本号，未反编译 APK 逐文件比对。
11. **`docs/` 之外的其它文档/看板里对 App 的约定**：未读（只读了 `hub/DATA_SCHEMA.md` 开头与 `docs/README-文档说明.md` 未读）。
12. **题述「A-H 八个流程」的具体名单**：本轮按代码实际能走的 8 条主链路命名（启动/磁力/搜索/单个批量/分类/榜单/我的/抽屉）；若原分析想要的是另外 8 条，请以原清单为准。

---

## 10. 审计边界声明

- **未修改**：`app-android/`、`hub/`、`html/` 下任何源码、样式、配置、数据库与运行中的服务；**未启停** 8899/8901 或任何进程；**未安装**任何依赖。
- **新增文件仅**：本报告 `docs/CURRENT_APP_PAGE_STRUCTURE_AUDIT.md`、`docs/audit_shots/*.png`（截图 17 张）；截图脚本放在会话工作区 `C:/Users/pc/WorkBuddy/2026-12-12-22-36-22/tmp_audit_shots*.py`，未写入项目目录。
- **Git**：项目不是 git 仓库，本轮也未初始化、未提交；工作区保持原样（除上述新增的 docs 文件）。
