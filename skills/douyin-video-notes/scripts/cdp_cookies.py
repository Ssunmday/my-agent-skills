# -*- coding: utf-8 -*-
"""通过 Chrome DevTools Protocol 读取 cookie（明文），绕开 v20 离线解密限制。

原理：Chrome 127+ 新写入的 cookie 使用 App-Bound Encryption（v20），
外部进程无法离线解密；但 Chrome 自身持有密钥，通过 CDP 的
Storage.getCookies 可直接取到明文 cookie。

本脚本以 headless 方式启动一个使用现有用户数据目录的 Chrome 实例，
读取指定域名 cookie 后立即关闭，不改动用户数据。

用法：
    python cdp_cookies.py --domain douyin --out D:/VideoNotes/config/douyin_cookies.txt
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

# 本机存在系统代理，必须让 localhost 绕过代理，否则 DevTools 端口返回 502
for _var in ("NO_PROXY", "no_proxy"):
    _existing = os.environ.get(_var, "")
    _parts = [p for p in _existing.split(",") if p]
    for _host in ("127.0.0.1", "localhost"):
        if _host not in _parts:
            _parts.append(_host)
    os.environ[_var] = ",".join(_parts)

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]
_LOCAL_APPDATA = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
PROFILE_DIRS = {
    "chrome": str(Path(_LOCAL_APPDATA) / "Google" / "Chrome" / "User Data"),
    "edge": str(Path(_LOCAL_APPDATA) / "Microsoft" / "Edge" / "User Data"),
}
PORT = 9222


def find_browser(exe_hint: str = "") -> str:
    if exe_hint and Path(exe_hint).exists():
        return exe_hint
    for cand in CHROME_CANDIDATES:
        if Path(cand).exists():
            return cand
    raise RuntimeError("找不到 Chrome / Edge 可执行文件")


def clone_profile(src_root: Path, dst_root: Path, profile: str = "Default") -> list:
    """只把 cookie 相关文件克隆到临时目录，避免直接使用原 profile。

    直接以原 profile 启动 headless Chrome 会卡住（实测 Chrome 154 端口不监听）；
    App-Bound Encryption 的密钥绑定 Chrome 可执行文件与用户账户、不绑定 profile 路径，
    因此克隆 Cookies + Local State 后，Chrome 仍能自行解密这些 cookie。
    """
    copied = []
    dst_root.mkdir(parents=True, exist_ok=True)
    local_state = src_root / "Local State"
    if local_state.exists():
        shutil.copy2(local_state, dst_root / "Local State")
        copied.append("Local State")
    for rel in ("Network/Cookies", "Cookies", "Preferences", "Secure Preferences"):
        src = src_root / profile / rel
        if not src.exists():
            continue
        dst = dst_root / profile / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append("{0}/{1}".format(profile, rel))
    return copied


def _no_proxy_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def wait_devtools(port: int, timeout: float = 40.0):
    opener = _no_proxy_opener()
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            with opener.open(
                    "http://127.0.0.1:{0}/json/version".format(port), timeout=2) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
            time.sleep(0.6)
    print("devtools 未就绪，最后错误：{0}".format(last))
    return None


def cdp_get_cookies(ws_url: str) -> list:
    import websocket

    ws = websocket.create_connection(
        ws_url, timeout=30,
        http_proxy_host=None,
        http_no_proxy=["127.0.0.1", "localhost"])
    try:
        ws.send(json.dumps({"id": 1, "method": "Storage.getCookies"}))
        deadline = time.time() + 30
        while time.time() < deadline:
            msg = json.loads(ws.recv())
            if msg.get("id") == 1:
                if "error" in msg:
                    raise RuntimeError("CDP 返回错误：{0}".format(msg["error"]))
                return (msg.get("result") or {}).get("cookies") or []
        raise RuntimeError("等待 CDP 响应超时")
    finally:
        ws.close()


def write_netscape(cookies: list, domain: str, out_path: Path) -> int:
    lines = ["# Netscape HTTP Cookie File",
             "# 由 douyin-video-notes 通过 CDP 从浏览器读取，仅用于访问 {0}".format(domain),
             ""]
    count = 0
    for item in cookies:
        host = item.get("domain") or ""
        if domain.lower() not in host.lower():
            continue
        name = item.get("name") or ""
        value = item.get("value") or ""
        if not name:
            continue
        path = item.get("path") or "/"
        secure = bool(item.get("secure"))
        expires = item.get("expires")
        unix_exp = int(expires) if expires and expires > 0 else 0
        include_sub = "TRUE" if host.startswith(".") else "FALSE"
        lines.append("\t".join([
            host, include_sub, path, "TRUE" if secure else "FALSE",
            str(unix_exp), name, value,
        ]))
        count += 1
    if count == 0:
        return 0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", default="chrome", choices=["chrome", "edge"])
    parser.add_argument("--exe", default="")
    parser.add_argument("--domain", default="douyin")
    parser.add_argument("--out", required=True)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--use-real-profile", action="store_true",
                        help="直接使用原 profile（实测在 Chrome 154 上会让 DevTools 端口起不来）")
    parser.add_argument("--no-headless", action="store_true",
                        help="以普通窗口模式启动（会短暂弹出浏览器窗口）")
    parser.add_argument("--full-clone", action="store_true",
                        help="克隆整个用户数据目录，而不只是 cookie 相关文件")
    args = parser.parse_args()

    work_dir = None
    proc = None
    try:
        exe = find_browser(args.exe)
        profile_root = Path(PROFILE_DIRS[args.browser])
        if not profile_root.exists():
            raise RuntimeError("用户数据目录不存在：{0}".format(profile_root))
        print("浏览器：{0}".format(exe))

        if args.use_real_profile:
            use_dir = profile_root
            print("直接使用原 profile：{0}".format(use_dir))
        else:
            work_dir = Path(tempfile.mkdtemp(prefix="dvprofile_"))
            if args.full_clone:
                print("克隆整个用户数据目录，可能需要一点时间…")
                shutil.copytree(str(profile_root), str(work_dir / "User Data"),
                                ignore=shutil.ignore_patterns(
                                    "Cache", "Code Cache", "GPUCache", "ShaderCache",
                                    "GrShaderCache", "Service Worker", "IndexedDB",
                                    "File System", "Media Cache", "*.log"),
                                dirs_exist_ok=True)
                use_dir = work_dir / "User Data"
                print("克隆目录：{0}".format(use_dir))
            else:
                copied = clone_profile(profile_root, work_dir)
                use_dir = work_dir
                print("克隆到临时 profile：{0}".format(work_dir))
                print("已复制：{0}".format(", ".join(copied) or "（无）"))

        launch = [
            exe,
            "--remote-debugging-port={0}".format(args.port),
            "--remote-allow-origins=*",
            "--user-data-dir={0}".format(use_dir),
            "--no-first-run",
            "--no-default-browser-check",
        ]
        if not args.no_headless:
            launch += ["--headless=new", "--disable-gpu", "--disable-extensions"]
        launch.append("about:blank")

        proc = subprocess.Popen(launch, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        version = wait_devtools(args.port)
        if not version:
            raise RuntimeError("无法连接 DevTools 端口 {0}".format(args.port))
        print("已连接：{0}".format(version.get("Browser", "?")))

        cookies = cdp_get_cookies(version["webSocketDebuggerUrl"])
        print("取到 cookie 总数：{0}".format(len(cookies)))
        target = [c for c in cookies
                  if args.domain.lower() in (c.get("domain") or "").lower()]
        print("其中含「{0}」的：{1}".format(args.domain, len(target)))
        for item in target[:12]:
            print("   {0} {1} (len={2})".format(
                item.get("domain"), item.get("name"), len(item.get("value") or "")))
        count = write_netscape(cookies, args.domain, Path(args.out))
        if count == 0:
            raise RuntimeError("未写入任何「{0}」cookie".format(args.domain))
        print("OK: 写入 {0} 条 -> {1}".format(count, args.out))
        return 0
    except Exception as exc:  # noqa: BLE001
        print("FAIL: {0}".format(exc))
        return 1
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except Exception:  # noqa: BLE001
                proc.kill()
        if work_dir is not None:
            shutil.rmtree(str(work_dir), ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
