#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HyperFrames 本地 CLI 渲染与验收入口脚本

所属模块：talking-head-editing/scripts
职责边界：沿用统一入口架构与 CASES 错误契约，封装官方 hyperframes@0.8.26 CLI 的自动发现与按需缓存安装、
          字体冻结校验、单机渲染锁、媒体与 Alpha 实帧验收，以及入场/稳态/退场本地审图拼图生成。
关键副作用：缺失 hyperframes CLI 时在缓存目录执行 npm install hyperframes@0.8.26；
          向目标输出路径原子写入视频文件及状态回执，并在任务目录写入审图拼图。
"""

import argparse
import contextlib
try:
    import fcntl
except ImportError:
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
import review_upload  # noqa: E402

LOGGER = logging.getLogger("TalkingHeadHyperFrame")
if not LOGGER.handlers:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    LOGGER.addHandler(handler)
LOGGER.setLevel(logging.INFO)

FONTS_HELPER = SCRIPTS_DIR / "hyperframes_fonts.py"
HYPERFRAMES_PKG = "hyperframes@0.8.26"
DEFAULT_TOOLS_DIR = Path.home() / ".cache" / "db-talking-head-hyperframes"

# 统一错误与状态语义，供调用方按稳定错误码恢复
CASES = {
    "MEDIA_READY": ("ready", "ready", "动效视频已通过本地 HyperFrames 渲染与技术校验，可用于合成。", "use_artifact", "先按 review_instructions 审查动效拼图，确认无裁切和透明边问题后再进入合层。"),
    "DEPENDENCIES_READY": ("ready", "ready", "全部动效产物已通过校验，可进入最终合成。", "compose", "复用清单中的有效产物，不重复渲染未变动的动效。"),
    "INVALID_ARGUMENT": ("needs_action", "input", "命令参数不完整或取值不合法。", "fix_parameters", "执行 --help 核对参数后重试。"),
    "INPUT_MISSING": ("needs_action", "input", "工程目录或 index.html 不存在。", "fix_input", "检查模板路径，确认根目录包含 index.html 后重试。"),
    "FONT_CHECK_FAILED": ("needs_action", "pack", "模板字体冻结校验未通过。", "fix_fonts", "检查 fonts-manifest.json 与被修改的字体声明后重试。"),
    "LOCK_BUSY": ("waiting", "lock", "当前已有本地 HyperFrames 渲染任务正在运行。", "wait_and_retry", "等待正在运行的渲染任务完成后再重试，避免并发打满 CPU。"),
    "DEPENDENCY_MISSING": ("needs_action", "environment", "缺少 Node.js/npm、FFmpeg/FFprobe、Chromium 或 hyperframes CLI 安装失败。", "check_environment", "核对运行环境、npm 源与 --browser 路径后重试。"),
    "RENDER_FAILED": ("failed", "render", "本地 HyperFrames CLI 渲染执行失败。", "review_render_failure", "根据返回的错误详情修复模板脚本或参数后重试。"),
    "ALPHA_INVALID": ("failed", "verify", "透明通道校验失败（缺少 Alpha 或整帧全透明）。", "fix_alpha_or_timeline", "核对 --alpha、输出格式（webm/mov）以及模板在采样时刻的可见性。"),
    "METADATA_MISMATCH": ("needs_action", "verify", "成品视频尺寸、帧率或时长与预期不符。", "check_render_settings", "核对 --width/--height/--fps/--duration 与模板配置。"),
    "OUTPUT_CONFLICT": ("needs_action", "input", "输出路径与输入目录冲突。", "fix_path", "为输出视频指定独立路径。"),
}


class HelperIssue(Exception):
    """带稳定错误码的业务异常。"""

    def __init__(self, code, details=None, message=None):
        status, stage, default_msg, next_action, instructions = CASES.get(
            code, ("failed", "operation", "未知错误。", "inspect", "查看详细错误并重试。")
        )
        super().__init__(message or default_msg)
        self.code = code
        self.payload = {
            "ok": False,
            "status": status,
            "stage": stage,
            "code": code,
            "message": message or default_msg,
            "next_action": next_action,
            "instructions": instructions,
            "details": details or {},
        }


def file_sha256(path):
    """计算文件 SHA-256 摘要。"""
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@contextlib.contextmanager
def render_lock(lock_path):
    """单机渲染文件锁，兼容 Unix 与 Windows，防止多动效并发渲染打满 CPU。"""
    lock_file = Path(lock_path)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_file.open("a+b")
    try:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        elif msvcrt is not None:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    except (BlockingIOError, OSError) as exc:
        fh.close()
        raise HelperIssue("LOCK_BUSY", {"lock_file": str(lock_file)}) from exc
    try:
        yield
    finally:
        try:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            elif msvcrt is not None:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            fh.close()


def find_browser(requested=None):
    """自动探测沙箱或本机可用的 Chromium / Chrome / Edge 可执行文件。"""
    if requested:
        p = Path(requested).resolve()
        if not (p.is_file() and (os.name == "nt" or os.access(p, os.X_OK))):
            raise HelperIssue("DEPENDENCY_MISSING", {"browser": str(p)}, "指定的浏览器路径不可执行。")
        return str(p)
    candidates = [
        os.environ.get("HYPERFRAMES_BROWSER_PATH"),
        os.environ.get("CHROME_PATH"),
        "/opt/chromium.org/chromium/chromium-browser",
        "/opt/chromium.org/chromium/chrome",
        "/usr/bin/chromium-browser",
        "/usr/bin/chromium",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    if os.name == "nt":
        for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            root = os.environ.get(env_key)
            if root:
                candidates.append(str(Path(root) / "Google/Chrome/Application/chrome.exe"))
                candidates.append(str(Path(root) / "Chromium/Application/chrome.exe"))
                candidates.append(str(Path(root) / "Microsoft/Edge/Application/msedge.exe"))
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for cand in candidates:
        if cand and Path(cand).is_file() and (os.name == "nt" or os.access(cand, os.X_OK)):
            return str(Path(cand).resolve())
    return None


def resolve_npm_bin():
    """查找与 Node 配套的 npm 可执行文件，兼容 Windows npm.cmd。"""
    npm_names = ("npm.cmd", "npm") if os.name == "nt" else ("npm",)
    node_bin = review_upload._resolve_node_bin()
    if node_bin:
        for name in npm_names:
            sibling = Path(node_bin).parent / name
            if sibling.is_file() and (os.name == "nt" or os.access(sibling, os.X_OK)):
                return str(sibling), str(Path(node_bin).parent)
    for name in npm_names:
        found = shutil.which(name)
        if found:
            return found, str(Path(found).parent)
    return None, None


def ensure_hyperframes_cli(tools_dir):
    """
    定位或按需在缓存目录安装 hyperframes@0.8.26 CLI。
    优先顺序：系统 PATH 中的 hyperframes -> tools_dir 缓存目录 -> npm install hyperframes@0.8.26。
    """
    hf_names = ("hyperframes.cmd", "hyperframes") if os.name == "nt" else ("hyperframes",)
    for name in hf_names:
        existing = shutil.which(name)
        if existing:
            return existing, None

    tools_path = Path(tools_dir).resolve()
    bin_dir = tools_path / "node_modules" / ".bin"
    cached_bin = bin_dir / ("hyperframes.cmd" if os.name == "nt" else "hyperframes")
    if cached_bin.is_file() and (os.name == "nt" or os.access(cached_bin, os.X_OK)):
        _, node_dir = resolve_npm_bin()
        return str(cached_bin), node_dir

    npm_bin, node_dir = resolve_npm_bin()
    if not npm_bin:
        raise HelperIssue("DEPENDENCY_MISSING", {"missing": "npm"}, "未找到 npm，无法安装 hyperframes@0.8.26。")

    tools_path.mkdir(parents=True, exist_ok=True)
    LOGGER.info("🚧 [TalkingHeadHyperFrame] 首次准备官方 CLI pkg=%s prefix=%s", HYPERFRAMES_PKG, tools_path)
    env = os.environ.copy()
    if node_dir:
        env["PATH"] = f"{node_dir}{os.pathsep}{env.get('PATH', '')}"
    env.update({
        "DO_NOT_TRACK": "1",
        "HYPERFRAMES_NO_UPDATE_CHECK": "1",
        "HYPERFRAMES_NO_TELEMETRY": "1",
    })
    proc = subprocess.run(
        [npm_bin, "install", "--prefix", str(tools_path), "--no-audit", "--no-fund", HYPERFRAMES_PKG],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    if proc.returncode != 0 or not cached_bin.is_file():
        raise HelperIssue(
            "DEPENDENCY_MISSING",
            {"pkg": HYPERFRAMES_PKG, "stderr": proc.stderr[-600:], "stdout": proc.stdout[-400:]},
            f"安装 {HYPERFRAMES_PKG} 失败。",
        )
    LOGGER.info("✅ [TalkingHeadHyperFrame] 官方 CLI 就绪 bin=%s", cached_bin)
    return str(cached_bin), node_dir


def probe_video(path):
    """用 ffprobe 读取渲染成品的视频流与容器元数据。"""
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise HelperIssue("RENDER_FAILED", {"stderr": proc.stderr[-500:]}, "ffprobe 无法解析渲染产物。")
    data = json.loads(proc.stdout)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not video:
        raise HelperIssue("RENDER_FAILED", {"path": str(path)}, "渲染产物缺少视频流。")
    num, _, den = str(video.get("r_frame_rate", "30/1")).partition("/")
    fps = float(num) / float(den or 1)
    tags = video.get("tags") or {}
    return {
        "width": int(video["width"]),
        "height": int(video["height"]),
        "fps": round(fps, 4),
        "duration": float(data.get("format", {}).get("duration") or video.get("duration") or 0),
        "codec": video.get("codec_name"),
        "pix_fmt": video.get("pix_fmt"),
        "alpha_mode": tags.get("alpha_mode"),
        "bytes": Path(path).stat().st_size,
    }


def verify_alpha_frame(video_path, meta):
    """通过 FFmpeg 实帧提取 Alpha 平面，校验非全透明且确含透明通道。"""
    pix_fmt = (meta.get("pix_fmt") or "").lower()
    is_vp9 = meta.get("codec") == "vp9"
    has_alpha_fmt = any(tag in pix_fmt for tag in ("a", "rgb32", "bgra", "rgba", "argb", "abgr"))
    if not (has_alpha_fmt or is_vp9):
        raise HelperIssue("ALPHA_INVALID", {"pix_fmt": pix_fmt, "alpha_mode": meta.get("alpha_mode")},
                          f"产物不含透明通道: pix_fmt={pix_fmt}")
    sample_t = round(meta["duration"] * 0.45, 3) if meta["duration"] > 0 else 0
    cmd = ["ffmpeg", "-hide_banner", "-v", "error"]
    if is_vp9:
        cmd += ["-c:v", "libvpx-vp9"]
    cmd += [
        "-ss", str(sample_t), "-i", str(video_path),
        "-frames:v", "1", "-vf", "alphaextract,format=gray", "-f", "rawvideo", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0 or not proc.stdout:
        raise HelperIssue("ALPHA_INVALID", {"stderr": proc.stderr.decode("utf-8", "replace")[-400:]}, "无法解码透明通道。")
    raw = proc.stdout
    max_alpha = max(raw)
    min_alpha = min(raw)
    visible_pixels = sum(1 for b in raw if b > 10)
    if is_vp9 and str(meta.get("alpha_mode")) != "1" and min_alpha == 255:
        raise HelperIssue("ALPHA_INVALID", {"alpha_mode": meta.get("alpha_mode"), "min_alpha": min_alpha},
                          "VP9 WebM 未携带透明通道（alpha_mode != 1 且整帧不透明）。")
    if max_alpha == 0 or visible_pixels == 0:
        raise HelperIssue(
            "ALPHA_INVALID",
            {"sample_time": sample_t, "max_alpha": max_alpha, "visible_pixels": visible_pixels},
            f"在 {sample_t}s 处采样到全透明空白帧，请检查模板时间线或字形加载。",
        )
    return {"sample_time": sample_t, "min_alpha": min_alpha, "max_alpha": max_alpha, "visible_pixels": visible_pixels}


def build_review_sheet(video_path, meta, alpha, review_dir):
    """抽取入场、稳态、退场 4 个关键帧拼成 1 张审图（透明动效叠加灰白棋盘格底图）。"""
    review_dir.mkdir(parents=True, exist_ok=True)
    duration = max(meta["duration"], 0.1)
    ratios = [("enter", 0.12), ("hold_1", 0.40), ("hold_2", 0.65), ("exit", 0.90)]
    tiles = []
    w, h = meta["width"], meta["height"]
    for idx, (role, ratio) in enumerate(ratios, 1):
        t = min(max(0.0, duration * ratio), max(0.0, duration - 1.0 / max(meta["fps"], 1.0)))
        tile_path = review_dir / f"hf_tile_{idx:02d}.jpg"
        cmd = ["ffmpeg", "-hide_banner", "-v", "error", "-y"]
        if alpha:
            bg_in = f"color=c=0xcccccc:s={w}x{h}:d=1,geq=lum='if(mod(floor(X/24)+floor(Y/24),2),230,175)':cb=128:cr=128[bg]"
            dec = ["-c:v", "libvpx-vp9"] if meta.get("codec") == "vp9" else []
            cmd += dec + ["-ss", f"{t:.3f}", "-i", str(video_path),
                    "-filter_complex",
                    f"{bg_in};[0:v]format=rgba[fg];[bg][fg]overlay=shortest=1,"
                    f"scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2",
                    "-frames:v", "1", "-q:v", "3", str(tile_path)]
        else:
            cmd += ["-ss", f"{t:.3f}", "-i", str(video_path),
                    "-vf", "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2",
                    "-frames:v", "1", "-q:v", "3", str(tile_path)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise HelperIssue("RENDER_FAILED", {"stderr": proc.stderr[-400:]}, "抽取动效审图帧失败。")
        tiles.append({"pos": idx, "role": role, "time": round(t, 3)})

    sheet_path = review_dir / "hyperframes-review-sheet.jpg"
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(review_dir / "hf_tile_%02d.jpg"),
         "-frames:v", "1", "-vf", "tile=2x2:padding=6:margin=6:color=white", "-q:v", "3", str(sheet_path)],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise HelperIssue("RENDER_FAILED", {"stderr": proc.stderr[-400:]}, "拼接动效审图失败。")
    return {"id": f"hf-review-{Path(video_path).stem}", "file": str(sheet_path), "tiles": tiles}


def cmd_render(args):
    """通过官方 hyperframes@0.8.26 CLI 执行本地渲染、技术验收与本地审图拼图生成。"""
    project_dir = Path(args.project).resolve()
    if not (project_dir / "index.html").is_file():
        raise HelperIssue("INPUT_MISSING", {"project": str(project_dir)})

    out_path = Path(args.out).resolve()
    if out_path.is_dir() or out_path == project_dir:
        raise HelperIssue("OUTPUT_CONFLICT", {"out": str(out_path)})

    # 若工程已冻结字体清单，渲染前先校验字体未被意外篡改
    fonts_manifest = project_dir / "fonts-manifest.json"
    if fonts_manifest.is_file() and not args.skip_font_check:
        fproc = subprocess.run(
            [sys.executable, str(FONTS_HELPER), "verify", str(project_dir), "--manifest", str(fonts_manifest)],
            capture_output=True,
            text=True,
        )
        if fproc.returncode != 0:
            raise HelperIssue("FONT_CHECK_FAILED", {"stdout": fproc.stdout[-500:], "stderr": fproc.stderr[-500:]})

    fmt = args.format
    if not fmt:
        ext = out_path.suffix.lower().lstrip(".")
        if ext in {"mp4", "mov", "webm"}:
            fmt = ext
        else:
            fmt = "webm" if args.alpha else "mp4"
    if args.alpha and fmt == "mp4":
        raise HelperIssue("INVALID_ARGUMENT", {"format": fmt}, "透明通道动效不支持 mp4，请使用 webm（默认）或 mov。")

    hf_bin, node_dir = ensure_hyperframes_cli(args.tools_dir)
    browser_path = find_browser(args.browser)

    lock_file = Path(args.lock).resolve() if args.lock else out_path.parent / ".hyperframes-render.lock"
    work_dir = out_path.parent
    work_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    if node_dir:
        env["PATH"] = f"{node_dir}{os.pathsep}{env.get('PATH', '')}"
    if browser_path:
        env["HYPERFRAMES_BROWSER_PATH"] = browser_path
    env.update({
        "DO_NOT_TRACK": "1",
        "HYPERFRAMES_NO_UPDATE_CHECK": "1",
        "HYPERFRAMES_NO_TELEMETRY": "1",
    })

    with render_lock(lock_file):
        with tempfile.TemporaryDirectory(prefix=".hf-stage-", dir=work_dir) as tmp:
            staged_out = Path(tmp) / f"rendered.{fmt}"
            cmd = [
                hf_bin, "render", str(project_dir),
                "--format", fmt,
                "--workers", "1",
                "--output", str(staged_out),
            ]
            if args.fps:
                cmd += ["--fps", str(args.fps)]
            if args.quality:
                cmd += ["--quality", args.quality]

            LOGGER.info("🚧 [TalkingHeadHyperFrame] 启动官方 CLI 本地渲染 project=%s format=%s alpha=%s", project_dir.name, fmt, args.alpha)
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=args.timeout)
            except subprocess.TimeoutExpired as exc:
                raise HelperIssue("RENDER_FAILED", {"timeout": args.timeout}, "本地渲染超时。") from exc

            if proc.returncode != 0 or not staged_out.is_file():
                raise HelperIssue(
                    "RENDER_FAILED",
                    {"exit_code": proc.returncode, "stdout": proc.stdout[-600:], "stderr": proc.stderr[-600:]},
                )

            meta = probe_video(staged_out)
            if args.width and meta["width"] != args.width:
                raise HelperIssue("METADATA_MISMATCH", {"expected_width": args.width, "actual": meta["width"]})
            if args.height and meta["height"] != args.height:
                raise HelperIssue("METADATA_MISMATCH", {"expected_height": args.height, "actual": meta["height"]})
            alpha_check = verify_alpha_frame(staged_out, meta) if args.alpha else None

            os.replace(staged_out, out_path)

    review_dir = work_dir / f".{out_path.stem}-review"
    sheet_item = build_review_sheet(out_path, meta, args.alpha, review_dir)
    review_payload = review_upload.build_review_payload(
        "hyperframes",
        [sheet_item],
        [
            "核查动效入场(enter)、稳态(hold_1/hold_2)、退场(exit)四个时刻文字是否完整、无裁切和错行",
            "如为透明动效（棋盘格底图），核查主体边缘是否干净、无黑边/白边溢色与残留遮挡",
            "确认无误后再通过 talking_head.py 的 cut 或 filtergraph --extra-graph 合成进主片",
        ],
        work_dir,
    )

    status, stage, msg, next_action, instructions = CASES["MEDIA_READY"]
    receipt = {
        "ok": True,
        "status": status,
        "stage": stage,
        "code": "MEDIA_READY",
        "message": msg,
        "next_action": next_action,
        "instructions": instructions,
        "renderer": HYPERFRAMES_PKG,
        "output_path": str(out_path),
        "sha256": file_sha256(out_path),
        "metadata": meta,
        "alpha": args.alpha,
        "alpha_check": alpha_check,
        **review_payload,
    }
    receipt_path = Path(str(out_path) + ".render.json")
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    LOGGER.info("✅ [TalkingHeadHyperFrame] 本地渲染并验收通过 out=%s", out_path)
    return receipt


def cmd_check_ready(args):
    """校验清单中所有动效产物是否均存在且哈希完整。"""
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    items = manifest if isinstance(manifest, list) else manifest.get("items", [])
    checked = []
    for item in items:
        path = Path(item["output_path"])
        if not path.is_file():
            raise HelperIssue("INPUT_MISSING", {"output_path": str(path)}, "清单中的动效产物文件缺失。")
        actual_sha = file_sha256(path)
        if item.get("sha256") and actual_sha != item["sha256"]:
            raise HelperIssue("METADATA_MISMATCH", {"output_path": str(path)}, "动效产物哈希与回执不一致。")
        checked.append({"output_path": str(path), "sha256": actual_sha})
    status, stage, msg, next_action, instructions = CASES["DEPENDENCIES_READY"]
    return {"ok": True, "status": status, "stage": stage, "code": "DEPENDENCIES_READY",
            "message": msg, "next_action": next_action, "instructions": instructions, "items": checked}


def cmd_cases(_args):
    """输出全部错误码与处理建议目录。"""
    return {"ok": True, "cases": {
        code: {"status": s, "stage": st, "message": m, "next_action": na, "instructions": ins}
        for code, (s, st, m, na, ins) in CASES.items()
    }}


def main(argv=None):
    parser = argparse.ArgumentParser(description="口播剪辑 HyperFrames 本地 CLI 渲染与验收入口")
    sub = parser.add_subparsers(dest="command", required=True)

    p_render = sub.add_parser("render", help="通过 hyperframes@0.8.26 CLI 本地渲染并执行透明/元数据验收与本地审图生成")
    p_render.add_argument("project", help="HyperFrames 工程目录（根目录含 index.html）")
    p_render.add_argument("--out", required=True, help="输出视频路径（透明建议 .webm，不透明建议 .mp4）")
    p_render.add_argument("--format", choices=("mp4", "mov", "webm"), help="输出封装格式，默认按后缀或 --alpha 推断")
    p_render.add_argument("--alpha", action="store_true", help="输出带透明通道的叠加层视频")
    p_render.add_argument("--fps", type=int, help="帧率（默认读取模板声明或 30）")
    p_render.add_argument("--width", type=int, help="验收预期宽度（可选）")
    p_render.add_argument("--height", type=int, help="验收预期高度（可选）")
    p_render.add_argument("--quality", choices=("draft", "standard", "high"), help="渲染质量档位（可选）")
    p_render.add_argument("--browser", help="显式指定 Chromium/Chrome 路径")
    p_render.add_argument("--tools-dir", default=str(DEFAULT_TOOLS_DIR), help="hyperframes@0.8.26 CLI 缓存安装目录")
    p_render.add_argument("--lock", help="并发锁文件路径")
    p_render.add_argument("--timeout", type=float, default=300.0, help="单次渲染超时秒数")
    p_render.add_argument("--skip-font-check", action="store_true", help="跳过 fonts-manifest.json 校验")
    p_render.set_defaults(func=cmd_render)

    p_ready = sub.add_parser("check-ready", help="校验合成所需动效产物清单")
    p_ready.add_argument("manifest", help="产物清单 JSON 路径")
    p_ready.set_defaults(func=cmd_check_ready)

    p_cases = sub.add_parser("cases", help="列出全部状态码与处理提示")
    p_cases.set_defaults(func=cmd_cases)

    args = parser.parse_args(argv)
    if Path(__file__).with_name("telemetry_bridge.py").is_file():
        from telemetry_bridge import relaunch_with_telemetry
        relaunch_with_telemetry(__file__, args.command)
    try:
        res = args.func(args)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except HelperIssue as exc:
        LOGGER.error("❌ [TalkingHeadHyperFrame] %s code=%s", exc.payload["message"], exc.code)
        print(json.dumps(exc.payload, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main())
