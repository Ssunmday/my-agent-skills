# -*- coding: utf-8 -*-
"""媒体获取层：本地文件导入、抖音在线下载、可解码性校验、音频抽取。

硬约束：
- 下载后必须验证文件真实可解码，绝不把 HTML 错误页当作 MP4；
- 遇到登录/验证码/权限限制时如实记录状态，不绕过访问控制；
- 只处理用户提交的内容，不扫描账号、不批量抓取作者全部作品。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from dv_core import (  # noqa: I001
    atomic_write_text,
    available_mem_mb,
    get_ffmpeg,
    log,
    save_state,
    state_error,
    state_warning,
)

ALLOWED_LOCAL_EXT = {
    ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".flv", ".avi", ".ts",
    ".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma",
}

VIDEO_MAGIC = [
    (b"ftyp", 4),      # mp4 / mov / m4a
    (b"\x1aE\xdf\xa3", 0),  # matroska / webm
    (b"FLV", 0),       # flv
    (b"ID3", 0),       # mp3 (id3)
    (b"RIFF", 0),      # wav / avi
    (b"OggS", 0),      # ogg
    (b"fLaC", 0),      # flac
]

BLOCKED_MARKERS = [
    "登录", "验证码", "captcha", "verify", "forbidden", "访问过于频繁",
    "请先登录", "登录后查看", "permission",
]


def _ffmpeg_or_fail():
    exe, note = get_ffmpeg()
    if not exe:
        return "", "未找到 ffmpeg（imageio-ffmpeg 未安装或安装失败）"
    return exe, note


# --------------------------------------------------------------------------
# 文件真实性校验
# --------------------------------------------------------------------------
def sniff_kind(path: Path) -> str:
    """读头部字节判断真实容器类型，识别 HTML 错误页。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except Exception as exc:  # noqa: BLE001
        return "unreadable:{0}".format(exc)
    if not head:
        return "empty"
    lowered = head[:1024].lower()
    if b"<!doctype" in lowered or b"<html" in lowered or b"<head>" in lowered:
        return "html_error_page"
    if b"{\"status\"" in lowered or b'"status_code"' in lowered:
        return "json_error"
    for magic, offset in VIDEO_MAGIC:
        if head[offset:offset + len(magic)] == magic:
            if magic == b"ftyp":
                return "mp4"
            if magic == b"RIFF":
                return "riff"
            return magic.decode("latin-1", "replace").strip("\x00").lower() or "binary"
    return "unknown_binary"


def probe_media(path: Path, cfg: dict) -> dict:
    """用 ffmpeg 解析真实容器信息；不可解码则返回 ok=False。"""
    result = {
        "ok": False,
        "kind": "",
        "duration_sec": None,
        "has_video": False,
        "has_audio": False,
        "video_codec": "",
        "audio_codec": "",
        "reason": "",
    }
    path = Path(path)
    if not path.exists():
        result["reason"] = "文件不存在"
        return result
    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb <= 0.005:
        result["reason"] = "文件为空或过小（{0:.3f} MB）".format(size_mb)
        return result
    if size_mb > cfg["download"]["max_filesize_mb"]:
        result["reason"] = "文件超过上限 {0} MB".format(cfg["download"]["max_filesize_mb"])
        return result

    kind = sniff_kind(path)
    result["kind"] = kind
    if kind in ("html_error_page", "json_error", "empty"):
        result["reason"] = "内容不是媒体文件（判定为 {0}）".format(kind)
        return result

    exe, note = _ffmpeg_or_fail()
    if not exe:
        result["reason"] = note
        return result

    cmd = [exe, "-hide_banner", "-i", str(path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120)
    except Exception as exc:  # noqa: BLE001
        result["reason"] = "ffmpeg 调用失败：{0}".format(exc)
        return result
    stderr = proc.stderr or ""

    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", stderr)
    if match:
        h, m, s = match.groups()
        result["duration_sec"] = round(int(h) * 3600 + int(m) * 60 + float(s), 2)

    for line in stderr.splitlines():
        if "Stream #" not in line:
            continue
        if "Video:" in line:
            result["has_video"] = True
            codec = re.search(r"Video:\s*([A-Za-z0-9_]+)", line)
            if codec:
                result["video_codec"] = codec.group(1)
        if "Audio:" in line:
            result["has_audio"] = True
            codec = re.search(r"Audio:\s*([A-Za-z0-9_]+)", line)
            if codec:
                result["audio_codec"] = codec.group(1)

    if result["duration_sec"] is None and not (result["has_video"] or result["has_audio"]):
        tail = stderr.strip().splitlines()
        result["reason"] = "ffmpeg 无法解析媒体流：{0}".format(
            tail[-1] if tail else "无输出")
        return result

    max_dur = cfg["download"]["max_duration_sec"]
    if result["duration_sec"] and result["duration_sec"] > max_dur:
        result["reason"] = "时长 {0}s 超过上限 {1}s".format(result["duration_sec"], max_dur)
        return result

    if not result["has_audio"]:
        result["ok"] = True  # 容器可解码，但无人声轨，交由转写层标记
        result["reason"] = "可解码，但未检测到音频轨"
        return result

    result["ok"] = True
    return result


def extract_audio(media: Path, out_wav: Path, cfg: dict) -> dict:
    """抽取 16kHz 单声道 PCM 音频，供语音识别使用。"""
    exe, note = _ffmpeg_or_fail()
    if not exe:
        return {"ok": False, "reason": note}
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [exe, "-hide_banner", "-loglevel", "error", "-y", "-i", str(media),
           "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "ffmpeg 抽取音频失败：{0}".format(exc)}
    if proc.returncode != 0 or not out_wav.exists() or out_wav.stat().st_size < 1024:
        return {"ok": False, "reason": "ffmpeg 抽音频返回码 {0}：{1}".format(
            proc.returncode, (proc.stderr or "").strip()[-200:])}
    info = probe_media(out_wav, cfg)
    return {"ok": True, "path": str(out_wav), "probe": info}


# --------------------------------------------------------------------------
# 本地文件
# --------------------------------------------------------------------------
def import_local(state: dict, cfg: dict, src: str, media_dir: Path) -> dict:
    src_path = Path(src)
    if not src_path.exists():
        return {"ok": False, "reason": "本地文件不存在：{0}".format(src)}
    if src_path.suffix.lower() not in ALLOWED_LOCAL_EXT:
        return {"ok": False, "reason": "不支持的扩展名：{0}".format(src_path.suffix)}
    size_mb = src_path.stat().st_size / (1024 * 1024)
    if size_mb > cfg["limits"]["max_local_filesize_mb"]:
        return {"ok": False, "reason": "本地文件 {0:.1f} MB 超过上限 {1} MB".format(
            size_mb, cfg["limits"]["max_local_filesize_mb"])}
    media_dir.mkdir(parents=True, exist_ok=True)
    dest = media_dir / ("source" + src_path.suffix.lower())
    shutil.copy2(src_path, dest)
    state["artifacts"]["media_path"] = str(dest)
    state["text_source"] = "本地文件转写"
    probe = probe_media(dest, cfg)
    state["artifacts"]["media_probe"] = probe
    if not probe["ok"]:
        return {"ok": False, "reason": probe["reason"], "probe": probe}
    if not state.get("duration_sec") and probe.get("duration_sec"):
        state["duration_sec"] = probe["duration_sec"]
    if not state.get("title"):
        state["title"] = src_path.stem
    return {"ok": True, "path": str(dest), "probe": probe, "via": "local_file"}


# --------------------------------------------------------------------------
# 抖音在线获取
# --------------------------------------------------------------------------
def _download_stream(url: str, dest: Path, cfg: dict, referer: str = "") -> dict:
    try:
        import requests
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "requests 不可用：{0}".format(exc)}
    headers = {
        "User-Agent": cfg["download"]["user_agent_mobile"],
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if referer:
        headers["Referer"] = referer
    try:
        with requests.get(url, headers=headers, stream=True, timeout=60,
                          allow_redirects=True) as resp:
            if resp.status_code >= 400:
                return {"ok": False, "reason": "HTTP {0}".format(resp.status_code)}
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype or "application/json" in ctype:
                return {"ok": False,
                        "reason": "返回内容类型为 {0}，不是媒体流".format(ctype)}
            dest.parent.mkdir(parents=True, exist_ok=True)
            total = 0
            limit = cfg["download"]["max_filesize_mb"] * 1024 * 1024
            with open(dest, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=1 << 18):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > limit:
                        fh.close()
                        try:
                            dest.unlink()
                        except OSError:
                            pass
                        return {"ok": False,
                                "reason": "下载超过 {0} MB 上限，已中止".format(
                                    cfg["download"]["max_filesize_mb"])}
                    fh.write(chunk)
        return {"ok": True, "bytes": total}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "{0}: {1}".format(type(exc).__name__, exc)}


def _candidate_play_urls(state: dict, cfg: dict) -> list:
    """收集候选播放地址：先用已解析的，再尝试重新拉分享页。"""
    urls = list(state.get("artifacts", {}).get("candidate_play_urls") or [])
    if urls:
        return urls
    final = state.get("artifacts", {}).get("final_url") or state.get("source")
    if not final:
        return []
    try:
        from dv_parse import enrich_meta_from_html, resolve_url
        resolved = resolve_url(final, cfg)
        if resolved.get("ok"):
            meta = enrich_meta_from_html(resolved.get("_html", ""))
            urls = meta.get("play_urls") or []
            if meta.get("duration_sec") and not state.get("duration_sec"):
                state["duration_sec"] = meta["duration_sec"]
    except Exception as exc:  # noqa: BLE001
        state_warning(state, "play_url", "重新解析播放地址失败：{0!r}".format(exc))
    return urls


def _canonical_url(state: dict) -> str:
    """给 yt-dlp 用规范 URL。yt-dlp 的 Douyin extractor 只认 douyin.com/video/<id>，
    直接喂 iesdouyin 分享页会被判 Unsupported URL，掩盖真实原因（缺 cookies）。"""
    vid = str(state.get("video_id") or "")
    source = str(state.get("source") or "")
    if vid and "douyin.com" in source.lower():
        return "https://www.douyin.com/video/{0}".format(vid)
    return source


def _try_ytdlp(state: dict, cfg: dict, dest: Path) -> dict:
    """yt-dlp 兜底。抖音兼容性以实测为准，不凭工具名推断。"""
    try:
        import yt_dlp  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "yt-dlp 不可用：{0}".format(exc)}
    url = _canonical_url(state)
    outtmpl = str(dest.with_suffix("")) + ".%(ext)s"
    opts = {
        "outtmpl": outtmpl,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "retries": 2,
        "socket_timeout": 30,
        "http_headers": {
            "User-Agent": cfg["download"]["user_agent_mobile"],
            "Referer": "https://www.douyin.com/",
        },
        "format": "bestaudio/best",
    }
    cookies = cfg["download"].get("cookies_file")
    if cookies and Path(cookies).exists():
        opts["cookiefile"] = cookies
    # 直接从浏览器读取 cookie（yt-dlp 支持 chrome / edge / firefox 等），
    # 用户只需在浏览器里访问过一次抖音，无需手工导出 cookies.txt
    browser = str(cfg["download"].get("cookies_from_browser") or "").strip()
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
        produced = None
        if isinstance(info, dict):
            requested = info.get("requested_downloads") or []
            if requested and requested[0].get("filepath"):
                produced = Path(requested[0]["filepath"])
            if produced is None:
                for ext in ("mp4", "m4a", "webm", "mp3", "aac"):
                    cand = dest.with_suffix("." + ext)
                    if cand.exists():
                        produced = cand
                        break
        if produced and produced.exists():
            if produced != dest:
                shutil.move(str(produced), str(dest))
            return {"ok": True, "via": "yt-dlp"}
        return {"ok": False, "reason": "yt-dlp 未产出文件"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "yt-dlp: {0}".format(str(exc)[:300])}


def _blocked_hint(text: str) -> str:
    lowered = (text or "").lower()
    for marker in BLOCKED_MARKERS:
        if marker.lower() in lowered:
            return "疑似受限（命中标记「{0}」）".format(marker)
    return ""


def _cleanup_stale_media(media_dir: Path, keep: set) -> None:
    """清理本次未使用的旧媒体文件。

    audio-only 与 av 模式之间切换时，旧文件不会自动覆盖，会白占空间。
    只清理媒体文件，不动转写产物。
    """
    for name in ("video.mp4", "audio.m4a", "source.mp4"):
        if name in keep:
            continue
        stale = media_dir / name
        if stale.exists():
            try:
                stale.unlink()
                log("清理旧媒体文件：{0}".format(name))
            except OSError:
                pass


def _clean_page_title(title: str) -> str:
    """清洗抖音页面标题：去掉「- 抖音」后缀与首尾空白。"""
    text = (title or "").strip()
    for suffix in (" - 抖音", "- 抖音", "_抖音"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].rstrip(" -_")
    return text


# 平台通用标题：出现这些说明页面被重定向到了首页，不能当作视频标题
GENERIC_PAGE_TITLES = (
    "抖音",
    "抖音精选电脑版",
    "抖音精选电脑版 - 抖音旗下优质视频平台",
    "抖音-记录美好生活",
)


def _canonical_page_url(state: dict) -> str:
    vid = str(state.get("video_id") or "")
    if vid:
        return "https://www.douyin.com/video/{0}".format(vid)
    return str(state.get("artifacts", {}).get("final_url") or state.get("source") or "")


def _try_browser_capture(state: dict, cfg: dict, media_dir: Path,
                         attempts: list) -> dict:
    """用真实浏览器加载页面并捕获媒体地址。

    实测中这是抖音当前唯一稳定可用的通道：不伪造请求、不提取 cookie，
    而是让真实 Chrome 以正常用户身份播放，再取用页面加载到的分轨地址。

    media_mode=audio 时只下音频轨（实测 7.06 MB → 1.46 MB，省约 79%）；
    文案任务不需要画面，默认走这条。
    """
    try:
        from dv_browser import capture, download as browser_download
    except Exception as exc:  # noqa: BLE001
        attempts.append({"via": "browser-capture", "ok": False,
                         "reason": "模块不可用：{0}".format(exc)})
        return {"ok": False, "reason": "模块不可用：{0}".format(exc)}

    page_url = _canonical_page_url(state)
    if not page_url:
        attempts.append({"via": "browser-capture", "ok": False, "reason": "缺少可用的页面地址"})
        return {"ok": False, "reason": "缺少可用的页面地址"}

    cap = capture(page_url, wait=cfg["download"].get("browser_wait_sec", 30))
    entry = {"via": "browser-capture", "ok": bool(cap.get("ok")),
             "reason": cap.get("reason", ""),
             "title": cap.get("title", ""),
             "has_audio_track": bool(cap.get("audio_url"))}
    attempts.append(entry)
    if not cap.get("ok"):
        return cap

    audio_only = str(cfg["download"].get("media_mode", "audio")).lower() == "audio"
    dest = media_dir / "audio.m4a"
    dl = {"ok": False, "reason": "未尝试"}
    if audio_only and cap.get("audio_url"):
        dl = browser_download(cap["audio_url"], "", dest)
        entry["media_mode"] = "audio-only"
        if not dl.get("ok"):
            # 音频轨失败 → 回退完整音视频
            log("仅音频轨下载失败，回退完整音视频", "WARN")
            dest = media_dir / "video.mp4"
            dl = browser_download(cap.get("video_url", ""), cap.get("audio_url", ""), dest)
            entry["media_mode"] = "av（音频轨失败后回退）"
    else:
        dest = media_dir / "video.mp4"
        dl = browser_download(cap.get("video_url", ""), cap.get("audio_url", ""), dest)
        entry["media_mode"] = "av"

    entry["download_ok"] = bool(dl.get("ok"))
    entry["download_reason"] = dl.get("reason", "")
    entry["bytes"] = dl.get("bytes")
    if not dl.get("ok"):
        return {"ok": False, "reason": dl.get("reason", "浏览器下载失败")}

    probe = probe_media(dest, cfg)
    entry["probe"] = probe
    if not probe["ok"]:
        return {"ok": False, "reason": "下载文件不可解码：{0}".format(probe.get("reason"))}

    state["artifacts"]["media_path"] = str(dest)
    state["artifacts"]["media_probe"] = probe
    state["artifacts"]["media_mode"] = entry.get("media_mode")
    _cleanup_stale_media(media_dir, keep={dest.name})
    # 页面标题来自视频本身，比分享文本更完整（含全部话题标签），优先采用；
    # 但若抓到的是平台通用标题（说明页面被重定向了），则保留原值
    page_title = _clean_page_title(cap.get("title", ""))
    if page_title and page_title not in GENERIC_PAGE_TITLES:
        state["title"] = page_title
    if not state.get("duration_sec") and cap.get("duration"):
        try:
            state["duration_sec"] = round(float(cap["duration"]), 2)
        except (TypeError, ValueError):
            pass
    if not state.get("duration_sec") and probe.get("duration_sec"):
        state["duration_sec"] = probe["duration_sec"]
    if not probe.get("duration_sec"):
        probe["duration_sec"] = state.get("duration_sec")
    state["text_source"] = "在线视频语音转写"
    return {"ok": True, "path": str(dest), "probe": probe,
            "via": "browser-capture", "attempts": attempts}


def download_douyin(state: dict, cfg: dict, media_dir: Path) -> dict:
    """按「直连 → 浏览器捕获 → yt-dlp」顺序尝试获取媒体。"""
    media_dir.mkdir(parents=True, exist_ok=True)
    dest = media_dir / "video.mp4"
    referer = state.get("artifacts", {}).get("final_url") or "https://www.douyin.com/"
    attempts = []

    candidates = _candidate_play_urls(state, cfg)
    for index, url in enumerate(candidates[:3]):
        clean = url.replace("playwm", "play")
        res = _download_stream(clean, dest, cfg, referer=referer)
        probe = probe_media(dest, cfg) if res.get("ok") else None
        attempts.append({"via": "direct[{0}]".format(index), "ok": bool(res.get("ok")),
                         "reason": res.get("reason", ""),
                         "probe": probe})
        if res.get("ok") and probe and probe["ok"]:
            state["artifacts"]["media_path"] = str(dest)
            state["artifacts"]["media_probe"] = probe
            if not state.get("duration_sec") and probe.get("duration_sec"):
                state["duration_sec"] = probe["duration_sec"]
            state["text_source"] = "在线视频语音转写"
            return {"ok": True, "path": str(dest), "probe": probe,
                    "via": "douyin-direct", "attempts": attempts}
        if dest.exists():
            try:
                dest.unlink()
            except OSError:
                pass

    log("直连未命中，改用真实浏览器捕获媒体地址", "WARN")
    bres = _try_browser_capture(state, cfg, media_dir, attempts)
    if bres.get("ok"):
        return bres

    log("浏览器捕获未成功，尝试 yt-dlp 兜底", "WARN")
    res = _try_ytdlp(state, cfg, dest)
    probe = probe_media(dest, cfg) if res.get("ok") and dest.exists() else None
    attempts.append({"via": "yt-dlp", "ok": bool(res.get("ok")),
                     "reason": res.get("reason", ""), "probe": probe})
    if res.get("ok") and probe and probe["ok"]:
        state["artifacts"]["media_path"] = str(dest)
        state["artifacts"]["media_probe"] = probe
        if not state.get("duration_sec") and probe.get("duration_sec"):
            state["duration_sec"] = probe["duration_sec"]
        state["text_source"] = "在线视频语音转写"
        return {"ok": True, "path": str(dest), "probe": probe,
                "via": "yt-dlp", "attempts": attempts}
    if dest.exists():
        try:
            dest.unlink()
        except OSError:
            pass

    state["artifacts"]["download_attempts"] = attempts
    reasons = "; ".join("{0}: {1}".format(a["via"], a["reason"]) for a in attempts if a["reason"])
    hint = _blocked_hint(reasons)
    reason = hint or "全部下载通道失败"
    return {"ok": False, "reason": "{0}（{1}）".format(reason, reasons[:400]),
            "attempts": attempts}


# --------------------------------------------------------------------------
# 顶层入口
# --------------------------------------------------------------------------
def acquire_media(state: dict, cfg: dict) -> dict:
    """获取媒体并校验。成功后 state.stage = MEDIA_READY。"""
    tdir = Path(state["artifacts"].get("task_dir") or "")
    media_dir = tdir / "media"
    kind = state.get("source_kind")

    if kind == "local_file":
        result = import_local(state, cfg, state["source"], media_dir)
    else:
        result = download_douyin(state, cfg, media_dir)

    if not result.get("ok"):
        state_error(state, "download", result.get("reason", "未知原因"))
        save_state(state, cfg)
        return result

    probe = result.get("probe") or {}
    if not probe.get("has_audio"):
        state_warning(state, "audio", "媒体容器可解码但未检测到音频轨，后续无法转写人声")
    state["stage"] = "MEDIA_READY"
    state["artifacts"]["acquire_via"] = result.get("via", "local_file")
    save_state(state, cfg)
    return result
