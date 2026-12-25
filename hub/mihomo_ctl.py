# -*- coding: utf-8 -*-
r"""Clash Verge / verge-mihomo 控制接口（命名管道，零依赖）。

Clash Verge 这版把 external-controller 设成命名管道而不是 TCP 端口，
所以 curl/psutil 都连不上。这里直接用 Windows API 读写 \\.\pipe\...，
从 clash-verge.yaml 自动读管道名和 secret，Clash 重启换了管道也能跟上。

用法：
    import mihomo_ctl as M
    print(M.current('nanoPort'))          # 当前选中
    print(M.groups())                     # 所有组名
    M.select('nanoPort', '故障转移')       # 切换节点/组
"""
import ctypes
import json
import os
from ctypes import wintypes

# 自动探测配置目录：Clash Verge 各版本目录名不同（带/不带 -rev），
# 两台电脑可能装不同版本。逐个候选找含 clash-verge.yaml 的那个。
_APPDATA = os.environ.get("APPDATA", "")
_CFG_CANDIDATES = [
    os.path.join(_APPDATA, "io.github.clash-verge-rev.clash-verge-rev"),
    os.path.join(_APPDATA, "io.github.clash-verge-rev.clash-verge"),
    os.path.join(_APPDATA, "io.github.clash-verge.clash-verge"),
    os.path.join(os.path.expanduser("~"), ".config", "clash"),
]


def _find_cfg_file():
    for d in _CFG_CANDIDATES:
        for name in ("clash-verge.yaml", "config.yaml"):
            p = os.path.join(d, name)
            if os.path.isfile(p):
                return p
    return os.path.join(_CFG_CANDIDATES[0], "clash-verge.yaml")


CFG_FILE = _find_cfg_file()

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                             wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                             wintypes.HANDLE]
_k32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                          ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
_k32.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                           ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 1, 2
OPEN_EXISTING = 3
INVALID = wintypes.HANDLE(-1).value


def _cfg_value(key):
    try:
        with open(CFG_FILE, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if s.startswith(key + ":"):
                    v = s.split(":", 1)[1].strip()
                    return v.strip("'\"")
    except Exception:
        pass
    return ""


def outbound_group(default="nanoPort"):
    """从配置的 MATCH 规则读出真正的出口组名（两台电脑组名可能不同）。"""
    try:
        with open(CFG_FILE, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if s.startswith("- MATCH,") or s.startswith("MATCH,"):
                    g = s.split(",", 1)[1].strip().split(",")[0].strip()
                    if g and g.lower() not in ("direct", "reject", "reject-drop"):
                        return g
    except Exception:
        pass
    return default


def pipe_name():
    return _cfg_value("external-controller-pipe")


def secret():
    return _cfg_value("secret") or "set-your-secret"


def request(method, path, body=None):
    """发一条 HTTP 请求到命名管道，返回 (status:int, text:str)。"""
    pipe = pipe_name()
    if not pipe:
        raise RuntimeError("找不到 external-controller-pipe，Clash Verge 没在运行？")
    h = _k32.CreateFileW(pipe, GENERIC_READ | GENERIC_WRITE,
                         FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                         OPEN_EXISTING, 0, None)
    if not h or h == INVALID:
        raise RuntimeError("连不上管道: " + pipe)
    try:
        head = "%s %s HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer %s\r\n" % (
            method, path, secret())
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            head += "Content-Type: application/json\r\nContent-Length: %d\r\n" % len(payload)
        else:
            payload = b""
        head += "Connection: close\r\n\r\n"
        req = head.encode("utf-8") + payload
        written = wintypes.DWORD()
        if not _k32.WriteFile(h, req, len(req), ctypes.byref(written), None):
            raise RuntimeError("写管道失败")
        buf = ctypes.create_string_buffer(65536)
        chunks = []
        while True:
            got = wintypes.DWORD()
            ok = _k32.ReadFile(h, buf, 65536, ctypes.byref(got), None)
            if not ok or not got.value:
                break
            chunks.append(buf.raw[:got.value])
    finally:
        _k32.CloseHandle(h)
    raw = b"".join(chunks).decode("utf-8", "replace")
    status = 0
    if raw.startswith("HTTP/"):
        try:
            status = int(raw.split(None, 2)[1])
        except Exception:
            pass
    return status, raw


def _json_body(raw):
    i, j = raw.find("{"), raw.rfind("}")
    if i < 0 or j <= i:
        i, j = raw.find("["), raw.rfind("]")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(raw[i:j + 1])
    except Exception:
        return None


def proxy(name):
    from urllib.parse import quote
    st, raw = request("GET", "/proxies/" + quote(name, safe=""))
    return _json_body(raw)


def current(group="nanoPort"):
    d = proxy(group)
    return (d or {}).get("now", "")


def select(group, name):
    from urllib.parse import quote
    st, raw = request("PUT", "/proxies/" + quote(group, safe=""),
                      {"name": name})
    return st in (200, 201, 204), raw[:120]


def groups():
    st, raw = request("GET", "/proxies")
    d = _json_body(raw) or {}
    return list(d.get("proxies", {}).keys())


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "status":
        print("管道:", pipe_name())
        print("nanoPort 当前:", current("nanoPort"))
        print("自动选择 当前:", current("自动选择"))
        print("故障转移 当前:", current("故障转移"))
    elif cmd == "select" and len(sys.argv) > 3:
        print(select(sys.argv[2], sys.argv[3]))
    elif cmd == "groups":
        print("\n".join(groups()))
