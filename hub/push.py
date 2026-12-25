# -*- coding: utf-8 -*-
"""一行推送库：AI 写的任何后台脚本，import 进来就能把状态推到手机。

AI 启动后台任务时优先用 runbg.py 包装，不必逐个脚本改代码；本库供脚本内细粒度推送用。

用法（放进脚本里）：
    from push import report, done, fail, note, link, sendfile

    report('磁力爬虫', pct=14, note='第 5600/39962 页')   # 进度 0-100
    done('备份脚本', '完成，用时 3 分钟')                    # 绿色完成
    fail('酒店同步', '接口 500，重试失败')                   # 红色告警
    note('待办', '明天续费域名')                             # 普通文本
    link('对账后台', 'http://192.168.1.5:8080')             # 网页书签+通知
    sendfile('日报.xlsx', r'D:\\report\\日报.xlsx')          # 文件快传到手机

设计原则：
  - 零依赖（只用标准库），推送走本机 stateboard(127.0.0.1:8901)，不依赖外网/Tailscale
  - 推送失败永远静默，绝不因为推送问题搞崩你的主程序
  - 也可命令行：python push.py 任务名 --pct 50 --note "进度"
"""
import os, sys, json, urllib.request

HOST = os.environ.get("STATEBOARD", "http://127.0.0.1:8901")
ENDPOINT = HOST.rstrip("/") + "/push"
TIMEOUT = 2  # 本机推送，2 秒足够；超时就放弃，不拖慢主程序
# 强制不走代理：会话里常注入失效的 HTTP_PROXY，会让本机 127.0.0.1 推送莫名超时
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _post(payload):
    try:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            ENDPOINT, data=data,
            headers={"Content-Type": "application/json; charset=utf-8"})
        with _OPENER.open(req, timeout=TIMEOUT) as r:
            return r.status == 200
    except Exception:
        return False  # 静默：推送是锦上添花，绝不影响主流程


def report(task, pct=None, note=None, host=None):
    """推进度。pct 0-100，note 补充说明。"""
    p = {"task": task, "type": "progress"}
    if pct is not None:
        p["pct"] = pct
    if note is not None:
        p["note"] = str(note)
    if host:
        p["host"] = host
    return _post(p)


def done(task, text=""):
    """推完成状态（手机上绿色勾）。"""
    return _post({"task": task, "type": "done", "note": str(text),
                  "text": str(text)})


def fail(task, text=""):
    """推告警/失败（手机上红色）。"""
    return _post({"task": task, "type": "error", "note": str(text),
                  "text": str(text)})


def note(task, text):
    """推一条普通文本/待办。"""
    return _post({"task": task, "type": "text", "text": str(text)})


def link(task, url, title=None):
    """推一个网页入口：既是通知，也进手机的书签列表。"""
    return _post({"task": task, "type": "link", "url": url,
                  "note": title or task})


def sendfile(task, filepath):
    """推文件快传：给绝对路径或相对路径，手机状态墙出现可下载卡片。"""
    fp = os.path.abspath(os.path.expanduser(str(filepath)))
    return _post({"task": task, "type": "file", "file": fp})


# 别名，方便记忆
progress = report
warn = fail
info = note

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="推一条状态到手机")
    ap.add_argument("task", help="任务名")
    ap.add_argument("--type", default="progress",
                    choices=["progress", "done", "error", "text", "link", "file"])
    ap.add_argument("--pct", type=float)
    ap.add_argument("--note")
    ap.add_argument("--text")
    ap.add_argument("--url")
    ap.add_argument("--file")
    a = ap.parse_args()
    p = {"task": a.task, "type": a.type}
    for k in ("pct", "note", "text", "url", "file"):
        v = getattr(a, k)
        if v is not None:
            p[k] = v
    ok = _post(p)
    print("已推送" if ok else "推送失败（stateboard 没开？）")
    sys.exit(0 if ok else 1)
