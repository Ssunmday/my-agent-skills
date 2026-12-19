# -*- coding: utf-8 -*-
"""输入解析层：从任意文本中提取链接、展开短链、解析抖音视频元数据。

原则：拿不到的字段一律留空，禁止猜测。
"""
from __future__ import annotations

import json
import re

from dv_core import (  # noqa: I001
    log,
    new_task_id,
    new_state,
    save_state,
    state_error,
    state_warning,
    task_dir,
)

URL_RE = re.compile(r"https?://[^\s\u4e00-\u9fff\u3000-\u303f！？。，、；：“”‘’（）【】《》]+")
TRAILING = ".,;:!?)]}>，。；：！？）】》\"'"

AUTHOR_RE = re.compile(r"【(.+?)的(?:作品|视频|主页|日常)】")
TITLE_AFTER_BRACKET_RE = re.compile(r"【[^】]*】(?:的(?:作品|视频))?\s*[:：]?\s*([^h]*)")

VIDEO_ID_PATTERNS = [
    re.compile(r"/(?:video|note|share/video)/(\d{6,})"),
    re.compile(r"[?&]modal_id=(\d{6,})"),
    re.compile(r"[?&]vid=(\d{6,})"),
    re.compile(r"aweme_id=(\d{6,})"),
]


# --------------------------------------------------------------------------
# 链接提取
# --------------------------------------------------------------------------
def extract_urls(text: str) -> list:
    """从任意分享文本中提取 URL，去重并保持出现顺序。"""
    if not text:
        return []
    found = []
    seen = set()
    for raw in URL_RE.findall(text):
        url = raw.rstrip(TRAILING)
        if url and url not in seen:
            seen.add(url)
            found.append(url)
    return found


def is_douyin_url(url: str) -> bool:
    lowered = (url or "").lower()
    return ("douyin.com" in lowered) or ("iesdouyin.com" in lowered)


def douyin_video_id(url: str) -> str:
    """尽量从 URL 提取视频 ID；提不到返回空串，不猜。"""
    if not url:
        return ""
    for pattern in VIDEO_ID_PATTERNS:
        match = pattern.search(url)
        if match:
            return match.group(1)
    return ""


def author_and_title_from_text(text: str) -> tuple:
    """从抖音分享文案中提取「作者 / 标题」；提取不到返回空串。"""
    author = ""
    title = ""
    if not text:
        return author, title
    match = AUTHOR_RE.search(text)
    if match:
        author = match.group(1).strip()
    # 标题 = 【】之后、链接之前的文本
    for line in text.splitlines():
        if "http" in line:
            head = line.split("http")[0]
        else:
            head = line
        head = AUTHOR_RE.sub("", head)
        # 去掉抖音分享口令噪音（如 "9.79 :5pm oqe:/ j@c.an 12/20"）：
        # 仅当第一个中文之前出现口令特征符号时才截断，避免误伤 "iPhone 15 评测" 这类真标题
        cjk = re.search(r"[\u4e00-\u9fff]", head)
        if cjk:
            prefix = head[:cjk.start()]
            if prefix and (":/" in prefix or "@" in prefix):
                # 回溯保留紧邻标题的数字（可跨空格），
                # 避免把「20 种…」「7种…」切成「种…」
                back = cjk.start()
                while back > 0 and head[back - 1].isspace():
                    back -= 1
                while back > 0 and (head[back - 1].isdigit() or head[back - 1] in ".%"):
                    back -= 1
                while back > 0 and head[back - 1].isspace():
                    back -= 1
                head = head[back:]
        # 去掉固定的口令短语
        head = re.sub(r"(复制打开抖音|打开Dou音搜索|直接观看视频|复制此链接|看看|查看)",
                      " ", head)
        # 去掉开头的分享进度数字（如「9.48」）。
        # 这里必须要求数字后面跟空格或标点，否则会把「7种量化策略」的 7 误删。
        head = re.sub(r"^[\d.]+[\s，,、:：]+", "", head)
        # 清理残留的孤立标点与多余空白
        head = re.sub(r"[\s，,、:：;；]+", " ", head)
        head = head.strip(" -—_。")
        if len(head) > len(title):
            title = head
    return author.strip(), title.strip()[:200]


# --------------------------------------------------------------------------
# 短链展开
# --------------------------------------------------------------------------
def resolve_url(url: str, cfg: dict) -> dict:
    """展开短链，记录原始链接、最终链接与跳转链。失败时返回 error。"""
    result = {
        "original": url,
        "final": url,
        "chain": [],
        "status": 0,
        "error": "",
        "ok": False,
    }
    try:
        import requests
    except Exception as exc:  # noqa: BLE001
        result["error"] = "requests 不可用：{0}".format(exc)
        return result

    ua = cfg["download"]["user_agent_mobile"]
    headers = {"User-Agent": ua, "Accept-Language": "zh-CN,zh;q=0.9"}
    try:
        resp = requests.get(url, headers=headers, allow_redirects=True,
                            timeout=cfg["download"]["timeout_sec"])
        result["status"] = resp.status_code
        result["final"] = resp.url
        result["chain"] = [h.headers.get("Location", "") for h in resp.history
                           if h.headers.get("Location")]
        result["ok"] = resp.status_code < 400
        if not result["ok"]:
            result["error"] = "HTTP {0}".format(resp.status_code)
        # 保存分享页正文，供元数据解析复用
        result["_html"] = resp.text if resp.text else ""
    except Exception as exc:  # noqa: BLE001
        result["error"] = "{0}: {1}".format(type(exc).__name__, exc)
    return result


# --------------------------------------------------------------------------
# 抖音分享页元数据（尽力而为，缺失留空）
# --------------------------------------------------------------------------
def parse_router_data(html: str) -> dict:
    """从分享页 window._ROUTER_DATA 提取 videoInfoRes。失败返回空 dict。"""
    if not html:
        return {}
    match = re.search(r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*;?\s*</script>",
                      html, re.S)
    payload = None
    if match:
        try:
            payload = json.loads(match.group(1))
        except Exception:
            payload = None
    if payload is None:
        match = re.search(r"window\._ROUTER_DATA\s*=\s*(\{.+?\})\s*;", html, re.S)
        if match:
            try:
                payload = json.loads(match.group(1))
            except Exception:
                payload = None
    if not isinstance(payload, dict):
        return {}
    return _dig_video_info(payload)


def _dig_video_info(node) -> dict:
    """在 ROUTER_DATA 中深度搜索 item_list / aweme_detail 结构。"""
    if isinstance(node, dict):
        if "item_list" in node and isinstance(node["item_list"], list) and node["item_list"]:
            return node["item_list"][0] if isinstance(node["item_list"][0], dict) else {}
        if "aweme_detail" in node and isinstance(node["aweme_detail"], dict):
            return node["aweme_detail"]
        for value in node.values():
            found = _dig_video_info(value)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _dig_video_info(item)
            if found:
                return found
    return {}


def meta_from_item(item: dict) -> dict:
    """把抖音 item 结构映射为统一元数据字段。缺失即留空。"""
    meta = {
        "video_id": "",
        "author": "",
        "title": "",
        "duration_sec": None,
        "play_urls": [],
        "cover": "",
    }
    if not isinstance(item, dict) or not item:
        return meta
    meta["video_id"] = str(item.get("aweme_id") or item.get("awemeId") or "")
    author = item.get("author") or {}
    if isinstance(author, dict):
        meta["author"] = str(author.get("nickname") or author.get("unique_id") or "")
    meta["title"] = str(item.get("desc") or "")
    duration = item.get("duration") or item.get("video_duration")
    if isinstance(duration, (int, float)) and duration > 0:
        # 抖音 duration 单位毫秒
        meta["duration_sec"] = round(float(duration) / 1000.0, 2)
    video = item.get("video") or {}
    if isinstance(video, dict):
        for key in ("play_addr", "play_addr_h264", "play_addr_265", "download_addr"):
            addr = video.get(key)
            if isinstance(addr, dict):
                urls = addr.get("url_list") or []
                for url in urls:
                    if url and url not in meta["play_urls"]:
                        meta["play_urls"].append(url)
        cover = video.get("cover") or {}
        if isinstance(cover, dict):
            urls = cover.get("url_list") or []
            meta["cover"] = urls[0] if urls else ""
    return meta


def enrich_meta_from_html(html: str) -> dict:
    return meta_from_item(parse_router_data(html))


# --------------------------------------------------------------------------
# 顶层：把一段输入变成任务
# --------------------------------------------------------------------------
def build_tasks(text: str, cfg: dict) -> tuple:
    """把用户输入解析为任务列表。返回 (tasks, notes)。

    - 输入含 URL：每个 URL 一个任务
    - 输入是无 URL 的本地路径：每个路径一个任务
    """
    tasks = []
    notes = []
    urls = extract_urls(text)

    if urls:
        author, title = author_and_title_from_text(text)
        if len(urls) > cfg["limits"]["max_urls_per_batch"]:
            notes.append("本次输入 {0} 个链接，超过单批上限 {1}，仅处理前 {1} 个。".format(
                len(urls), cfg["limits"]["max_urls_per_batch"]))
            urls = urls[: cfg["limits"]["max_urls_per_batch"]]

        for url in urls:
            task_id = new_task_id()
            state = new_state(task_id, url, "url")
            state["artifacts"]["task_dir"] = str(task_dir(task_id, cfg))
            state["title"] = title
            state["author"] = author
            resolved = resolve_url(url, cfg)
            state["artifacts"]["original_url"] = url
            state["artifacts"]["final_url"] = resolved["final"]
            state["artifacts"]["redirect_chain"] = resolved["chain"]
            if resolved["ok"]:
                state["stage"] = "LINK_RESOLVED"
                vid = douyin_video_id(resolved["final"]) or douyin_video_id(url)
                if vid:
                    state["video_id"] = vid
                if is_douyin_url(resolved["final"]):
                    meta = enrich_meta_from_html(resolved.get("_html", ""))
                    if meta.get("video_id") and not state["video_id"]:
                        state["video_id"] = meta["video_id"]
                    for key in ("author", "title", "duration_sec"):
                        if meta.get(key) and not state.get(key):
                            state[key] = meta[key]
                    if meta.get("play_urls"):
                        state["artifacts"]["candidate_play_urls"] = meta["play_urls"]
                else:
                    state_warning(state, "resolve", "链接展开后不是抖音域名：{0}".format(
                        resolved["final"]))
            else:
                state_error(state, "resolve", resolved["error"])
                state["status"] = "受限"
            if not resolved.get("_html"):
                state_warning(state, "meta", "未取到分享页正文，作者/标题/时长可能为空")
            save_state(state, cfg)
            tasks.append(state)

    if not tasks:
        notes.append("输入中未发现可识别的链接，也未发现本地文件路径。")

    return tasks, notes


def build_local_task(path: str, cfg: dict) -> dict:
    """为本地 MP4/音频文件建立任务。"""
    task_id = new_task_id()
    state = new_state(task_id, str(path), "local_file")
    state["stage"] = "LINK_RESOLVED"
    state["artifacts"]["task_dir"] = str(task_dir(task_id, cfg))
    state["artifacts"]["local_file"] = str(path)
    state["text_source"] = "本地文件转写"
    save_state(state, cfg)
    return state
