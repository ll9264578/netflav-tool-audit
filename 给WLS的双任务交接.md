# 给 WLS 的双任务协作交接（2026-12-20）

本机（`DESKTOP-P70MDIE` / 100.120.69.20）已经把采集拆成两个独立任务，都接进状态墙协作层。
请在你那台（`wls-computer` / 100.111.227.107）照下面做。**任务名必须逐字一致**，差一个字两边就各记一套＝白干。

---

## 0. 先决条件

1. 状态墙开着：`http://100.120.69.20:8901/`，`/work/stats` 返回 JSON（不是 HTML）。
2. 你那边的 hub 目录是 `D:\Software\netflav-tool\hub`，已有 `coord.py` / `source_hub.py` / `bt4g_crawl.py` / Python 3.11。
3. 代理在 `127.0.0.1:7897`（BT4G / sukebei 走它）。会话里若注入了坏 `HTTP_PROXY`，跑脚本前清掉：
   ```
   unset HTTP_PROXY HTTPS_PROXY http_proxy https_proxy
   ```

---

## 1. 下载两个新脚本（从状态墙，不用我打包）

在你那边的 `hub` 目录下执行（PowerShell 用 `Invoke-WebRequest`，bash 用 `curl`）：

```
# bash
curl -s --noproxy '*' -o code_harvest.py   "http://100.120.69.20:8901/f?k=d30756be0028"
curl -s --noproxy '*' -o magnet_harvest.py "http://100.120.69.20:8901/f?k=1049459188b1"

# PowerShell
Invoke-WebRequest "http://100.120.69.20:8901/f?k=d30756be0028" -OutFile code_harvest.py
Invoke-WebRequest "http://100.120.69.20:8901/f?k=1049459188b1" -OutFile magnet_harvest.py
```

下载后各 dr 一眼开头注释确认是 `任务 A：采集番号` / `任务 B：去磁力站取数`，别下错。
`py -3.11 -m py_compile code_harvest.py magnet_harvest.py` 无报错即可。

---

## 2. 两个任务的分工（别搞混）

| 任务名（逐字） | 干什么 | 领活单位 | 结果去哪 |
|---|---|---|---|
| `code-harvest` | 只找「有什么片子」，不碰磁力 | 源×页（`nf:hot:p1` / `off:S1` / `ltx:all`） | 番号清单文件 + 收件箱镜像 |
| `magnet-harvest` | 只找「哪能下」，不碰番号池 | 番号本身 | 磁力账本（跟老 `bt4g-magnet` 同一份） |

两个任务的账本在状态墙上是分开的，进度条各看各的。
**`code-harvest` 产出的番号清单不会自动进磁力队列**——那是下一步人工合并的事，你不用管。

---

## 3. 任务 A：采集番号 `code-harvest`

先验证（不联网的 ltx 单位，30 秒内出结果）：
```
py -3.11 -u code_harvest.py --limit 1
```
正常会看到 `ltx:all 8432 个番号`，并提示清单已推收件箱。

正式跑（抓 netflav 4 分类 + 8 题材 + 9 厂牌官网 + ltx）：
```
py -3.11 -u code_harvest.py --pages 3 --proxy http://127.0.0.1:7897
```

导出本机清单（两台合并去重）：
```
py -3.11 -u code_harvest.py --export
```
产物：`_harvest_codes.json`（番号数组）+ `_harvest_items.jsonl`（含标题/封面/日期的元数据）。
集成本机已经跑过一次 ltx:all，你跑的时候 **ltx 会被协作层跳过**（同一单位只做一次），这是对的。

---

## 4. 任务 B：磁力取数 `magnet-harvest`

先看队列（不爬，只打印）：
```
py -3.11 -u magnet_harvest.py --dry
```

小批量验证（5 个番号）：
```
py -3.11 -u magnet_harvest.py --limit 5 --gap 6 --proxy http://127.0.0.1:7897
```

正式跑：
```
py -3.11 -u magnet_harvest.py --gap 6 --proxy http://127.0.0.1:7897
```

收尾导出（把两台账本合并成磁力资产）：
```
py -3.11 -u magnet_harvest.py --export
```

队列文件是 `bt4g_codes.json`（4175 个番号，本机已有）。两个任务分开后，
你我只查自己 claim 到的番号；同一个番号不管谁查、查了几个站，都只记一次结果。

---

## 5. 铁律（踩过坑的，别破）

1. **网络失败不能记成 miss**：脚本已经处理好了——失败自动 `release` 把活还回去，下次重来。
   你要是手动改脚本，别把连接超时写成 miss；miss 表示「确认没种子」，两者天差地别。
2. **连续 6 次网络失败自动停**：脚本内置，别去掉。停了说明代理挂了，修代理重跑即可，
   那些番号没有被标成无结果，不会丢。
3. **任务名逐字一致**：`code-harvest` 和 `magnet-harvest`，跟上面表格一字不差。
4. **跑完必须 export**：`magnet-harvest --export` 会把你的结果并进共享资产，我不手动拉。
5. **别同时跑两个爬虫抢同一批**：脚本里 claim 会挡住，但如果你另外还开着老的 `bt4g_crawl.py`，
   它用的是 `bt4g-magnet` 这个**旧任务名**，跟新的 `magnet-harvest` 不共享去重——**会把同一批番号重查一遍**。
   开新任务前请把老的 bt4g_crawl.py 停掉。

---

## 6. 状态与进度自查

```
py -3.11 -u coord.py stats
```
会列出两台机器、两个任务各做了多少、命中多少。
也能在 `http://100.120.69.20:8901/dash/index.html` 看到进度卡（按 host 分开）。

---

## 7. 我这边的状态（你不用重复做）

- `code-harvest`：本机已跑完 `ltx:all`，8432 个番号已推收件箱并导出。
  你跑的时候 ltx 会被跳过；你只需跑 netflav / 官网那些需要抓取的单位。
- `magnet-harvest`：本机做了 claim/release/失败判定的全链路验证，**没有真爬**（本机代理没起）。
  正式爬取还没开始，等两边脚本都就位再一起开。
- 主库当前 217031 条磁力 / 29527 个番号，一切正常。

有疑问先跑 `--dry` 和 `--limit 5`，别一上来全量。
