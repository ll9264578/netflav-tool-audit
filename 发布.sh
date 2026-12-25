#!/bin/bash
# 一键发布：编译 APK → 本地归档（dist/ + 根目录中文名）→ 传百度网盘
#
# 用法：  ./发布.sh 2.5.0 热更新
#   第 2 个参数是版本后缀（可省），只影响中文文件名
#
# 为什么要有这个脚本：以前每次改前端都是「手动改版本号→手动编译→手动复制→
# 手动开网盘上传」，一步忘了就出现"包里还是老界面"。现在一条命令全做完，
# 并且本地 dist/ 留全量历史，网盘同名覆盖也好办。
set -e
VER="$1"
TAG="${2:-}"
if [ -z "$VER" ]; then
  echo "用法: ./发布.sh <版本号> [后缀]   例: ./发布.sh 2.5.1 修搜索"
  exit 1
fi

APP="/d/Software/netflav-tool/app-android"
ROOT="/d/Software/netflav-tool"
unset HTTP_PROXY HTTPS_PROXY http_proxy https_proxy

# 1. 版本号写进 Manifest（versionCode 自动 +1）
cd "$APP"
python - "$VER" <<'PY'
import re, sys
ver = sys.argv[1]
p = "AndroidManifest.xml"
s = open(p, encoding="utf-8").read()
old = int(re.search(r'versionCode="(\d+)"', s).group(1))
s = re.sub(r'versionCode="\d+"', 'versionCode="%d"' % (old + 1), s)
s = re.sub(r'versionName="[^"]*"', 'versionName="%s"' % ver, s)
open(p, "w", encoding="utf-8").write(s)
print("  版本 → vc%d / vn%s" % (old + 1, ver))
PY

# 2. 前端语法自检（拦掉低级错误，省得装到手机上才发现白屏）
node t_syntax.js >/dev/null || { echo "❌ 前端语法没过，已中止"; exit 1; }

# 3. 编译
./build.sh > _build.log 2>&1 || { echo "❌ 编译失败，看 $APP/_build.log"; exit 1; }
APK="$APP/build/magnet-unsigned-signed.apk"
[ -f "$APK" ] || { echo "❌ 没产出 APK"; exit 1; }

# 4. 本地归档：dist 用纯英文名（网盘/命令行都省事），根目录留中文名给人看
mkdir -p "$ROOT/dist"
cp "$APK" "$ROOT/dist/magnet-query-v$VER.apk"
CN="$ROOT/磁力查询-v$VER${TAG:+-$TAG}.apk"
cp "$APK" "$CN"
echo "  本地 dist/magnet-query-v$VER.apk"
echo "  本地 $(basename "$CN")"

# 5. 传百度网盘（同名会覆盖，bdpan 默认行为）
if command -v bdpan >/dev/null 2>&1 && bdpan whoami >/dev/null 2>&1; then
  echo "  上传中 …"
  OUT=$(bdpan upload "$ROOT/dist/magnet-query-v$VER.apk" "magnet-query-v$VER.apk" --json 2>&1)
  OK=$(printf '%s' "$OUT" | python -c "import sys,json;d=json.load(sys.stdin);print(d.get('data',{}).get('saved_path','') if d.get('code')==0 else '')" 2>/dev/null)
  if [ -n "$OK" ]; then
    echo "  网盘：$OK"
  else
    echo "  ⚠️ 网盘上传没成功，原始返回："
    printf '%s\n' "$OUT" | head -5
  fi
else
  echo "  ⚠️ bdpan 没装或没登录，跳过网盘"
fi

ls -l "$APK"
echo "✅ 完成 v$VER"
