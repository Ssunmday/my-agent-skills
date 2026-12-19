# -*- coding: utf-8 -*-
"""通过真实浏览器捕获抖音视频地址并下载。

原理：不用伪造请求、不提取 cookie，而是启动一个真实 Chrome 以正常用户身份
加载分享页；页面播放时所需的 DASH 分轨地址会出现在 performance 资源列表里，
直接取出并用 ffmpeg 合并下载。

本模块只处理用户提交的公开视频链接，不扫描账号、不批量抓取作者作品。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from dv_core import get_ffmpeg, log

for _var in ("NO_PROXY", "no_proxy"):
    _parts = [p for p in os.environ.get(_var, "").split(",") if p]
    for _h in ("127.0.0.1", "localhost"):
        if _h not in _parts:
            _parts.append(_h)
    os.environ[_var] = ",".join(_parts)

EXE_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
DESKTOP_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/154.0.0.0 Safari/537.36")
DEFAULT_PORT = 9333
DEFAULT_WAIT = 30

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

PROBE_JS = r"""
(() => {
  const out = {title: document.title, url: location.href, duration: 0, resources: []};
  const v = document.querySelector('video');
  if (v) { out.duration = v.duration || 0; out.paused = v.paused; out.readyState = v.readyState; }
  try {
    performance.getEntriesByType('resource').forEach(e => {
      if (e.name && (e.name.indexOf('douyinvod') >= 0 || e.name.indexOf('.mp4') >= 0
                     || e.name.indexOf('media-video') >= 0 || e.name.indexOf('media-audio') >= 0
                     || e.name.indexOf('mime_type=video') >= 0)) out.resources.push(e.name);
    });
  } catch (e) {}
  return JSON.stringify(out);
})()
"""


def find_browser() -> str:
    for cand in EXE_CANDIDATES:
        if Path(cand).exists():
            return cand
    return ""


class _WS:
    def __init__(self, ws_url: str):
        import websocket
        self.ws = websocket.create_connection(
            ws_url, timeout=40, http_proxy_host=None,
            http_no_proxy=["127.0.0.1", "localhost"])
        self.seq = 0

    def call(self, method: str, params: dict | None = None, timeout: float = 30.0):
        self.seq += 1
        mid = self.seq
        payload = {"id": mid, "method": method}
        if params:
            payload["params"] = params
        self.ws.send(json.dumps(payload))
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                msg = json.loads(self.ws.recv())
            except Exception:
                break
            if msg.get("id") == mid:
                return msg
        return {}

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def _wait_port(port: int, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with _opener.open("http://127.0.0.1:{0}/json/version".format(port),
                              timeout=2) as resp:
                json.loads(resp.read().decode("utf-8"))
                return True
        except Exception:
            time.sleep(0.6)
    return False


def _page_target(port: int):
    try:
        with _opener.open("http://127.0.0.1:{0}/json/list".format(port), timeout=5) as resp:
            items = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    for item in items:
        if item.get("type") == "page" and item.get("webSocketDebuggerUrl"):
            return item
    return None


def _split_tracks(urls: list) -> tuple:
    """从候选地址中分离视频轨与音频轨。"""
    video, audio, other = [], [], []
    for url in urls:
        low = url.lower()
        if "media-audio" in low or "mime_type=audio" in low:
            audio.append(url)
        elif "media-video" in low or "mime_type=video" in low:
            video.append(url)
        elif "douyinvod" in low or "aweme" in low:
            other.append(url)
    return video, audio, other


def capture(url: str, wait: int = DEFAULT_WAIT, port: int = DEFAULT_PORT,
            headed: bool = False) -> dict:
    """打开页面并捕获媒体地址。"""
    exe = find_browser()
    if not exe:
        return {"ok": False, "reason": "找不到 Chrome / Edge 可执行文件"}
    work = Path(tempfile.mkdtemp(prefix="dvbrowser_"))
    launch = [
        exe,
        "--remote-debugging-port={0}".format(port),
        "--remote-allow-origins=*",
        "--user-data-dir={0}".format(work),
        "--no-first-run", "--no-default-browser-check",
        "--disable-blink-features=AutomationControlled",
        "--autoplay-policy=no-user-gesture-required",
        "--user-agent={0}".format(DESKTOP_UA),
        "--window-size=1280,900",
    ]
    if not headed:
        launch += ["--headless=new", "--disable-gpu"]
    launch.append("about:blank")

    proc = subprocess.Popen(launch, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ws = None
    result = {"ok": False, "reason": "", "title": "", "duration": None,
              "video_url": "", "audio_url": "", "candidates": []}
    try:
        if not _wait_port(port):
            result["reason"] = "DevTools 端口未就绪（浏览器启动失败）"
            return result
        time.sleep(1.0)
        target = _page_target(port)
        if not target:
            result["reason"] = "找不到可用的页面 target"
            return result
        ws = _WS(target["webSocketDebuggerUrl"])
        ws.call("Page.enable")
        ws.call("Runtime.enable")
        ws.call("Page.navigate", {"url": url})

        deadline = time.time() + wait
        collected = []
        title = ""
        duration = None
        while time.time() < deadline:
            time.sleep(2.0)
            resp = ws.call("Runtime.evaluate",
                           {"expression": PROBE_JS, "returnByValue": True}, timeout=20)
            raw = (((resp.get("result") or {}).get("result") or {}).get("value")) or ""
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except Exception:
                continue
            title = data.get("title") or title
            if data.get("duration"):
                duration = data["duration"]
            for item in data.get("resources") or []:
                if item.startswith("http") and item not in collected:
                    collected.append(item)
            video, audio, _ = _split_tracks(collected)
            if video and audio:
                # 两轨都出现，再等一轮让地址稳定
                time.sleep(2.0)
                break

        video, audio, other = _split_tracks(collected)
        result["title"] = title
        result["duration"] = duration
        result["candidates"] = collected
        if video:
            result["video_url"] = video[0]
        if audio:
            result["audio_url"] = audio[0]
        if not video and other:
            # 没有明确分轨时，退化为单文件（部分视频是完整 mp4）
            result["video_url"] = other[0]
        if result["video_url"]:
            result["ok"] = True
        else:
            result["reason"] = "等待 {0}s 未捕获到媒体地址".format(wait)
        return result
    except Exception as exc:  # noqa: BLE001
        result["reason"] = "{0}: {1}".format(type(exc).__name__, exc)
        return result
    finally:
        if ws:
            ws.close()
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except Exception:
            proc.kill()
        shutil.rmtree(str(work), ignore_errors=True)


def _ffmpeg_headers(referer: str) -> str:
    return "Referer: {0}\r\nUser-Agent: {1}\r\nAccept: */*\r\n".format(referer, DESKTOP_UA)


def download(video_url: str, audio_url: str, dest: Path, referer: str = "https://www.douyin.com/") -> dict:
    """用 ffmpeg 下载（必要时合并音视频轨）到 dest。"""
    exe, note = get_ffmpeg()
    if not exe:
        return {"ok": False, "reason": "未找到 ffmpeg：{0}".format(note)}
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        try:
            dest.unlink()
        except OSError:
            pass

    headers = _ffmpeg_headers(referer)
    cmd = [exe, "-hide_banner", "-loglevel", "error", "-y"]
    cmd += ["-headers", headers, "-i", video_url]
    if audio_url and audio_url != video_url:
        cmd += ["-headers", headers, "-i", audio_url]
    cmd += ["-c", "copy", "-movflags", "+faststart", str(dest)]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=900)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "ffmpeg 调用失败：{0}".format(exc)}
    if proc.returncode != 0 or not dest.exists() or dest.stat().st_size < 10240:
        return {"ok": False,
                "reason": "ffmpeg 返回 {0}：{1}".format(proc.returncode,
                                                       (proc.stderr or "").strip()[-300:]),
                "cmd": " ".join(cmd[:8])}
    return {"ok": True, "path": str(dest), "bytes": dest.stat().st_size,
            "merged": bool(audio_url and audio_url != video_url)}


def fetch(url: str, media_dir: Path, cfg: dict, wait: int = DEFAULT_WAIT,
          headed: bool = False) -> dict:
    """捕获 + 下载一步到位。"""
    cap = capture(url, wait=wait, headed=headed)
    if not cap.get("ok"):
        return cap
    dest = Path(media_dir) / "video.mp4"
    log("捕获到媒体地址，开始下载（视频轨{0}）".format("+音频轨" if cap.get("audio_url") else "单轨"))
    dl = download(cap["video_url"], cap.get("audio_url", ""), dest)
    cap.update({"download": dl, "path": dl.get("path", "") if dl.get("ok") else ""})
    if not dl.get("ok"):
        cap["ok"] = False
        cap["reason"] = dl.get("reason", "下载失败")
    return cap
