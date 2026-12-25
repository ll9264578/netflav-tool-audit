# DATA_SCHEMA.md —— 数据字典与口径约定

> 目的：同一件事在所有地方**只有一个名字、一个含义、一个出处**。
> 由来：2026-12-13 凌晨发现同一个概念在不同接口有 3～4 个名字，
> 最刺眼的是 `codes` 在三个接口里有三种含义，`count` 有三种含义。
> 结果是"首页说 919、手机说 26912、索引说 28259"，看着像"没同步"。

---

## 一、三层结构（先搞清楚谁是谁）

| 层 | 是什么 | 在哪 | 是否权威 |
|---|---|---|---|
| **权威库** | 磁力与清单的唯一事实来源 | `hub/magnet.sqlite`（A 机） | ✅ 是 |
| **派生快照** | 从权威库算出来、给客户端拉的文件 | `/full.json`、`/mags.json`、`/offline.json` | ❌ 只读派生 |
| **单一数字出口** | 所有"总量"数字的唯一出处 | `/stats.json` | ✅ 唯一 |
| **客户端缓存** | 手机私有目录里的副本 | App `pcpool` / `mag` / `cov` | ❌ 副本 |

**硬规矩：任何界面、脚本、App 要显示"总量"，只能读 `/stats.json`，不许自己再数一遍。**

---

## 二、规范字段（新代码一律用这套名字）

### 番号（work）
| 字段 | 含义 | 格式 | 例 |
|---|---|---|---|
| `code` | 规范键：大写、无横杠、无空格 | `^[A-Z0-9]+$` | `ABF378` |
| `code_disp` | 展示用番号：字母与数字间断横杠 | 字符串 | `ABF-378` |
| `title` | 标题 | 字符串，≤120 字 | `[FHDC]三佳詩…` |
| `cover` | 封面 URL | http(s) URL 或空 | `https://pics.dmm.co.jp/…` |
| `date` | 发售日 | `YYYY-MM-DD` | `2026-09-22` |
| `studio` | 厂牌（旧称 site / dk） | 字符串 | `MOODYZ` |
| `series` | 系列（与 studio 分开，不再混用） | 字符串或空 | `縛り…` |
| `actors` | 演员 | 字符串数组 | `["三佳詩"]` |
| `genres` | 题材 | 字符串数组 | `["単体作品"]` |
| `flags` | 分类标记 | 对象 `{censored,uncensored,sub,hot}` 布尔 | `{"censored":true}` |

### 磁力（magnet item）
| 字段 | 含义 | 格式 | 例 |
|---|---|---|---|
| `infohash` | BT infohash（小写十六进制） | `^[0-9a-f]{32,40}$` | `f8ecd604…` |
| `title` | 种子标题（含压制组/画质） | 字符串 | `[FHDC][UN]ABF-379…` |
| `size_mb` | 大小，**整数 MB** | int | `2150` |
| `seeders` | 做种数 | int | `0` |
| `posted_at` | 发布日 | `YYYY-MM-DD HH:MM` | `2026-09-22 01:50` |

> 旧的 `mb`（整数）与 `size`（人类可读 `"2.1 GiB"`）并存，**统一以 `size_mb` 为准**，
> `size` 只用于展示，不再参与计算。

### 总量指标（只准出现在 /stats.json）
| 字段 | 含义 | 目前值 |
|---|---|---|
| `works_total` | **能搜到**的作品数（索引去重后） | 28,259 |
| `works_in_crawl_list` | 爬虫**待查队列**长度（≠ 可搜数） | 25,027 |
| `works_queried` | 已查过磁力的番号数 | 7,75x |
| `works_with_magnets` | 其中**确实有磁力**的番号数 | 6,69x |
| `magnet_count` | **磁力条目总数**（不是番号数！） | 25,6xx |
| `works_miss` / `works_err` | 明确无种 / 查询失败 | — |
| `works_pending` | 队列里还没查的 | = 队列 − 已查 |
| `covers_cached` | 电脑端已缓存封面张数 | 2,875 |

---

## 三、别名对照（旧名字 → 规范名，过渡期并存）

| 旧名 | 出现在 | 真实含义 | 规范名 |
|---|---|---|---|
| `count` | `/codes.json` | 本次抓取条目数 | `items_count`（新增） |
| `count` | `/full.json` | 可搜番号数 | `works_total` |
| `count` | `/magnet.json` | **这一个番号**有几条磁力 | `magnet_count` |
| `codes` | `/magnet-db.json` 顶层 | 已查番号数（⚠️ 易误读） | `works_queried` |
| `codes` | `/magnet-db.json` 的 `stats.codes` | 队列长度 | `works_in_crawl_list` |
| `codes` | `/mags.json` | 有磁力番号数 | `works_with_magnets` |
| `n` | `/mags.json`、DB 列 | 磁力条数 | `magnet_count` |
| `magnets` | `/magnet-db.json` | 磁力条数 | `magnet_count` |
| `hit` | `MS.stats()` | 有磁力番号数 | `works_with_magnets` |
| `queried` | `MS.stats()` | 已查番号数 | `works_queried` |
| `site` / `dk` | 各处 | 厂牌 | `studio` |
| `mb` | 磁力条目 | 整数 MB | `size_mb` |
| `at` / `updatedAt` / `ts` / `ver` | 各处 | 时间（字符串/epoch/mtime 混用） | `updated_at`（epoch）+ `updated_at_text` |

> 过渡策略：**旧字段一律保留**，新字段并行输出。老客户端（现役 APK）不受影响；
> 等 App 全部改完再统一删旧名。

---

## 四、必须成立的三个不变量（自检脚本盯的就是这三条）

1. **数字同源**：`/stats.json`、`/full.json`、`/mags.json`、`/magnet-db.json` 里
   同一个指标必须是同一个数。
2. **有磁力 ⟹ 可搜**：磁力库里 `status='ok'` 的番号，必须出现在可搜库（`/full.json`）里。
   否则出现"脱机磁力里明明有、搜这个番号却是空"。
3. **库与端点一致**：端点报的数必须等于直接查 SQLite 算出来的数（防止缓存过期骗人）。

跑法：

```bash
python check_consistency.py                       # 本机
python check_consistency.py --base http://100.120.69.20:8899
```

退出码 0 = 全一致；1 = 有不一致（会打印差异项）。

---

## 五、新增指标的正确姿势

1. 先在 `source_hub.stats_snapshot()` 里加字段（并写注释说明口径）；
2. 再把用到它的界面改成读 `/stats.json`；
3. 跑一遍 `check_consistency.py`；
4. 别在别处 `len(...)` 现算一个数字丢给前端。

---

## 六、检索条件里的两个资源开关（2026-12-13 新增）

`/search.json` 多了两个布尔参数，与其它条件 AND 叠加：

| 参数 | 含义 | 判定依据 | 不变量 |
|---|---|---|---|
| `mag=1` | 只返回**有磁力**的作品 | 番号 ∈ 磁力库 `status='ok' AND n>0`（`mag_code_set()`，60 秒缓存） | `total` 必须等于 `/stats.json` 的 `works_with_magnets`（无其它条件时） |
| `cov=1` | 只返回**有封面地址**的作品 | 条目 `cover` 非空 | 不等于"已下载到手机"（那是 `covers_cached`） |

客户端 `index.html` 的 `condQuery()` 负责拼这两个参数；`filter.js` 用 `setMagSet()`
注入同一份集合做离线筛选，键一律经 `norm_code()` 归一（`MUKC019` → `MUKC19`）。

**口径警示**：「有磁力」的意思是"这台手机的脱机磁力库里已经有链，离线点开就能用"，
**不是**"sukebei 上有种子"。没爬到的番号通常两个意思都成立，别混着说。
