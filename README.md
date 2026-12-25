# 磁力查询 App — 页面结构只读审计与源码归档

本仓库用于归档手机端「磁力查询」App 的真实页面结构审计结果、界面实拍截图与脱敏后的项目源码，供独立分析与评审。

## 主要入口

- **审计报告（661 行）**：[docs/CURRENT_APP_PAGE_STRUCTURE_AUDIT.md](docs/CURRENT_APP_PAGE_STRUCTURE_AUDIT.md)
  - 原始文本：https://raw.githubusercontent.com/ll9264578/netflav-tool-audit/main/docs/CURRENT_APP_PAGE_STRUCTURE_AUDIT.md
- **界面实拍截图（17 张）**：[docs/audit_shots/](docs/audit_shots/)
- **手机端源码**：`app-android/`（AndroidManifest.xml、MainActivity.java、assets/ 下 HTML/JS）
- **电脑端服务源码**：`hub/*.py`、`hub/DATA_SCHEMA.md`、`dash/`
- **构建与根目录脚本**：`make_builtin.py`、`发布.sh` 等

## 目录结构

```
docs/
  CURRENT_APP_PAGE_STRUCTURE_AUDIT.md   完整页面树、逐页明细、跳转图、8 条关键流程、问题清单、工程真实情况、未确认项
  audit_shots/01-home.png ... 17-mine-hist.png   17 张 390x844 实拍界面图（无头浏览器加载本地 assets 渲染）
app-android/
  AndroidManifest.xml                   versionCode=41 / versionName=2.9.4
  src/com/phmagnet/MainActivity.java    单 Activity WebView 与 Android.* JS 桥
  assets/                               index.html / app.js / filter.js / store.js / magset.js / ltx_set.js / src_adapter.js / ui_version.txt
hub/                                    8899 source_hub.py、8901 stateboard.py、协作层 coord.py、采集与构建脚本
dash/                                   状态墙前端
```

## 审计口径与说明

- 本轮审计为**只读检查**，未修改任何项目代码、数据库、配置或样式，未启停服务。
- 截图由桌面 Chrome 390×844 加载本地 assets 渲染，无 Android 原生桥，因此与真机运行存在环境差异（详见报告第 9 节「未能确认的事项」）。
- 项目原本不是 Git 仓库，本仓库为首次归档。

## 脱敏与排除范围

为保证公开仓库安全，以下内容**未上传**：

- `hub/_token.txt`（8901/8899 的鉴权口令）及所有 `*.keystore` 签名文件
- `hub/magnet.sqlite*`、`hub/_mags_tmp.json`、`hub/_coord_mags.json`、11MB 级 `offline.js` / `seed_*.json.gz` 等数据与快照
- 所有 `.apk` 构建产物、`build/`、`dist/`、`_tmp/`、`_push/`、`out_*/`、`hub/covers/`、`hub/_stateboard_*`、日志与 `.bak.*` 备份

报告中出现的 `100.120.69.20:8899` 为 Tailscale 内网地址，非公网地址；相关服务已启用 token 鉴权。
