# -*- coding: utf-8 -*-
"""通用后台任务包装器：任何命令/脚本套一层，手机状态墙自动收到开始/心跳/结束状态。

用法：
    python hub/runbg.py "任务名" -- python -u script.py 参数1 参数2
    python hub/runbg.py "备份" -- D:\\path\\to\\备份.bat
    python hub/runbg.py "对账" --shell -- "python D:\\work\\duizhang.py --day=今天"

参数：
    --hb 秒     心跳间隔，默认 120 秒；0 = 不发心跳
    --tail 行   结束时附带输出尾部行数，默认 10
    --shell     用 cmd.exe /c 执行（适合一整串命令或管道）

设计原则：
    - 推送失败静默，绝不影响被包装的任务
    - 子进程输出原样透传，同时留尾用于失败告警
    - 这是 AI 以后启动后台任务的标准入口，不需要每个脚本自己写 push
"""
import collections
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from push import report, done, fail  # noqa: E402


def short(s, n=180):
    s = str(s)
    return s if len(s) <= n else s[:n - 1] + "…"


def fmt_dur(sec):
    sec = int(sec)
    if sec < 60:
        return "%d 秒" % sec
    if sec < 3600:
        return "%d 分 %d 秒" % (sec // 60, sec % 60)
    return "%d 小时 %d 分" % (sec // 3600, (sec % 3600) // 60)


def build_cmd(cmd, use_shell):
    if not cmd:
        raise ValueError("没有要执行的命令")
    if use_shell:
        parts = []
        for c in cmd:
            parts.append('"%s"' % c if (" " in c and not c.startswith('"')) else c)
        return ["cmd.exe", "/c", " ".join(parts)]
    if os.name == "nt" and cmd[0].lower().endswith((".bat", ".cmd")):
        return ["cmd.exe", "/c"] + list(cmd)
    return list(cmd)


def parse_args(argv):
    """手工解析：只吃任务名后面的已知选项，其余全部当命令，避免 argparse 的 REMAINDER 吞选项。"""
    if not argv:
        raise ValueError("用法: python runbg.py 任务名 [--hb 秒] [--tail 行] [--shell] -- 命令")
    task = argv[0]
    sep = argv.index("--") if "--" in argv else len(argv)
    opt = argv[1:sep]
    cmd = argv[sep + 1:] if sep < len(argv) else []
    hb, tail, shell = 120, 10, False
    i = 0
    while i < len(opt):
        tok = opt[i]
        if tok in ("-h", "--help"):
            raise ValueError(__doc__)
        if tok == "--shell":
            shell = True
            i += 1
        elif tok in ("--hb", "--tail"):
            if i + 1 >= len(opt):
                raise ValueError("缺参数值: " + tok)
            val = int(opt[i + 1])
            if tok == "--hb":
                hb = val
            else:
                tail = val
            i += 2
        elif tok.startswith("--hb="):
            hb = int(tok.split("=", 1)[1])
            i += 1
        elif tok.startswith("--tail="):
            tail = int(tok.split("=", 1)[1])
            i += 1
        else:
            # 没写 -- 的简写形式：从这里开始全是命令
            cmd = opt[i:] + cmd
            break
    if not cmd and sep == len(argv) and len(opt) > 0:
        cmd = []
    return task, hb, tail, shell, cmd


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    task, hb, tail, shell, cmd = parse_args(argv)
    cmd = build_cmd(cmd, shell)
    cmdline = " ".join(cmd)

    t0 = time.time()
    buf = collections.deque(maxlen=max(50, tail * 5))

    def tail_text():
        lines = [x.strip() for x in buf if x.strip()]
        return short(" | ".join(lines[-tail:]), 260)

    ok = report(task, pct=0, note="启动 · " + short(cmdline))
    print("[状态墙] " + ("启动状态已推送" if ok else "推送不可用（不影响任务）"),
          file=sys.stderr, flush=True)

    try:
        p = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except Exception as e:
        fail(task, "启动失败: " + short(e))
        raise

    last_hb = time.time()
    rc = None
    try:
        for line in p.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            buf.append(line)
            now = time.time()
            if hb > 0 and now - last_hb >= hb:
                last_hb = now
                report(task, note="运行中 %s · %s" % (fmt_dur(now - t0), tail_text()))
        rc = p.wait()
    except KeyboardInterrupt:
        p.terminate()
        try:
            p.wait(timeout=5)
        except Exception:
            p.kill()
        rc = 130
        fail(task, "手动中断 · 用时 %s · %s" % (fmt_dur(time.time() - t0), tail_text()))
        return rc
    except Exception as e:
        try:
            p.terminate()
        except Exception:
            pass
        fail(task, "包装器异常: " + short(e))
        raise

    dur = fmt_dur(time.time() - t0)
    if rc == 0:
        done(task, "完成 · 用时 %s · %s" % (dur, tail_text()))
    else:
        fail(task, "退出码 %s · 用时 %s · %s" % (rc, dur, tail_text()))
    return rc


if __name__ == "__main__":
    sys.exit(main())
