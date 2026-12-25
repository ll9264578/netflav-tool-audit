# -*- coding: utf-8 -*-
"""生成给第二台电脑用的自解压升级包（单个 .py，双击即用）

为什么搞成一个文件：
  跨机只有状态墙 /upload 这条单向下发通道，没有远程执行。
  发 4 个 py + 1 个 bat + 1 个说明 = 对方要在收件箱里挑文件、对着 bat 反复确认；
  而 .bat 里写中文会乱码、写 %% 转义又容易错。
  合成一个 py：资料内嵌 base64，双击（或 python b_upgrade.py）一步到位，
  备份、覆盖、重启、自检全在里面，出错会停在原地并留日志。

用法（在 A 上）：
  python _build_b_upgrade.py            # 产出 _out/b_upgrade.py
"""
import base64
import os
import time
import zipfile
import io

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "_out")

# 只带这 4 个。多带一个都算风险：B 上的其他脚本可能有各自的改动，别顺手覆盖。
FILES = ["source_hub.py", "crawl_bycode.py", "offline_io.py", "stateboard.py"]

TEMPLATE = r'''# -*- coding: utf-8 -*-
"""第二台电脑升级包 —— 双击运行（或 python b_upgrade.py）

做四件事：
  1. 把 D:\\Software\\netflav-tool\\hub 下的 4 个脚本备份到 bak_upgrade_<时间>
  2. 覆盖成新版本（磁力搜索命中即止 + 冷却不再吞番号 + 状态墙过滤已死卡片）
  3. 重启 状态墙 / hub / B片爬虫 三个服务（其余进程不动）
  4. 自检：两个端口通不通、爬虫有没有接着跑

断点续爬，重启不丢进度（_bycode_progress_B.json 一直在）。
日志落在同目录 b_upgrade_<时间>.log，出问题把日志发回来。
"""
import base64
import os
import subprocess
import sys
import time

PAYLOAD = %(payload)s

HUB = r"D:\Software\netflav-tool\hub"
LOG = []


def say(msg):
    print(msg, flush=True)
    LOG.append("%s  %s" % (time.strftime("%H:%M:%S"), msg))


def write_log():
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "b_upgrade_%s.log" % time.strftime("%Y%m%d-%H%M%S"))
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join(LOG))
        print("日志：" + p, flush=True)
    except Exception:
        pass


def kill_services():
    """只杀三个服务的 python，别碰节点守护和其它任务"""
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
          "Where-Object { $_.CommandLine -match "
          "'source_hub\\.py|crawl_bycode\\.py|stateboard\\.py' } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)


def start(name, args, logname):
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    lf = open(os.path.join(HUB, logname), "a", encoding="utf-8", errors="replace")
    subprocess.Popen(args, cwd=HUB, stdout=lf, stderr=subprocess.STDOUT,
                     creationflags=flags, close_fds=True)
    say("  启动 %s" % name)


def probe(url, tries=12, wait=2):
    import urllib.request
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(tries):
        try:
            with op.open(url, timeout=3) as r:
                return r.read(400).decode("utf-8", "replace")
        except Exception:
            time.sleep(wait)
    return ""


def main():
    say("=" * 56)
    say("第二台升级：磁力搜索提速 + 停掉已死的全站爬卡片")
    if not os.path.isdir(HUB):
        say("!! 找不到 %s，本脚本必须放在能访问该路径的机器上" % HUB)
        return 2

    bak = os.path.join(HUB, "bak_upgrade_" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(bak, exist_ok=True)
    say("1) 备份到 %s" % bak)
    for name in PAYLOAD:
        src = os.path.join(HUB, name)
        if os.path.exists(src):
            with open(src, "rb") as f:
                data = f.read()
            with open(os.path.join(bak, name), "wb") as f:
                f.write(data)
            say("   %s  %.1f KB" % (name, len(data) / 1024.0))
        else:
            say("   %s  原本没有（新文件）" % name)

    say("2) 覆盖新版本")
    changed = 0
    for name, b64 in PAYLOAD.items():
        data = base64.b64decode(b64)
        dst = os.path.join(HUB, name)
        old = b""
        if os.path.exists(dst):
            with open(dst, "rb") as f:
                old = f.read()
        if old == data:
            say("   %s  已是最新，跳过" % name)
            continue
        with open(dst, "wb") as f:
            f.write(data)
        changed += 1
        say("   %s  已更新（%.1f KB）" % (name, len(data) / 1024.0))
    if not changed:
        say("   全是最新，只做重启")

    say("3) 重启服务（状态墙 / hub / B片爬虫；节点守护不动）")
    kill_services()
    py = sys.executable
    start("状态墙", [py, "-u", "stateboard.py"], "_stateboard_upgrade.log")
    start("hub", [py, "-u", "runbg.py", "hub数据服务", "--hb", "300", "--",
                  py, "-u", "source_hub.py", "--port", "8899", "--pages", "6",
                  "--interval", "180"], "_hub_upgrade.log")
    start("B片爬虫", [py, "-u", "runbg.py", "磁力按番号搜索-B", "--hb", "300", "--",
                   py, "-u", "crawl_bycode.py", "--shard", "B", "--shards", "2",
                   "--sleep", "0.4"], "_crawlB_upgrade.log")

    say("4) 自检")
    time.sleep(6)
    a = probe("http://127.0.0.1:8901/api")
    say("   状态墙 8901：%s" % ("通" if a else "还没起，看看 _stateboard_upgrade.log"))
    b = probe("http://127.0.0.1:8899/stats.json")
    say("   hub 8899   ：%s" % ("通 " + b[:120] if b else "还没起（首次刷新要一会儿，看 _hub_upgrade.log）"))
    time.sleep(10)
    p = os.path.join(HUB, "_bycode_progress_B.json")
    if os.path.exists(p):
        age = time.time() - os.path.getmtime(p)
        say("   B片爬虫    ：%s（进度文件 %.0f 秒前还在写）"
            % ("在跑" if age < 300 else "没在写，看 _crawlB_upgrade.log", age))
    say("=" * 56)
    say("完成。状态墙上的『磁力全站爬取 第0/39962页』那张卡会自己消失。")
    return 0


if __name__ == "__main__":
    try:
        rc = main()
    except Exception as e:
        say("!! 出错：%r" % (e,))
        rc = 1
    write_log()
    try:
        input("\n按回车关闭窗口 …")
    except Exception:
        pass
    sys.exit(rc)
'''


def main():
    payload = {}
    for name in FILES:
        p = os.path.join(HERE, name)
        with open(p, "rb") as f:
            payload[name] = base64.b64encode(f.read()).decode("ascii")
        print("  打包 %-18s %7.1f KB" % (name, os.path.getsize(p) / 1024.0))
    # 不能用 % 格式化：模板里到处是 %s / %.1f（那是给生成的脚本运行时用的），
    # 会抢参数。直接做字面替换最稳。
    body = TEMPLATE.replace("%(payload)s", repr(payload))
    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, "b_upgrade.py")
    with open(out, "w", encoding="utf-8") as f:
        f.write(body)
    print("→ %s  %.1f KB" % (out, os.path.getsize(out) / 1024.0))
    # 语法自检：生成的脚本必须能编译，否则发过去双击就是一闪而过
    import py_compile
    py_compile.compile(out, doraise=True)
    print("   语法自检通过")


if __name__ == "__main__":
    main()
