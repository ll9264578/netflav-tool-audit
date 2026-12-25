# -*- coding: utf-8 -*-
r"""代理节点自动守护：测 sukebei 通不通，不通就自动换节点。

背景：nanoPort 组当前选的是固定节点，节点对 sukebei 不友好时磁力全断，
      又要人肉去 Clash 界面换节点。本脚本周期自检 + 自动切换。

策略（为何不用现成的"自动选择/故障转移"组）：
  那两组是按 gstatic 延迟挑节点，延迟低 ≠ 能连 sukebei（实测日本天妇罗延迟低但 SSL 失败）。
  这里直接按"能不能拉到 sukebei RSS"来挑，挑完切到 nanoPort，精准解决磁力断流。

用法：
  python auto_switch_node.py --once              # 测一次，不通就换，然后退出
  python auto_switch_node.py                     # 常驻守护，每 180 秒自检
  python auto_switch_node.py --interval 120 --dry-run   # 只报告不切

推送走状态墙 push.py；脚本本身被 runbg.py 包起来也有心跳卡。
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request

import mihomo_ctl as M

HERE = os.path.dirname(os.path.abspath(__file__))
PROXY = "http://127.0.0.1:7897"
# 必须用 .si：实测 .net 域名在当前网络下 TLS 握手被掐断（换任何节点都 SSL EOF），
# .si 走同一代理 200 正常。拿 .net 测会误判成"所有节点都坏了"。
TEST_URL = "https://sukebei.nyaa.si/?page=rss&q=SSIS-001&c=0_0&f=0"
STATE_FILE = os.path.join(HERE, "_autoswitch_state.json")
# 出口组名自动从 Clash 配置的 MATCH 规则读；两台电脑组名不同也能用。
GROUP = M.outbound_group()
# 这几个不是真实节点，别切过去
SKIP = ("剩余流量", "距离下次", "套餐到期", "官网", "群组", "自动选择", "故障转移")

try:
    import push
except Exception:
    push = None


def log(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def notify(title, note, typ="note"):
    if not push:
        return
    try:
        if typ == "fail":
            push.fail(title, note)
        elif typ == "done":
            push.done(title, note)
        else:
            push.report(title, note=note)
    except Exception:
        pass


def test_sukebei(timeout=12):
    """真连一次 sukebei RSS，返回 (通不通, 说明)。走本地 7897 代理。"""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
    opener.addheaders = [("User-Agent", "Mozilla/5.0")]
    try:
        r = opener.open(TEST_URL, timeout=timeout)
        data = r.read().decode("utf-8", "replace")
        n = len(re.findall(r"<item>", data))
        return (n > 0), "HTTP %s / %d 条" % (r.status, n)
    except Exception as e:
        return False, str(e)[:70]


def load_state():
    try:
        return json.load(open(STATE_FILE, encoding="utf-8"))
    except Exception:
        return {}


def save_state(d):
    tmp = STATE_FILE + ".tmp"
    json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, STATE_FILE)


def candidate_nodes():
    """nanoPort 组里所有真实节点，上次成功的排最前。"""
    d = M.proxy(GROUP) or {}
    all_nodes = [x for x in (d.get("all") or [])
                 if not any(k in x for k in SKIP)]
    state = load_state()
    last = state.get("last_good", "")
    ordered = ([last] if last in all_nodes else []) + \
              [x for x in all_nodes if x != last]
    return ordered, d.get("now", "")


def switch_to(node, dry=False, timeout=12):
    """切到某节点并实测 sukebei，返回 (是否成功, 说明)。"""
    if dry:
        return False, "dry-run 不切"
    ok, raw = M.select(GROUP, node)
    if not ok:
        return False, "切换接口失败: " + raw[:50]
    time.sleep(1.2)                      # 等连接复用缓存过期
    good, why = test_sukebei(timeout)
    return good, why


def run_once(dry=False, timeout=12):
    now = M.current(GROUP)
    good, why = test_sukebei(timeout)
    log("当前节点: %s | sukebei: %s" % (now, "通 " + why if good else "不通 " + why))
    if good:
        st = load_state()
        if st.get("last_good") != now:
            st["last_good"] = now
            st["last_check"] = time.time()
            save_state(st)
        notify("节点守护", "正常 · %s · %s" % (now, why), "done")
        return True

    nodes, _ = candidate_nodes()
    if not nodes:
        log("没有可用候选节点")
        notify("节点守护", "sukebei 不通，且没找到候选节点", "fail")
        return False

    notify("节点守护", "sukebei 不通(%s)，开始逐个试节点…" % why)
    tried = []
    for i, node in enumerate(nodes[:12]):     # 最多试 12 个，别太扰民
        log("试节点 %d/%d: %s" % (i + 1, min(12, len(nodes)), node))
        ok, msg = switch_to(node, dry, timeout)
        tried.append(node[:14])
        if ok:
            log("✓ 切到 %s 成功 (%s)" % (node, msg))
            st = load_state(); st["last_good"] = node; st["last_check"] = time.time()
            save_state(st)
            notify("节点守护", "已自动切到 %s · sukebei 恢复" % node, "done")
            return True
        log("  ✗ %s" % msg)
        if len(tried) >= 12:
            break

    # 全试完还不通：切回故障转移组，让 Clash 自己的 fallback 接着扛
    if not dry:
        try:
            M.select(GROUP, "故障转移")
            log("全部失败，已交回「故障转移」组")
        except Exception:
            pass
    st = load_state(); st["last_check"] = time.time(); save_state(st)
    notify("节点守护", "试了 %d 个节点都连不上 sukebei，已交回故障转移组" % len(tried), "fail")
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="只测一次就退出")
    ap.add_argument("--interval", type=int, default=180, help="守护自检间隔秒，默认180")
    ap.add_argument("--timeout", type=int, default=12, help="单次超时秒")
    ap.add_argument("--dry-run", action="store_true", help="只报告不切换")
    args = ap.parse_args()

    if args.once:
        run_once(args.dry_run, args.timeout)
        return 0

    log("守护启动：每 %d 秒测一次 sukebei" % args.interval)
    notify("节点守护", "守护启动 · 每 %d 秒自检 sukebei" % args.interval, "done")
    while True:
        try:
            run_once(args.dry_run, args.timeout)
        except Exception as e:
            log("异常: " + str(e)[:100])
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
