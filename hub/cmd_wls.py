# -*- coding: utf-8 -*-
"""给不关机那台（wls / 办公电脑）下发一条命令，等它回执。

它那台只开了 135/139/445（SMB 拒绝访问）和 8901（只能存文件不能执行），
所以命令不是"推"过去的，是它自己的 wls_agent.ps1 每 20 秒来状态墙上取
一张名为 CMD-wls 的卡。装过一次就永久生效，以后不用再碰那台机器。

用法：
    python cmd_wls.py "run:dir D:\\Software\\netflav-tool"
    python cmd_wls.py "ps:powershell -File run_bt4g.ps1 -Board http://100.120.69.20:8901"
    python cmd_wls.py --show            # 只看最近回执，不发命令
    python cmd_wls.py --wait 120 "run:hostname"

前缀：
    run:  cmd /c 执行
    ps:   powershell -Command 执行
同一串命令只执行一次（agent 侧按 md5 去重）。
"""
import json
import sys
import time
import urllib.request

BOARD = "http://100.120.69.20:8901"
CARD = "CMD-wls"
_OP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _push(task, typ, note):
    body = json.dumps({"task": task, "type": typ, "note": note}, ensure_ascii=False)
    req = urllib.request.Request(
        BOARD + "/push", data=body.encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"})
    return json.loads(_OP.open(req, timeout=8).read().decode("utf-8"))


def _tasks():
    d = json.loads(_OP.open(BOARD + "/api?_=%d" % time.time(), timeout=8).read().decode("utf-8"))
    return d.get("board", {}).get("tasks", {})


def show(last=3):
    got = [(k, v) for k, v in _tasks().items() if k.startswith("CMD-wls")]
    for k, v in got:
        print("卡:", k)
        print("  指令:", str(v.get("note") or v.get("text"))[:160])
        print("  时间:", v.get("time"), "| host:", v.get("host"))
    return got


def main():
    args = [a for a in sys.argv[1:]]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if args[0] in ("--show", "show"):
        show()
        return 0

    wait = 60
    if args[0] == "--wait":
        wait = int(args[1])
        args = args[2:]
    cmd = " ".join(args).strip()
    if not cmd:
        print("空命令")
        return 1

    print("发指令:", cmd)
    print(_push(CARD, "text", cmd))

    import hashlib
    key = "CMD-wls-->" + hashlib.md5(cmd.strip().encode("utf-8")).hexdigest()[:12]
    t0 = time.time()
    while time.time() - t0 < wait:
        time.sleep(4)
        now = _tasks()
        if key in now:
            print("回执 [%s] %s" % (key, str(now[key].get("note") or "")[:300]))
            return 0
    print("等了 %ds 没看到回执：那台的 agent 可能没装 / 没在跑 / 报错。" % wait)
    print("排查：python cmd_wls.py --show 看指令卡在不在（在 = 没取走；有 CMD-wls--> 开头的卡 = 已执行）")
    return 2


if __name__ == "__main__":
    sys.exit(main())
