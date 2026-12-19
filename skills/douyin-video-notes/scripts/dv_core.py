# -*- coding: utf-8 -*-
"""douyin-video-notes 核心工具层。

职责：路径解析、配置加载、任务状态机、原子写入、去重索引、日志。
仅依赖标准库，可被所有子脚本安全导入。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

CST = timezone(timedelta(hours=8))
SKILL_NAME = "douyin-video-notes"
DISPLAY_NAME = "抖音视频文案与总结"

# 流程阶段（state.stage）
STAGES = [
    "PENDING",        # 已建任务，未取到链接元数据
    "LINK_RESOLVED",  # 链接已展开，video_id/meta 已尝试解析
    "MEDIA_READY",    # 媒体已落盘并通过可解码校验
    "TRANSCRIBED",    # 已产出转写（TXT/SRT/JSON）
    "AI_ENRICHED",    # 已写入会话侧清洗与总结结果
    "SAVED",          # 已写入 Excel / Markdown / JSON
    "SYNCED",         # 已同步外部出口
]

# 对外处理状态（Excel「处理状态」列）
STATUS_OK = "已完成"
STATUS_PARTIAL = "部分完成"
STATUS_FAILED = "失败"
STATUS_NO_SPEECH = "无人声"
STATUS_PENDING_SYNC = "待同步"
STATUS_BLOCKED = "受限"

EXCEL_COLUMNS = [
    ("处理时间", 19),
    ("视频ID", 22),
    ("作者", 18),
    ("标题", 40),
    ("来源链接", 38),
    ("时长", 12),
    ("文字来源", 14),
    ("摘要", 60),
    ("核心观点", 48),
    ("处理状态", 14),
    ("错误原因", 30),
    ("完整文案路径", 40),
    ("报告路径", 40),
    ("飞书同步状态", 14),
    ("Notion同步状态", 14),
]

# 以这些字符开头的文本写入 Excel 时会被当成公式，必须转义
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


# --------------------------------------------------------------------------
# stdout / 基础
# --------------------------------------------------------------------------
def ensure_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def ts_now() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")


def ts_compact() -> str:
    return datetime.now(CST).strftime("%Y%m%d-%H%M%S")


def log(message: str, level: str = "INFO") -> None:
    """日志统一写 stderr，保证 stdout 只承载机器可解析的 JSON。"""
    line = "[{0}] [{1}] {2}".format(ts_now(), level, message)
    print(line, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------
# 路径
# --------------------------------------------------------------------------
def skill_root() -> Path:
    """技能安装根目录（scripts 的上一级）。"""
    return Path(__file__).resolve().parent.parent


def assets_dir() -> Path:
    return skill_root() / "assets"


def default_workdir() -> Path:
    """默认工作目录 D:\\VideoNotes；D 盘不存在时退回用户文档目录。"""
    if os.name == "nt":
        drive = Path("D:/")
        try:
            if drive.exists():
                return drive / "VideoNotes"
        except OSError:
            pass
        return Path.home() / "Documents" / "VideoNotes"
    return Path.home() / "VideoNotes"


def load_config() -> dict:
    """加载实际配置：工作目录 config/config.json > assets 示例 > 内置默认。"""
    cfg_path = _config_path()
    cfg = _builtin_config()
    example = assets_dir() / "config.example.json"
    if example.exists() and not cfg_path.exists():
        # 首次运行：把示例复制为实际配置
        try:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception:
            pass
    if cfg_path.exists():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = _deep_merge(cfg, loaded)
        except Exception as exc:
            log("配置文件解析失败，改用内置默认：{0!r}".format(exc), "WARN")
    _apply_env_overrides(cfg)
    return cfg


def _config_path() -> Path:
    env_dir = os.environ.get("DV_WORKDIR")
    base = Path(env_dir) if env_dir else default_workdir()
    return base / "config" / "config.json"


def _builtin_config() -> dict:
    return {
        "workdir": str(default_workdir()),
        # 默认只产出一份简洁 TXT；Excel 汇总表改为按需开启
        "output": {
            "format": "text",              # text | text+excel | all
            "dir": "out",
            "keep_task_artifacts": True,   # 任务目录内保留 cleaned.md / notes.json / report.md
        },
        "excel": {"enabled": False, "filename": "抖音视频文案与总结.xlsx"},
        "transcribe": {
            "engine": "faster-whisper",
            "model": "small",
            "fallback_models": ["base", "tiny"],
            "device": "cpu",
            "compute_type": "int8",
            "language": "zh",
            "beam_size": 1,
            "vad_filter": True,
            "keep_wav": False,
            "min_free_mem_mb": 100,
            "model_dir": "models/whisper",
        },
        "download": {
            "timeout_sec": 60,
            "max_duration_sec": 3600,
            "max_filesize_mb": 900,
            "user_agent_mobile": (
                "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
            ),
            "user_agent_desktop": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "cookies_file": "",
            "cookies_from_browser": "",
            "browser_wait_sec": 30,
            "browser_headed": False,
            # audio = 只下音频轨（实测省约 79% 流量，文案任务够用）
            # video = 下完整音视频（需要留存视频时改这里）
            "media_mode": "audio",
        },
        "limits": {"max_urls_per_batch": 10, "max_local_filesize_mb": 900},
        "retry": {"max_retries": 2},
        "sync": {
            "feishu": {
                "enabled": False,
                "base_url": "https://open.feishu.cn/open-apis",
                "app_id": "",
                "app_secret": "",
                "app_token": "",
                "table_id": "",
            },
            "notion": {
                "enabled": False,
                "base_url": "https://api.notion.com/v1",
                "api_version": "2022-06-28",
                "token": "",
                "database_id": "",
            },
        },
    }


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _apply_env_overrides(cfg: dict) -> None:
    """凭证只通过环境变量或本地配置文件读取，绝不写入技能正文/报告/日志。"""
    feishu = cfg.setdefault("sync", {}).setdefault("feishu", {})
    feishu["app_id"] = os.environ.get("DV_FEISHU_APP_ID", feishu.get("app_id", ""))
    feishu["app_secret"] = os.environ.get("DV_FEISHU_APP_SECRET", feishu.get("app_secret", ""))
    feishu["app_token"] = os.environ.get("DV_FEISHU_APP_TOKEN", feishu.get("app_token", ""))
    feishu["table_id"] = os.environ.get("DV_FEISHU_TABLE_ID", feishu.get("table_id", ""))
    notion = cfg.setdefault("sync", {}).setdefault("notion", {})
    notion["token"] = os.environ.get("DV_NOTION_TOKEN", notion.get("token", ""))
    notion["database_id"] = os.environ.get("DV_NOTION_DATABASE_ID", notion.get("database_id", ""))
    if os.environ.get("DV_WORKDIR"):
        cfg["workdir"] = os.environ["DV_WORKDIR"]


def workdir(cfg: dict | None = None) -> Path:
    cfg = cfg or load_config()
    configured = str(cfg.get("workdir") or "").strip()
    if not configured:
        return default_workdir()
    target = Path(configured)
    # 配置里写死的工作目录所在盘不存在时（换了机器、没有 D 盘），
    # 退回 default_workdir()，而不是让后续 mkdir 硬失败。
    if target.drive and not Path(target.drive + os.sep).exists():
        log("工作目录 {0} 所在盘不存在，退回默认目录 {1}".format(
            target, default_workdir()), "WARN")
        return default_workdir()
    return target


def wpaths(cfg: dict | None = None) -> dict:
    """工作目录下所有标准路径。"""
    root = workdir(cfg)
    cfg = cfg or load_config()
    return {
        "root": root,
        "config": root / "config",
        "tasks": root / "data" / "tasks",
        "index": root / "data" / "index",
        "out": root / "out",
        "logs": root / "logs",
        "models": root / (cfg.get("transcribe", {}).get("model_dir", "models/whisper")),
        "bin": root / "bin",
        "cache": root / "data" / "cache",
    }


def ensure_dirs(cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    paths = wpaths(cfg)
    for key in ("config", "tasks", "index", "out", "logs", "models", "bin", "cache"):
        paths[key].mkdir(parents=True, exist_ok=True)
    return paths


# --------------------------------------------------------------------------
# 原子写入 / 读取
# --------------------------------------------------------------------------
def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp{0}".format(os.getpid()))
    with open(tmp, "w", encoding=encoding, newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(str(tmp), str(path))


def atomic_write_json(path: Path, obj) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp{0}".format(os.getpid()))
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(str(tmp), str(path))


_T2S_CONVERTER = None


def to_simplified(text):
    """将繁体中文字转换为简体，用于归一化 Whisper 等转写引擎的繁简混杂输出。

    仅在 opencc 可用时转换；不可用时原样返回，不影响主流程。
    """
    if not text:
        return text
    global _T2S_CONVERTER
    if _T2S_CONVERTER is None:
        try:
            from opencc import OpenCC
            _T2S_CONVERTER = OpenCC("t2s")
        except Exception:
            _T2S_CONVERTER = False
    if _T2S_CONVERTER is False:
        return text
    try:
        return _T2S_CONVERTER.convert(text)
    except Exception:
        return text


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def append_jsonl(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list:
    rows = []
    p = Path(path)
    if not p.exists():
        return rows
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def safe_slug(text: str, fallback: str = "item", limit: int = 40) -> str:
    """生成文件名安全的短串（保留中文）。"""
    cleaned = []
    for ch in str(text or ""):
        if ch in '\\/:*?"<>|\r\n\t#!&()[]{}':
            cleaned.append("_")
        else:
            cleaned.append(ch)
    out = "".join(cleaned).strip().strip(".")
    out = "_".join(out.split())
    out = re.sub(r"_{2,}", "_", out).strip("_")
    if not out:
        out = fallback
    return out[:limit]


# --------------------------------------------------------------------------
# 任务状态
# --------------------------------------------------------------------------
def new_task_id() -> str:
    return "{0}-{1}".format(ts_compact(), uuid.uuid4().hex[:6])


def task_dir(task_id: str, cfg: dict | None = None) -> Path:
    return wpaths(cfg)["tasks"] / task_id


def new_state(task_id: str, source: str, source_kind: str) -> dict:
    return {
        "task_id": task_id,
        "source": source,
        "source_kind": source_kind,  # url | local_file
        "stage": "PENDING",
        "status": "运行中",
        "video_id": "",
        "author": "",
        "title": "",
        "duration_sec": None,
        "text_source": "",
        "created_at": ts_now(),
        "updated_at": ts_now(),
        "attempts": {},
        "errors": [],
        "warnings": [],
        "artifacts": {},
        "sync": {"feishu": "未配置", "notion": "未配置"},
    }


def save_state(state: dict, cfg: dict | None = None) -> Path:
    state["updated_at"] = ts_now()
    path = task_dir(state["task_id"], cfg) / "state.json"
    atomic_write_json(path, state)
    return path


def load_state(task_id: str, cfg: dict | None = None) -> dict | None:
    path = task_dir(task_id, cfg) / "state.json"
    return read_json(path)


def set_stage(state: dict, stage: str) -> None:
    if stage not in STAGES:
        log("未知阶段 {0}，按原样记录".format(stage), "WARN")
    state["stage"] = stage
    save_state(state)


def state_error(state: dict, step: str, reason: str) -> None:
    state.setdefault("errors", []).append(
        {"step": step, "reason": reason, "at": ts_now()}
    )


def state_warning(state: dict, step: str, note: str) -> None:
    state.setdefault("warnings", []).append(
        {"step": step, "note": note, "at": ts_now()}
    )


def bump_attempt(state: dict, step: str) -> int:
    attempts = state.setdefault("attempts", {})
    attempts[step] = int(attempts.get(step, 0)) + 1
    return attempts[step]


# --------------------------------------------------------------------------
# 去重索引
# --------------------------------------------------------------------------
def registry_path(cfg: dict | None = None) -> Path:
    return wpaths(cfg)["index"] / "registry.json"


def load_registry(cfg: dict | None = None) -> dict:
    data = read_json(registry_path(cfg), default=None)
    if not isinstance(data, dict):
        data = {"by_video_id": {}, "by_hash": {}, "updated_at": ts_now()}
    data.setdefault("by_video_id", {})
    data.setdefault("by_hash", {})
    return data


def save_registry(reg: dict, cfg: dict | None = None) -> None:
    reg["updated_at"] = ts_now()
    atomic_write_json(registry_path(cfg), reg)


def lookup_existing(cfg: dict, video_id: str = "", content_hash: str = "") -> dict | None:
    """按 video_id 优先、内容哈希兜底查找历史任务。"""
    reg = load_registry(cfg)
    if video_id and video_id in reg["by_video_id"]:
        return reg["by_video_id"][video_id]
    if content_hash and content_hash in reg["by_hash"]:
        return reg["by_hash"][content_hash]
    return None


def register_task(cfg: dict, video_id: str, content_hash: str, task_id: str,
                  excel_row: int | None = None) -> None:
    reg = load_registry(cfg)
    entry = {"task_id": task_id, "excel_row": excel_row, "updated_at": ts_now()}
    if video_id:
        reg["by_video_id"][video_id] = dict(entry, video_id=video_id)
    if content_hash:
        reg["by_hash"][content_hash] = dict(entry, content_hash=content_hash)
    save_registry(reg, cfg)


# --------------------------------------------------------------------------
# Excel 文本安全处理
# --------------------------------------------------------------------------
def excel_safe_text(value) -> str:
    """外部文本按普通文本写入，避免被识别为公式。"""
    if value is None:
        return ""
    text = str(value)
    if text.startswith(FORMULA_PREFIXES):
        return "'" + text
    return text


def get_ffmpeg() -> tuple:
    """返回 (ffmpeg_path, source_note)。优先 imageio-ffmpeg，再退回 PATH / 工作目录 bin。"""
    try:
        import imageio_ffmpeg  # type: ignore
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return str(exe), "imageio-ffmpeg"
    except Exception:
        pass
    import shutil
    for name in ("ffmpeg", "ffmpeg.exe"):
        found = shutil.which(name)
        if found:
            return found, "PATH"
    local = default_workdir() / "bin" / "ffmpeg.exe"
    if local.exists():
        return str(local), "workdir-bin"
    return "", "missing"


def available_mem_mb() -> float:
    """可用物理内存（MB）；探测失败返回 -1。"""
    if os.name != "nt":
        return -1.0
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return round(stat.ullAvailPhys / (1024 * 1024), 1)
    except Exception:
        pass
    return -1.0


def retry_call(func, attempts: int = 3, delay: float = 2.0, on_retry=None):
    """临时错误最多自动重试两次（即最多 3 次尝试）。"""
    last = None
    for index in range(max(1, attempts)):
        try:
            return func(), None
        except Exception as exc:  # noqa: BLE001
            last = exc
            if on_retry:
                on_retry(index + 1, exc)
            if index < attempts - 1:
                time.sleep(delay)
    return None, last
