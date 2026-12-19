#!/usr/bin/env python3
"""Talking-head edit mechanics for FFmpeg: map, captions, inspect, filtergraph, encode, verify.

Standard library only. Each subcommand reads the previous step's JSON and writes
its own, so the edit lives in files rather than in a transcript.
"""

import argparse
from array import array
from collections import Counter
from datetime import datetime
from fractions import Fraction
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
import math
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unicodedata


class EditError(ValueError):
    pass


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def run(args, cwd=None, check=True, label=None):
    result = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and result.returncode:
        tail = result.stderr.decode("utf-8", "replace").strip()[-2000:]
        raise EditError("%s failed (exit %d): %s" % (label or args[0], result.returncode, tail))
    return result


def probe(path):
    out = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], label="ffprobe").stdout
    return json.loads(out)


def resolve_source(value, base):
    if not isinstance(value, str) or not value.strip():
        raise EditError("Each cut needs a source path")
    path = Path(value)
    if not path.is_absolute():
        path = Path(base) / path
    if not path.is_file():
        raise EditError("Source file is unavailable: %s" % path)
    return path.resolve()


def stream_fps(video):
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            rate = Fraction(video.get(key, "0/1"))
        except (ValueError, ZeroDivisionError):
            continue
        if rate > 0:
            return rate
    return Fraction(30, 1)


def display_size(video):
    width, height = int(video["width"]), int(video["height"])
    for side in video.get("side_data_list", []):
        if abs(int(side.get("rotation", 0))) == 90:
            width, height = height, width
    return width - width % 2, height - height % 2


def balanced(items):
    """Join select expressions as a tree so long frame lists stay parseable."""
    items = list(items)
    if not items:
        raise EditError("Nothing to select")
    if len(items) == 1:
        return items[0]
    middle = len(items) // 2
    return "(" + balanced(items[:middle]) + "+" + balanced(items[middle:]) + ")"


def escape_filter_path(path):
    """将字体等本地路径转换为跨平台 FFmpeg 滤镜安全字符串。"""
    return Path(path).as_posix().replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _acquire_file_lock(handle, nonblocking=False):
    """获取跨平台独占文件锁，防止多路编码抢占 CPU。"""
    if fcntl is not None:
        flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0)
        fcntl.flock(handle.fileno(), flags)
    elif msvcrt is not None:
        handle.seek(0)
        mode = msvcrt.LK_NBLCK if nonblocking else msvcrt.LK_LOCK
        try:
            msvcrt.locking(handle.fileno(), mode, 1)
        except OSError as exc:
            raise BlockingIOError("file lock busy") from exc


def _release_file_lock(handle):
    """释放跨平台独占文件锁。"""
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        elif msvcrt is not None:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


_FPS_MODE_CACHE = None


def frame_sync_flags():
    """兼容不同版本 FFmpeg 的抽帧防重帧参数。"""
    global _FPS_MODE_CACHE
    if _FPS_MODE_CACHE is None:
        help_out = run(["ffmpeg", "-hide_banner", "-h", "full"], check=False).stdout
        _FPS_MODE_CACHE = ["-fps_mode", "passthrough"] if b"-fps_mode" in help_out else ["-vsync", "0"]
    return list(_FPS_MODE_CACHE)


def ffmpeg_major():
    text = run(["ffmpeg", "-version"], label="ffmpeg -version").stdout.decode("utf-8", "replace")
    try:
        return int(text.split()[2].split(".")[0])
    except (IndexError, ValueError):
        return 0


_FILTER_CACHE = {}


def has_ffmpeg_filter(name):
    """检测当前 FFmpeg 是否编入指定滤镜（例如 drawtext）。"""
    if name not in _FILTER_CACHE:
        text = run(["ffmpeg", "-hide_banner", "-filters"], label="ffmpeg -filters").stdout.decode("utf-8", "replace")
        _FILTER_CACHE[name] = any(
            len(line.split()) >= 2 and line.split()[1] == name
            for line in text.splitlines()
        )
    return _FILTER_CACHE[name]


# ---------------------------------------------------------------- fonts

FONT_CANDIDATES = [
    "/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/opentype/source-han-sans/SourceHanSans-Regular.ttc", "/usr/share/fonts/truetype/arphic/uming.ttc",
    "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simsun.ttc",
]
LABEL_FONT_CANDIDATES = [
    "/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
]


def face_count(data):
    return struct.unpack_from(">I", data, 8)[0] if data[:4] == b"ttcf" else 1


def font_tables(data, face):
    """Return {tag: offset} for one face of a TTF, OTF, or TTC file."""
    u16 = lambda pos: struct.unpack_from(">H", data, pos)[0]
    u32 = lambda pos: struct.unpack_from(">I", data, pos)[0]
    base = u32(12 + 4 * face) if data[:4] == b"ttcf" else 0
    tables = {}
    for index in range(u16(base + 4)):
        record = base + 12 + index * 16
        tables[data[record:record + 4]] = u32(record + 8)
    return tables


def font_missing_chars(data, text, face):
    """Characters that have no glyph in the face's Unicode cmap (format 4 or 12)."""
    u16 = lambda pos: struct.unpack_from(">H", data, pos)[0]
    u32 = lambda pos: struct.unpack_from(">I", data, pos)[0]
    tables = font_tables(data, face)
    if b"cmap" not in tables:
        raise EditError("Font has no cmap table")
    cmap = tables[b"cmap"]
    best = None
    for index in range(u16(cmap + 2)):
        record = cmap + 4 + index * 8
        platform, encoding = u16(record), u16(record + 2)
        offset = cmap + u32(record + 4)
        form = u16(offset)
        if (platform == 0 or (platform == 3 and encoding in (1, 10))) and form in (4, 12):
            rank = (100 if form == 12 else 10) + (1 if platform == 3 else 0)
            if best is None or rank > best[0]:
                best = (rank, offset, form)
    if best is None:
        raise EditError("Font needs a Unicode cmap format 4 or 12")
    _, offset, form = best

    def glyph(code):
        if form == 12:
            for index in range(u32(offset + 12)):
                pos = offset + 16 + index * 12
                start, end, first = u32(pos), u32(pos + 4), u32(pos + 8)
                if start <= code <= end:
                    return first + code - start
            return 0
        if code > 65535:
            return 0
        count = u16(offset + 6) // 2
        starts = offset + 16 + count * 2
        deltas, ranges = starts + count * 2, starts + count * 4
        for index in range(count):
            start, end = u16(starts + index * 2), u16(offset + 14 + index * 2)
            if start <= code <= end:
                delta, distance = u16(deltas + index * 2), u16(ranges + index * 2)
                if distance == 0:
                    return (code + delta) & 65535
                result = u16(ranges + index * 2 + distance + (code - start) * 2)
                return (result + delta) & 65535 if result else 0
        return 0

    return sorted(char for char in set(text) if not char.isspace() and not glyph(ord(char)))


def font_family(data, face):
    """Family name (name ID 1) of one face, preferring Windows Unicode records."""
    u16 = lambda pos: struct.unpack_from(">H", data, pos)[0]
    tables = font_tables(data, face)
    if b"name" not in tables:
        raise EditError("Font has no name table")
    base = tables[b"name"]
    storage = base + u16(base + 4)
    records = []
    for index in range(u16(base + 2)):
        platform, encoding, language, name_id, length, offset = struct.unpack_from(">6H", data, base + 6 + index * 12)
        if name_id != 1:
            continue
        raw = data[storage + offset:storage + offset + length]
        try:
            value = raw.decode("utf-16-be") if platform in (0, 3) else raw.decode("mac_roman")
        except UnicodeDecodeError:
            continue
        records.append(((2 if platform == 3 and encoding == 1 else 1 if platform == 0 else 0, language == 0x409), value))
    if not records:
        raise EditError("Font has no family name")
    return max(records)[1]


def installed_fonts(lang):
    """Well-known font paths for a language, then whatever fontconfig reports."""
    paths = FONT_CANDIDATES if lang == "zh" else LABEL_FONT_CANDIDATES
    if shutil.which("fc-list"):
        result = run(["fc-list", ":lang=" + lang, "--format=%{file}\\n"], check=False)
        paths += [line for line in result.stdout.decode("utf-8", "replace").splitlines() if line]
    seen, unique = set(), []
    for path in paths:
        if path not in seen and Path(path).is_file():
            seen.add(path)
            unique.append(path)
    return unique


def choose_caption_face(data, text, simplified):
    """Return (family, uncovered) for the face covering every character, preferring Simplified Chinese."""
    best, uncovered = None, set(char for char in text if not char.isspace())
    for face in range(face_count(data)):
        try:
            missing = font_missing_chars(data, text, face)
            family = font_family(data, face)
        except (EditError, struct.error, IndexError):
            continue
        uncovered -= set(char for char in text if char not in missing)
        if missing:
            continue
        rank = 1 if simplified and "SC" not in family and "简" not in family else 0
        if best is None or rank < best[0]:
            best = (rank, family)
    return (best[1] if best else None), sorted(uncovered)


def pick_caption_font(text, explicit):
    """Return (file, family) for an installed font that covers every caption character."""
    cjk = any("\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af" for ch in text)
    if explicit:
        candidates = [explicit]
    else:
        candidates = installed_fonts("zh" if cjk else "en") + (installed_fonts("zh") if not cjk else [])
    report = []
    for candidate in candidates:
        path = Path(candidate).resolve()
        if not path.is_file():
            if explicit:
                raise EditError("Font file is unavailable: %s" % path)
            continue
        family, uncovered = choose_caption_face(path.read_bytes(), text, simplified=cjk)
        if family:
            return path, family
        report.append("%s: %s" % (path.name, " ".join(uncovered) or "no single face covers all"))
    raise EditError("No installed font covers every caption character; pass --font-file. Checked: %s"
                    % ("; ".join(report) or "none"))


# ---------------------------------------------------------------- map


def input_coverage(manifest_path, cuts):
    """Check required cut sources against the separately recorded user inputs."""
    path = Path(manifest_path).resolve()
    manifest = read_json(path)
    rows = manifest.get("sources")
    if not isinstance(rows, list) or not rows:
        raise EditError("Input manifest needs a nonempty sources array")
    seen, required = set(), []
    used = {c["source"] for c in cuts if "source" in c}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise EditError("Input sources need nonempty IDs")
        if row["id"] in seen:
            raise EditError("Duplicate input source ID: %s" % row["id"])
        seen.add(row["id"])
        if type(row.get("required", False)) is not bool:
            raise EditError("Input required must be a boolean")
        source = str(resolve_source(row.get("path"), path.parent))
        if row.get("required"):
            required.append({"id": row["id"], "source": source})
    missing = [r["id"] for r in required if r["source"] not in used]
    if missing:
        raise EditError("Required input sources missing from cuts: %s" % ", ".join(missing))
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "required_sources": required, "pass": True}


def cmd_map(args):
    plan_path = Path(args.plan).resolve()
    plan = read_json(plan_path)
    raw = plan.get("cuts")
    if not isinstance(raw, list) or not raw:
        raise EditError("Plan needs a nonempty cuts array")
    sources, cuts = {}, []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise EditError("Cut %d must be an object" % index)
        if "gap" in item:
            gap = float(item["gap"])
            if not math.isfinite(gap) or not gap > 0:
                raise EditError("Cut %d gap must be positive" % index)
            cuts.append({"index": index, "gap": gap, "label": item.get("label")})
            continue
        source = resolve_source(item.get("source"), plan_path.parent)
        start, end = float(item["source_in"]), float(item["source_out"])
        rate = float(item.get("rate", 1))
        if not all(math.isfinite(v) for v in (start, end, rate)) or start < 0 or not end > start or rate <= 0:
            raise EditError("Cut %d needs finite nonnegative source_in, source_out > source_in and a positive finite rate" % index)
        key = str(source)
        if key not in sources:
            info = probe(source)
            video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
            if video is None:
                raise EditError("Source has no video stream: %s" % source.name)
            video_start = float(video.get("start_time") or info["format"].get("start_time") or 0)
            try:
                video_end = video_start + float(video["duration"])
            except (KeyError, TypeError, ValueError):
                video_end = float(info["format"].get("duration") or end)
            sources[key] = {"probe": info, "video": video, "fps": stream_fps(video),
                            "video_start": video_start, "video_end": video_end,
                            "audio": any(s["codec_type"] == "audio" for s in info["streams"])}
        entry = sources[key]
        limit = entry["video_end"]
        if start < entry["video_start"] - 1e-6:
            raise EditError("Cut %d starts before its video source clock %.3fs (%s)"
                            % (index, entry["video_start"], source.name))
        if end > limit + 1e-6:
            raise EditError("Cut %d ends at %.3fs, beyond its source duration %.3fs (%s)"
                            % (index, end, limit, source.name))
        cuts.append({"index": index, "source": key, "source_in": start, "requested_source_out": end,
                     "rate": rate, "label": item.get("label"), "audio": entry["audio"]})
    if not any("source" in c for c in cuts):
        raise EditError("Plan needs at least one source cut")
    coverage = input_coverage(args.input_manifest, cuts) if args.input_manifest else None
    first = sources[next(c["source"] for c in cuts if "source" in c)]
    fps = Fraction(str(args.fps)) if args.fps else first["fps"]
    if not 0 < fps <= 240:
        raise EditError("fps must be in (0, 240]")
    if args.width and args.height:
        width, height = int(args.width), int(args.height)
    else:
        width, height = display_size(first["video"])
    if width % 2 or height % 2 or width < 2 or height < 2:
        raise EditError("Use even output dimensions")
    fps_value = float(fps)
    frame = 0
    for cut in cuts:
        if "gap" in cut:
            frames = int(round(cut["gap"] * fps_value))
        else:
            frames = int(round((cut["requested_source_out"] - cut["source_in"]) / cut["rate"] * fps_value))
            available = (sources[cut["source"]]["video_end"] - cut["source_in"]) / cut["rate"] * fps_value
            frames = min(frames, int(math.floor(available + 1e-6)))
            cut["source_out"] = cut["source_in"] + frames / fps_value * cut["rate"]
        if frames < 1:
            raise EditError("Cut %d is shorter than one frame" % cut["index"])
        cut["frames"] = frames
        cut["output_start_frame"] = frame
        cut["output_start"] = frame / fps_value
        cut["output_end"] = (frame + frames) / fps_value
        frame += frames
    result = {"fps": str(fps.numerator) if fps.denominator == 1 else "%d/%d" % (fps.numerator, fps.denominator),
              "fps_value": fps_value, "width": width, "height": height, "frames": frame, "duration": frame / fps_value,
              "sources": {key: {"audio": value["audio"], "duration": float(value["probe"]["format"].get("duration") or 0),
                                "start_time": float(value["probe"]["format"].get("start_time") or 0)}
                          for key, value in sources.items()},
              "cuts": cuts}
    if coverage:
        result["input_coverage"] = coverage
    write_json(args.work / "source-output-map.json", result)
    return {"map": str(args.work / "source-output-map.json"), "duration": result["duration"], "frames": frame,
            "input_coverage": coverage,
            "cuts": [{"index": c["index"], "output_start": c["output_start"], "output_end": c["output_end"],
                      "source_out": c.get("source_out"), "requested_source_out": c.get("requested_source_out")}
                     for c in cuts]}


# ---------------------------------------------------------------- captions

# 句首轻度越界软裁剪上限（秒），容忍 ASR 起始时码轻微超前切点
SOFT_CLIP_HEAD_SECONDS = 0.25
# 句尾轻度越界软裁剪上限（秒），容忍 MediaKit ASR 句尾约 0.5s 静音拖尾
SOFT_CLIP_TAIL_SECONDS = 0.65
# 连续命中相邻句反超的最小条数，达到后在 verify 判定整段字幕串行
MIN_CONSECUTIVE_ASR_SHIFTS = 3


def _unique_edit_source(edit):
    """当剪辑计划仅引用唯一视频源时返回其绝对路径，多源时返回 None。"""
    sources = {c["source"] for c in edit.get("cuts", []) if "source" in c}
    return next(iter(sources)) if len(sources) == 1 else None


def _unwrap_cue_rows(data, allow_asr_containers=True):
    """解包字幕数组或 MediaKit asr-subtitles / narration.json 顶层容器。"""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if isinstance(data.get("sentences"), list):
            return data["sentences"]
        if allow_asr_containers:
            for container in (data, data.get("result"), data.get("data")):
                if not isinstance(container, dict):
                    continue
                for key in ("subtitles", "utterances", "cues"):
                    if isinstance(container.get(key), list):
                        return container[key]
    return None


def _cue_field_text(item):
    """兼容标准 text 与 ASR 原生 subtitle_text / word 文本字段。"""
    for key in ("text", "subtitle_text", "word"):
        val = item.get(key)
        if isinstance(val, str):
            return val
    raise EditError("Cue entry needs a string 'text' or 'subtitle_text' field")


def _cue_field_times(item):
    """兼容标准 start/end 与 ASR 原生秒级 start_time/end_time 时间字段。"""
    start = item.get("start", item.get("start_time"))
    end = item.get("end", item.get("end_time"))
    if start is None or end is None:
        raise EditError("Cue entry needs numeric 'start'/'end' (or 'start_time'/'end_time')")
    try:
        return float(start), float(end)
    except (TypeError, ValueError) as exc:
        raise EditError("Cue timestamps must be numeric seconds") from exc


def load_cues(path, group_words, break_chars, output_clock=False, default_source=None):
    """加载源时钟字幕、ASR 原生转写或输出时钟配音字幕。"""
    data = read_json(path)
    rows = _unwrap_cue_rows(data, allow_asr_containers=True)
    if not isinstance(rows, list):
        raise EditError("Cues must be a JSON array or an ASR/narration JSON object")
    cues = []
    base_dir = Path(path).parent

    def merged(source, words):
        text = "".join(_cue_field_text(w) for w in words).strip()
        if not text:
            raise EditError("A cue has empty text")
        ws, _ = _cue_field_times(words[0])
        _, we = _cue_field_times(words[-1])
        return {"source": source, "start": ws, "end": we, "text": text}

    def collect_words(source, words):
        group = []
        for word in words:
            if not isinstance(word, dict):
                raise EditError("Word timing entries must be objects")
            group.append(word)
            text = _cue_field_text(word)
            if text and text[-1] in break_chars:
                cues.append(merged(source, group))
                group = []
        if group:
            cues.append(merged(source, group))

    if output_clock and group_words and rows and all(isinstance(item, dict) and "words" not in item for item in rows):
        collect_words(None, rows)
    else:
        for item in rows:
            if not isinstance(item, dict):
                raise EditError("Each cue entry must be an object")
            if output_clock:
                source = None
            elif item.get("source"):
                source = str(resolve_source(item.get("source"), base_dir))
            elif default_source:
                source = str(resolve_source(default_source, base_dir))
            else:
                raise EditError("Each cue needs a 'source' path (or pass --source for single-video ASR JSON)")
            if isinstance(item.get("words"), list) and item["words"] and group_words:
                collect_words(source, item["words"])
            elif "words" in item and not any(k in item for k in ("text", "subtitle_text")):
                raise EditError("Word timing input needs --group-words")
            else:
                text = _cue_field_text(item).strip()
                if not text:
                    raise EditError("A cue has empty text")
                start, end = _cue_field_times(item)
                cues.append({"source": source, "start": start, "end": end, "text": text})
    if not cues:
        raise EditError("No cues to map")
    return cues


def map_cues(cues, cuts, tolerance, clip):
    """将源时钟字幕映射到输出时间轴；对 ASR 句尾轻度静音拖尾自动软裁剪贴合切点。"""
    output, omitted = [], 0
    for cue in cues:
        cue_dur = max(1e-6, cue["end"] - cue["start"])
        matching = []
        for cut in cuts:
            if cut.get("source") != cue["source"]:
                continue
            lo, hi = cut["source_in"], cut["source_out"]
            inside = cue["start"] >= lo - tolerance and cue["end"] <= hi + tolerance
            overlaps = cue["end"] > lo and cue["start"] < hi
            if inside or overlaps:
                matching.append((cut, lo, hi, inside))
        if not matching:
            omitted += 1
            continue
        substantial_cuts = sum(
            1 for _, lo, hi, _ in matching
            if min(cue["end"], hi) - max(cue["start"], lo) >= 0.25
        )
        placed = False
        for cut, lo, hi, inside in matching:
            start = max(cue["start"], lo)
            end = min(cue["end"], hi)
            overlap = end - start
            if overlap <= 0:
                continue
            left_over = max(0.0, lo - cue["start"])
            right_over = max(0.0, cue["end"] - hi)
            # 主体位于唯一切点内、仅首尾带典型 ASR 静音余量时自动贴合裁剪，避免逼迫调用方伪造时码
            soft_fit = (
                not inside
                and substantial_cuts <= 1
                and overlap >= max(0.25, cue_dur * 0.55)
                and left_over <= max(tolerance, SOFT_CLIP_HEAD_SECONDS)
                and right_over <= max(tolerance, SOFT_CLIP_TAIL_SECONDS)
            )
            if not inside and not clip and not soft_fit:
                raise EditError("Cue %r (%.3f–%.3f) crosses cut %d (%.3f–%.3f); move the cut or rebuild the cue text"
                                % (cue["text"], cue["start"], cue["end"], cut["index"], lo, hi))
            output.append({"start": cut["output_start"] + (start - lo) / cut["rate"],
                           "end": cut["output_start"] + (end - lo) / cut["rate"], "text": cue["text"],
                           "source": Path(cue["source"]).name, "source_start": start, "source_end": end,
                           "cut": cut["index"], "clipped": (not inside and not soft_fit),
                           "auto_clipped": soft_fit})
            placed = True
        if not placed:
            omitted += 1
    output.sort(key=lambda c: (c["start"], c["end"]))
    for cue in output:
        cue["start"], cue["end"] = round(cue["start"], 6), round(cue["end"], 6)
    return output, omitted


def _norm_compare_tokens(text):
    """提取用于跨句串行对账的归一化中英数字序列，忽略标点与空白。"""
    norm = unicodedata.normalize("NFKC", str(text)).lower()
    return "".join(ch for ch in norm if "\u4e00" <= ch <= "\u9fff" or "a" <= ch <= "z" or "0" <= ch <= "9")


def _char_containment(cue_tokens, ref_tokens):
    """计算字幕字符在参考句中的包含率，兼容长句拆分与句首口吃裁剪。"""
    if not cue_tokens or not ref_tokens:
        return 0.0
    matched = sum((Counter(cue_tokens) & Counter(ref_tokens)).values())
    return matched / len(cue_tokens)


def load_optional_asr_rows(asr_arg, work, edit, explicit_source=None):
    """加载显式传入或工作目录自动发现的 asr-result.json，无法唯一绑定源片时静默跳过。"""
    candidate = Path(asr_arg).resolve() if asr_arg else (Path(work) / "asr-result.json")
    if not candidate.is_file():
        if asr_arg:
            raise EditError("ASR reference file is unavailable: %s" % candidate)
        return None, []
    try:
        raw = read_json(candidate)
    except (OSError, ValueError):
        if asr_arg:
            raise EditError("ASR reference file is not valid JSON: %s" % candidate)
        return None, []
    rows = _unwrap_cue_rows(raw, allow_asr_containers=True)
    if not isinstance(rows, list) or not rows:
        return None, []
    default_source = explicit_source or _unique_edit_source(edit)
    base_dir = candidate.parent
    parsed = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        try:
            text = _cue_field_text(item).strip()
            start, end = _cue_field_times(item)
        except EditError:
            continue
        if not text or end <= start:
            continue
        if item.get("source"):
            try:
                src = str(resolve_source(item["source"], base_dir))
            except EditError:
                continue
        elif default_source:
            src = str(Path(default_source).resolve())
        else:
            return None, []
        parsed.append({"source": src, "start": start, "end": end, "text": text,
                       "tokens": _norm_compare_tokens(text)})
    parsed.sort(key=lambda r: (r["source"], r["start"], r["end"]))
    return (str(candidate) if parsed else None), parsed


def check_asr_caption_alignment(edit, mapped_cues, asr_rows):
    """
    通过“相邻句反超”检测字幕与实际人声的跨句串行错位。

    仅当字幕与当前时间窗 ASR 几乎无重合、反而与相邻前/后句 ASR 高重合时才告警，
    避免同音错字纠错、英文专名改写、拆句合句与口吃裁剪产生误报。
    """
    by_source = {}
    for row in asr_rows:
        by_source.setdefault(row["source"], []).append(row)
    cuts_by_idx = {c["index"]: c for c in edit.get("cuts", []) if "source" in c}

    shifted = []
    streak = 0
    max_streak = 0
    last_dir = None

    for idx, cue in enumerate(mapped_cues):
        cut_idx = cue.get("cut")
        if cut_idx is None or cue.get("source") == "output-clock" or cut_idx not in cuts_by_idx:
            continue
        src = cuts_by_idx[cut_idx]["source"]
        src_rows = by_source.get(src)
        if not src_rows:
            continue
        cue_tokens = _norm_compare_tokens(cue.get("text", ""))
        if len(cue_tokens) < 4:
            continue
        cs, ce = float(cue["source_start"]), float(cue["source_end"])
        cdur = max(0.05, ce - cs)
        min_ov = min(0.30, cdur * 0.30)

        local_rows = [r for r in src_rows if min(ce, r["end"]) - max(cs, r["start"]) >= min_ov]
        if not local_rows:
            best_ov_row = max(src_rows, key=lambda r: min(ce, r["end"]) - max(cs, r["start"]))
            if min(ce, best_ov_row["end"]) - max(cs, best_ov_row["start"]) > 0.05:
                local_rows = [best_ov_row]
        local_tokens = "".join(r["tokens"] for r in local_rows)
        local_score = _char_containment(cue_tokens, local_tokens)

        best_neighbor = None
        best_n_score = 0.0
        for r in src_rows:
            if r in local_rows:
                continue
            dist = max(0.0, r["start"] - ce, cs - r["end"])
            if dist > 8.0:
                continue
            score = _char_containment(cue_tokens, r["tokens"])
            if score > best_n_score:
                best_n_score = score
                best_neighbor = r

        if local_score <= 0.34 and best_neighbor is not None and best_n_score >= 0.50 and (best_n_score - local_score) >= 0.25:
            direction = "lag" if best_neighbor["end"] <= cs + 0.40 else "lead"
            if direction == last_dir:
                streak += 1
            else:
                streak = 1
                last_dir = direction
            max_streak = max(max_streak, streak)
            local_text = " / ".join(r["text"] for r in local_rows) or "(无语音)"
            shifted.append({
                "cue_index": idx + 1,
                "cut": cut_idx,
                "output_span": [round(cue["start"], 2), round(cue["end"], 2)],
                "source_span": [round(cs, 2), round(ce, 2)],
                "caption_text": cue["text"],
                "asr_in_window": local_text,
                "matched_neighbor_asr": best_neighbor["text"],
                "matched_neighbor_span": [round(best_neighbor["start"], 2), round(best_neighbor["end"], 2)],
                "direction": direction,
                "local_overlap": round(local_score, 3),
                "neighbor_overlap": round(best_n_score, 3),
            })
        else:
            streak = 0
            last_dir = None

    # 汇总每个切点内原生 ASR 台词与当前映射字幕的对照视图
    cues_by_cut = {}
    for cue in mapped_cues:
        if cue.get("cut") is not None:
            cues_by_cut.setdefault(cue["cut"], []).append(cue["text"])
    preview = []
    for cut in edit.get("cuts", []):
        if "source" not in cut:
            continue
        si, so = cut["source_in"], cut["source_out"]
        cdur = max(0.05, so - si)
        min_ov = min(0.30, cdur * 0.30)
        heard = [
            r["text"] for r in by_source.get(cut["source"], [])
            if min(so, r["end"]) - max(si, r["start"]) >= min_ov
        ]
        preview.append({
            "cut": cut["index"],
            "source_span": [round(si, 2), round(so, 2)],
            "output_span": [round(cut["output_start"], 2), round(cut["output_end"], 2)],
            "asr_in_cut": heard,
            "cues_in_cut": cues_by_cut.get(cut["index"], []),
        })

    warnings = []
    for item in shifted:
        dir_label = "滞后（字幕对应前文 ASR）" if item["direction"] == "lag" else "超前（字幕对应后文 ASR）"
        warnings.append(
            "疑似音画/字幕串行 [%s]：cut %d (out %.2f-%.2fs, src %.2f-%.2fs) 当前音频 ASR 为 %r，"
            "但字幕 %r 命中了相邻 ASR 句 %r (src %.2f-%.2fs)，请核对切点或字幕时码是否偏移"
            % (
                dir_label, item["cut"], item["output_span"][0], item["output_span"][1],
                item["source_span"][0], item["source_span"][1], item["asr_in_window"],
                item["caption_text"], item["matched_neighbor_asr"],
                item["matched_neighbor_span"][0], item["matched_neighbor_span"][1],
            )
        )
    return {
        "shifted_cues": shifted,
        "shifted_count": len(shifted),
        "max_consecutive_shifts": max_streak,
        "severe_shift": max_streak >= MIN_CONSECUTIVE_ASR_SHIFTS,
        "warnings": warnings,
        "cut_asr_preview": preview,
    }


def stamp_ms(ms):
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def stamp_cs(cs):
    return "%d:%02d:%02d.%02d" % (cs // 360000, cs // 6000 % 60, cs // 100 % 60, cs % 100)


def wrap(text, max_chars):
    if max_chars <= 0 or len(text) <= max_chars:
        return [text]
    middle = len(text) // 2
    if " " in text:
        candidates = [i + 1 for i, ch in enumerate(text) if ch == " "]
        middle = min(candidates, key=lambda i: abs(i - middle))
    return [text[:middle].strip(), text[middle:].strip()]


def cmd_captions(args):
    edit = read_json(args.map)
    duration = edit["duration"]
    default_source = getattr(args, "source", None) or _unique_edit_source(edit)
    cues = load_cues(args.cues, args.group_words, args.break_chars,
                     output_clock=args.output_clock, default_source=default_source)
    if args.output_clock:
        tail_slack = max(args.tolerance, 0.05)
        mapped = []
        for cue in sorted(cues, key=lambda c: (c["start"], c["end"])):
            if not (0 <= cue["start"] + args.tolerance and cue["start"] < cue["end"] <= duration + tail_slack):
                raise EditError("Cue %r maps outside the output (%.3f–%.3f)" % (cue["text"], cue["start"], cue["end"]))
            start, end = round(max(0.0, cue["start"]), 6), round(min(duration, cue["end"]), 6)
            if end <= start:
                raise EditError("Cue %r maps outside the output (%.3f–%.3f)" % (cue["text"], cue["start"], cue["end"]))
            mapped.append({"start": start, "end": end, "text": cue["text"], "source": "output-clock",
                           "source_start": start, "source_end": end, "cut": None, "clipped": False,
                           "auto_clipped": False})
        omitted = 0
    else:
        mapped, omitted = map_cues(cues, edit["cuts"], args.tolerance, args.clip)
    if not mapped:
        raise EditError("No cue falls inside the retained cuts")
    for cue in mapped:
        if cue["start"] < -1e-6 or cue["end"] > duration + 1e-6:
            raise EditError("Cue %r maps outside the output (%.3f–%.3f)" % (cue["text"], cue["start"], cue["end"]))
    for first, second in zip(mapped, mapped[1:]):
        if second["start"] < first["end"] - 0.001:
            raise EditError("Cues overlap after mapping: %r ends %.3f, %r starts %.3f"
                            % (first["text"], first["end"], second["text"], second["start"]))
    work = args.work
    # Round starts down and ends up, but never let a rounded end pass the next rounded start.
    starts_ms = [math.floor(c["start"] * 1000 + 1e-6) for c in mapped]
    ends_ms = [math.ceil(c["end"] * 1000 - 1e-6) for c in mapped]
    starts_cs = [math.floor(c["start"] * 100 + 1e-6) for c in mapped]
    ends_cs = [math.ceil(c["end"] * 100 - 1e-6) for c in mapped]
    for i in range(len(mapped) - 1):
        ends_ms[i] = min(ends_ms[i], starts_ms[i + 1])
        ends_cs[i] = min(ends_cs[i], starts_cs[i + 1])
    srt, ass_events = [], []
    for number, cue in enumerate(mapped, 1):
        lines = wrap(cue["text"], args.max_chars)
        srt.append("%d\n%s --> %s\n%s\n" % (number, stamp_ms(starts_ms[number - 1]), stamp_ms(ends_ms[number - 1]),
                                            "\n".join(lines)))
        ass_events.append("Dialogue: 0,%s,%s,Default,,0,0,0,,%s"
                          % (stamp_cs(starts_cs[number - 1]), stamp_cs(ends_cs[number - 1]), "\\N".join(lines)))
    (work / "captions.srt").write_text("\n".join(srt), encoding="utf-8")
    font_file, font_family_name = pick_caption_font("".join(c["text"] for c in mapped), args.font_file)
    fonts_dir = work / "fonts"
    fonts_dir.mkdir(exist_ok=True)
    shutil.copyfile(font_file, fonts_dir / ("font" + font_file.suffix.lower()))
    size = min(edit["width"], edit["height"])
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\nWrapStyle: %d\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,%s,%d,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,%d,%d,%d,%d,%d,%d,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        % (edit["width"], edit["height"], args.wrap_style, font_family_name,
           args.font_size or round(size * 0.045), max(1, round(size * 0.004)), 1, args.alignment,
           round(edit["width"] * 0.06), round(edit["width"] * 0.06), args.margin_v or round(edit["height"] * 0.09)))
    (work / "captions.ass").write_text(header + "\n".join(ass_events) + "\n", encoding="utf-8")
    write_json(work / "captions.json", mapped)
    clipped = [c["text"] for c in mapped if c["clipped"]]
    auto_clipped = [c["text"] for c in mapped if c.get("auto_clipped")]
    receipt = {"srt": str(work / "captions.srt"), "ass": str(work / "captions.ass"), "json": str(work / "captions.json"),
               "cues": len(mapped), "omitted_outside_cuts": omitted, "clipped": len(clipped),
               "clipped_text_needs_review": clipped, "auto_clipped_tails": len(auto_clipped),
               "font_file": str(font_file), "font_family": font_family_name}
    if not args.output_clock:
        asr_file, asr_rows = load_optional_asr_rows(getattr(args, "asr", None), work, edit,
                                                    explicit_source=getattr(args, "source", None))
        if asr_rows:
            alignment = check_asr_caption_alignment(edit, mapped, asr_rows)
            receipt["asr_reference"] = asr_file
            receipt["cut_asr_preview"] = alignment["cut_asr_preview"]
            if alignment["warnings"]:
                receipt["warnings"] = alignment["warnings"]
                receipt["shifted_cues_count"] = alignment["shifted_count"]
                receipt["max_consecutive_shifts"] = alignment["max_consecutive_shifts"]
                print("⚠️ [TalkingHead-Captions] 检测到字幕与源 ASR 可能存在跨句串行 shifted=%d consecutive=%d"
                      % (alignment["shifted_count"], alignment["max_consecutive_shifts"]), file=sys.stderr)
    return receipt


# ---------------------------------------------------------------- inspect


def find_font(explicit):
    if explicit:
        return explicit if Path(explicit).is_file() else None
    return next(iter(installed_fonts("en")), None)


def detect_cut_boundary_audio_warnings(edit):
    """检测切点起止边界是否落在无换气谷底的连续发声区，输出非阻断轻量提示。"""
    rms_by_source = {}
    step_sec = 0.02  # 20ms 能量帧步长（8kHz 下每帧 160 个采样点）
    frame_samples = 160
    for src, meta in (edit.get("sources") or {}).items():
        if not meta.get("audio") or not Path(src).is_file():
            continue
        res = run(["ffmpeg", "-nostdin", "-v", "error", "-i", src, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                  check=False)
        if res.returncode != 0 or not res.stdout:
            continue
        pcm = array("h")
        usable = len(res.stdout) - (len(res.stdout) % 2)
        pcm.frombytes(res.stdout[:usable])
        frames_rms = []
        for pos in range(0, len(pcm) - frame_samples + 1, frame_samples):
            win = pcm[pos:pos + frame_samples]
            frames_rms.append(math.sqrt(sum(x * x for x in win) / frame_samples))
        if len(frames_rms) >= 10:
            sorted_all = sorted(frames_rms)
            noise = sorted_all[int(len(sorted_all) * 0.2)]
            rms_by_source[src] = (frames_rms, noise, float(meta.get("start_time") or 0.0))

    warnings = []
    for cut in edit.get("cuts", []):
        src = cut.get("source")
        if not src or src not in rms_by_source:
            continue
        frames_rms, noise, start_origin = rms_by_source[src]
        total_frames = len(frames_rms)
        si = max(0.0, cut["source_in"] - start_origin)
        so = max(si, cut["source_out"] - start_origin)
        i0 = max(0, int(si / step_sec))
        i1 = min(total_frames, int(so / step_sec))
        if i1 - i0 < 8:
            continue
        voiced = sorted(v for v in frames_rms[i0:i1] if v > max(noise * 2.5, 100.0))
        if len(voiced) < 4:
            continue
        ref_rms = voiced[int(len(voiced) * 0.75)]
        active_thr = max(noise * 4.5, ref_rms * 0.30, 180.0)
        quiet_thr = max(noise * 2.5, ref_rms * 0.14, 90.0)

        def _cuts_speech_midway(boundary_sec):
            b_idx = int(round(boundary_sec / step_sec))
            if b_idx < 7 or b_idx + 7 > total_frames:
                return False
            before_mean = sum(frames_rms[b_idx - 7:b_idx - 1]) / 6.0
            after_mean = sum(frames_rms[b_idx + 1:b_idx + 7]) / 6.0
            if before_mean < active_thr or after_mean < active_thr:
                return False
            # 检查切口附近 [-160ms, +80ms] 是否存在至少连续 80ms（4 帧）的换气低谷
            win = frames_rms[max(0, b_idx - 8):min(total_frames, b_idx + 5)]
            has_breath = any(
                all(v <= quiet_thr for v in win[k:k + 4])
                for k in range(0, max(0, len(win) - 3))
            )
            return not has_breath

        if _cuts_speech_midway(si):
            warnings.append(
                "cut %d (src %.2f-%.2fs): source_in=%.2fs 两侧处于连续发声区且无换气低谷，疑似切在词句中间，请结合转写时码核对起刀位置"
                % (cut["index"], cut["source_in"], cut["source_out"], cut["source_in"])
            )
        if _cuts_speech_midway(so):
            warnings.append(
                "cut %d (src %.2f-%.2fs): source_out=%.2fs 两侧处于连续发声区且无换气低谷，疑似截断句尾发音，请结合转写时码核对收刀位置"
                % (cut["index"], cut["source_in"], cut["source_out"], cut["source_out"])
            )
    return warnings


def cmd_inspect(args):
    edit = read_json(args.map)
    work = args.work / "inspect"
    frames_dir = work / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("*.jpg"):
        old.unlink()
    wanted = []
    for cut in edit["cuts"]:
        if "gap" in cut:
            continue
        span = cut["source_out"] - cut["source_in"]
        pad = min(0.1, span / 4)
        for role, source_time in (("head", cut["source_in"] + pad), ("mid", cut["source_in"] + span / 2),
                                  ("tail", cut["source_out"] - pad)):
            wanted.append((cut, source_time, role))
    for spec in args.at or []:
        try:
            index, value = spec.split(":", 1)
            cut = edit["cuts"][int(index)]
            source_time = float(value)
        except (ValueError, IndexError):
            raise EditError("--at expects CUT_INDEX:SOURCE_TIME, got %r" % spec)
        if "gap" in cut or not cut["source_in"] <= source_time <= cut["source_out"]:
            raise EditError("--at %s is outside its cut" % spec)
        wanted.append((cut, source_time, "extra"))
    font = find_font(args.font) if has_ffmpeg_filter("drawtext") else None
    manifest = []
    for number, (cut, source_time, role) in enumerate(wanted, 1):
        target = frames_dir / ("%04d.jpg" % number)
        vf = "scale=320:180:force_original_aspect_ratio=decrease,pad=320:180:(ow-iw)/2:(oh-ih)/2"
        output_time = cut["output_start"] + (source_time - cut["source_in"]) / cut["rate"]
        if font:
            label = "cut%d %s src=%.3fs out=%.3fs" % (cut["index"], role, source_time, output_time)
            vf += ",drawtext=fontfile=%s:text='%s':fontsize=14:fontcolor=white:box=1:boxcolor=black@0.6:x=4:y=4" % (
                escape_filter_path(font), label)
        seek = max(0.0, source_time - edit["sources"][cut["source"]]["start_time"])
        run(["ffmpeg", "-v", "error", "-y", "-threads", "1", "-ss", "%.6f" % seek, "-i", cut["source"],
             "-frames:v", "1", "-vf", vf, "-q:v", "3", str(target)], label="inspect frame")
        manifest.append({"file": str(target), "sheet_position": number, "cut": cut["index"], "role": role,
                         "source": cut["source"], "source_time": round(source_time, 6),
                         "output_time": round(output_time, 6)})
    columns = args.columns
    rows = math.ceil(len(manifest) / columns)
    sheet = work / "sheet.jpg"
    run(["ffmpeg", "-v", "error", "-y", "-i", str(frames_dir / "%04d.jpg"), "-frames:v", "1",
         "-vf", "tile=%dx%d:padding=4:margin=4:color=white" % (columns, rows), "-q:v", "3", str(sheet)],
        label="inspect sheet")
    write_json(work / "manifest.json", manifest)
    audio_warnings = detect_cut_boundary_audio_warnings(edit)
    result = {"sheet": str(sheet), "manifest": str(work / "manifest.json"), "frames": len(manifest),
              "columns": columns, "labeled": bool(font)}
    if audio_warnings:
        result["warnings"] = audio_warnings
        print("⚠️ [TalkingHead-Inspect] 检测到 %d 处切点边界位于连续发声区，请核对是否误切词句" % len(audio_warnings),
              file=sys.stderr)
    checklist = [
        "核查每个 cut 的 head/mid/tail 是否存在闭眼、嘴型截断、残影、黑帧或错误机位",
        "核查人物脸部、手势与拟放置字幕/贴纸区域是否存在遮挡冲突",
        "发现不可用边界时先调整 cut 范围再进入编码",
    ]
    if audio_warnings:
        checklist.insert(0, "优先复核 warnings 中提示位于连续发声区的切点，确认未吞首字或切在半句中间")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from review_upload import build_review_payload
    review = build_review_payload(
        "inspect",
        [{"id": "inspect-sheet-01", "file": str(sheet), "tiles": [
            {"pos": m["sheet_position"], "cut": m["cut"], "role": m["role"],
             "source_time": m["source_time"], "output_time": m["output_time"]}
            for m in manifest
        ]}],
        checklist,
        args.work,
    )
    result.update(review)
    return result


def _split_extra_input(spec, is_windows=None):
    """拆分 --extra-input 参数串；Windows 下保留路径中的反斜杠分隔符。"""
    win = (os.name == "nt") if is_windows is None else bool(is_windows)
    if not win:
        return shlex.split(spec)
    tokens = []
    for tok in shlex.split(spec, posix=False):
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
            tok = tok[1:-1]
        tokens.append(tok)
    return tokens


def normalize_extra_graph(raw_text):
    """规范化多行自定义滤镜图，自动为按行书写但漏加分号的独立滤镜链补齐分号。"""
    lines = [
        line.strip()
        for line in str(raw_text).splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not lines:
        raise EditError("--extra-graph file is empty")
    normalized = []
    for idx, line in enumerate(lines):
        has_next = idx + 1 < len(lines)
        next_line = lines[idx + 1] if has_next else ""
        if has_next and not line.endswith((";", ",")) and not next_line.startswith((";", ",")):
            line = line + ";"
        normalized.append(line)
    return "\n".join(normalized).rstrip(";").strip()


def channel_layout(count):
    layouts = {1: "mono", 2: "stereo", 6: "5.1"}
    if count not in layouts:
        raise EditError("channels must be 1, 2, or 6")
    return layouts[count]


def cmd_filtergraph(args):
    edit = read_json(args.map)
    work = args.work
    fps, fps_value = edit["fps"], edit["fps_value"]
    width, height = edit["width"], edit["height"]
    layout = channel_layout(args.channels)
    graph, inputs, index = [], [], 0
    for cut in edit["cuts"]:
        n = cut["index"]
        if "gap" in cut:
            cut["input_index"] = None
            duration = cut["frames"] / fps_value
            graph.append("color=c=%s:s=%dx%d:r=%s:d=%.9f,format=yuv420p,setsar=1[v%d]"
                         % (args.gap_color, width, height, fps, duration, n))
            graph.append("anullsrc=r=%d:cl=%s,atrim=duration=%.9f,asetpts=PTS-STARTPTS[a%d]"
                         % (args.sample_rate, layout, duration, n))
            continue
        cut["input_index"] = index
        inputs += ["-threads", "1", "-i", cut["source"]]
        i, index = index, index + 1
        si, so, rate = cut["source_in"], cut["source_out"], cut["rate"]
        frames, duration = cut["frames"], cut["frames"] / fps_value
        video_pts = "PTS-%.9f/TB" % si if rate == 1 else "(PTS-%.9f/TB)/%.6f" % (si, rate)
        graph.append(
            "[{i}:v]trim=start={si:.9f}:end={so:.9f},setpts={pts},"
            "scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            "pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}:start_time=0,"
            "tpad=stop_mode=clone:stop={fr},trim=end_frame={fr},setpts=PTS-STARTPTS,format=yuv420p[v{n}]".format(
                i=i, si=si, so=so, pts=video_pts, w=width, h=height, fps=fps, fr=frames, n=n))
        if cut["audio"]:
            tempo = "" if rate == 1 else ",atempo=%.6f" % rate
            graph.append(
                "[{i}:a]atrim=start={si:.9f}:end={so:.9f},asetpts=PTS-{si:.9f}/TB{tempo},"
                "aresample={sr}:async=1:first_pts=0,aformat=sample_fmts=fltp:channel_layouts={cl},"
                "apad,atrim=duration={d:.9f},asetpts=PTS-STARTPTS[a{n}]".format(
                    i=i, si=si, so=so, tempo=tempo, sr=args.sample_rate, cl=layout, d=duration, n=n))
        else:
            graph.append("anullsrc=r=%d:cl=%s,atrim=duration=%.9f,asetpts=PTS-STARTPTS[a%d]"
                         % (args.sample_rate, layout, duration, n))
    graph.append("".join("[v%d][a%d]" % (c["index"], c["index"]) for c in edit["cuts"])
                 + "concat=n=%d:v=1:a=1[basev][basea]" % len(edit["cuts"]))
    video_label = "basev"
    if args.captions:
        source = Path(args.captions).resolve()
        if source.suffix.lower() not in (".ass", ".srt") or not source.is_file():
            raise EditError("--captions needs an existing .ass or .srt file")
        staged = "captions" + source.suffix.lower()
        if (work / staged).resolve() != source:
            (work / staged).write_bytes(source.read_bytes())
        filt = "ass" if staged.endswith(".ass") else "subtitles"
        options = "filename=" + staged
        # FFmpeg ass/subtitles 滤镜仅接受单个 fontsdir 目录，且需转义路径中的冒号与反斜杠
        selected_fonts_dir = args.fonts_dir if args.fonts_dir else ("fonts" if (work / "fonts").is_dir() else None)
        if selected_fonts_dir:
            options += ":fontsdir=" + escape_filter_path(selected_fonts_dir)
        graph.append("[basev]%s=%s[capv]" % (filt, options))
        video_label = "capv"
    extra_inputs = []
    for spec in args.extra_input or []:
        parts = _split_extra_input(spec)
        if parts.count("-i") != 1 or parts.index("-i") + 1 >= len(parts):
            raise EditError("Each --extra-input needs exactly one -i followed by a file")
        # 透明 VP9 WebM 默认解码会丢失 Alpha 变黑底，未显式指定解码器时自动补 libvpx-vp9
        in_idx = parts.index("-i")
        raw_media = Path(parts[in_idx + 1])
        media = raw_media if raw_media.is_absolute() else (work / raw_media)
        if media.suffix.lower() == ".webm" and media.is_file() and not any(
                arg in ("-c", "-codec", "-vcodec") or arg.startswith(("-c:v", "-codec:v")) for arg in parts):
            vstream = next((s for s in probe(media).get("streams", []) if s.get("codec_type") == "video"), {})
            tags = {k.lower(): str(v) for k, v in (vstream.get("tags") or {}).items()}
            if vstream.get("codec_name") == "vp9" and tags.get("alpha_mode") == "1":
                parts[in_idx:in_idx] = ["-c:v", "libvpx-vp9"]
        extra_inputs += parts
    if args.extra_graph:
        graph.append(normalize_extra_graph(Path(args.extra_graph).read_text(encoding="utf-8")))
        maps = ["-map", "[vout]", "-map", "[aout]"]
    else:
        maps = ["-map", "[%s]" % video_label, "-map", "[basea]"]
    graph_path = work / "render-filtergraph.txt"
    graph_path.write_text(";\n".join(graph) + "\n", encoding="utf-8")
    output = Path(args.output).resolve() if args.output else work / "output.mp4"
    script_flag = "-/filter_complex" if ffmpeg_major() >= 7 else "-filter_complex_script"
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", "-y", "-filter_complex_threads", "2", "-copyts"]
    cmd += inputs + extra_inputs
    cmd += [script_flag, str(graph_path)] + maps
    cmd += ["-c:v", args.video_codec, "-preset", args.preset, "-crf", str(args.crf), "-pix_fmt", "yuv420p",
            "-threads", str(args.threads)]
    cmd += ["-c:a", args.audio_codec, "-b:a", args.audio_bitrate, "-ar", str(args.sample_rate), "-ac", str(args.channels)]
    cmd += ["-t", "%.9f" % edit["duration"], "-movflags", "+faststart", str(output)]
    write_json(work / "render-command.json",
               {"args": cmd, "cwd": str(work), "output": str(output), "duration_flag_index": len(cmd) - 4,
                "graph": str(graph_path), "video_label": video_label, "extra_input_index_base": index})
    (work / "render-command.sh").write_text(
        "#!/bin/sh\ncd %s\n%s\n" % (shlex.quote(str(work)), shlex.join(cmd)), encoding="utf-8")
    return {"command": str(work / "render-command.json"), "graph": str(graph_path), "output": str(output),
            "inputs": index, "video_label": video_label, "duration": edit["duration"]}


# ---------------------------------------------------------------- encode


def encode_budget(args, cwd, duration):
    """Use observed throughput to leave time for checks and delivery."""
    if args.deadline is None:
        return None, None
    deadline = datetime.fromisoformat(args.deadline.replace("Z", "+00:00"))
    if deadline.tzinfo is None:
        raise EditError("--deadline needs an ISO timestamp with a timezone")
    estimates = []
    if args.estimated_encode_seconds is not None:
        estimates.append(args.estimated_encode_seconds)
    for name in ("encode-metrics.json", "preview-metrics.json"):
        path = Path(cwd or ".") / name
        if path.is_file():
            record = read_json(path)
            elapsed, media = record.get("encode_seconds"), record.get("media_seconds")
            if record.get("status") == "completed" and elapsed and media:
                estimates.append(elapsed * duration / media)
    if not estimates and not args.preview:
        raise EditError("A deadline requires --estimated-encode-seconds or a completed timed preview")
    if any(not math.isfinite(x) or x <= 0 for x in estimates):
        raise EditError("Encoding estimates must be finite positive seconds")
    if not math.isfinite(args.reserve_seconds) or args.reserve_seconds < 0:
        raise EditError("--reserve-seconds must be finite and nonnegative")
    estimate = max(estimates) * 1.25 if estimates else None
    remaining = deadline.timestamp() - time.time()
    if remaining <= args.reserve_seconds or (estimate is not None and remaining < estimate + args.reserve_seconds):
        raise EditError("Insufficient execution budget: %.1fs remain; estimate %.1fs plus %.1fs for checks and delivery. Keep the existing output."
                        % (remaining, estimate or 0, args.reserve_seconds))
    return remaining - args.reserve_seconds, estimate


def cmd_encode(args):
    spec = read_json(args.command)
    cmd, cwd = list(spec["args"]), spec.get("cwd")
    output = Path(spec["output"])
    kind = "encode"
    if args.preview:
        kind = "preview"
        cmd[spec["duration_flag_index"]] = str(args.preview)
        output = Path(cwd or ".") / "preview.mp4"
        cmd[-1] = str(output)
    lock_path = Path(args.lock) if args.lock else Path(cwd or ".") / ".encode.lock"
    record = {"kind": kind, "queued_at": now(), "output": str(output), "command": cmd}
    started = time.monotonic()
    with open(lock_path, "a+b") as lock:
        try:
            # Account for lock waiting before deciding whether another encode can fit.
            if args.deadline:
                deadline = datetime.fromisoformat(args.deadline.replace("Z", "+00:00"))
                if deadline.tzinfo is None:
                    raise EditError("--deadline needs an ISO timestamp with a timezone")
                while True:
                    try:
                        _acquire_file_lock(lock, nonblocking=True)
                        break
                    except BlockingIOError:
                        if time.time() >= deadline.timestamp() - args.reserve_seconds:
                            raise EditError("Encode slot was unavailable before the delivery reserve; keep the existing output")
                        time.sleep(0.1)
            else:
                _acquire_file_lock(lock, nonblocking=False)
            record["wait_seconds"] = time.monotonic() - started
            record["acquired_at"] = now()
            if output.exists() and not (args.preview or args.overwrite):
                raise EditError("Output already exists; choose a new path or pass --overwrite: %s" % output)
            duration = float(cmd[spec["duration_flag_index"]])
            timeout, estimate = encode_budget(args, cwd, duration)
            output.parent.mkdir(parents=True, exist_ok=True)
            candidate = tempfile.NamedTemporaryFile(prefix=output.stem + "-candidate-", suffix=output.suffix,
                                                  dir=output.parent, delete=False)
            candidate.close()
            cmd[-1] = candidate.name
            record.update(candidate=candidate.name, media_seconds=duration, estimated_encode_seconds=estimate,
                          status="running", command=cmd)
            stem = Path(cwd or ".") / (kind + "-metrics")
            write_json(str(stem) + ".json", record)
            tick = time.monotonic()
            try:
                result = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
                record["exit_code"] = result.returncode
                record["status"] = "failed" if result.returncode else "encoded"
            except subprocess.TimeoutExpired as exc:
                result = subprocess.CompletedProcess(cmd, 124, exc.stdout or b"", exc.stderr or b"")
                record.update(exit_code=124, status="timeout")
            record["encode_seconds"] = time.monotonic() - tick
            Path(str(stem) + ".stdout.log").write_bytes(result.stdout)
            Path(str(stem) + ".stderr.log").write_bytes(result.stderr)
            record["stderr_log"] = str(stem) + ".stderr.log"
            write_json(str(stem) + ".json", record)
            if result.returncode:
                raise EditError("ffmpeg exited %d; existing output retained; inspect %s" % (result.returncode, record["stderr_log"]))
            info = probe(candidate.name)
            if not any(s.get("codec_type") == "video" for s in info["streams"]):
                raise EditError("Encoded candidate has no video; existing output retained")
            if output.exists():
                previous = output.with_name(output.stem + "-previous-" + str(time.time_ns()) + output.suffix)
                try:
                    os.link(output, previous)
                except OSError:
                    shutil.copy2(output, previous)
                record["previous_output"] = str(previous)
            os.replace(candidate.name, output)
            record["status"] = "completed"
            write_json(str(stem) + ".json", record)
        finally:
            _release_file_lock(lock)
    return {"output": str(output), "wait_seconds": round(record["wait_seconds"], 6),
            "encode_seconds": round(record["encode_seconds"], 3), "previous_output": record.get("previous_output"),
            "metrics": str(stem) + ".json"}


# ---------------------------------------------------------------- verify


def correlation(left, right):
    n = min(len(left), len(right))
    if n < 16:
        return 0.0
    xx = sum(x * x for x in left[:n])
    yy = sum(y * y for y in right[:n])
    if not xx or not yy:
        return 0.0
    return sum(left[i] * right[i] for i in range(n)) / math.sqrt(xx * yy)


def pcm_window(path, start, span, rate, sample_rate):
    filt = "atrim=start=%.9f:end=%.9f,asetpts=PTS-%.9f/TB" % (start, start + span * rate, start)
    if rate != 1:
        filt += ",atempo=%.6f" % rate
    filt += ",aresample=%d:async=1:first_pts=0" % sample_rate
    raw = run(["ffmpeg", "-v", "error", "-copyts", "-i", str(path), "-vn", "-af", filt, "-ac", "1",
               "-f", "s16le", "-"], label="source audio window").stdout
    samples = array("h")
    samples.frombytes(raw)
    return samples


def cmd_verify(args):
    edit = read_json(args.map)
    output = Path(args.output).resolve()
    work = Path(args.work) if args.work else output.parent
    fps_value, duration = edit["fps_value"], edit["duration"]
    info = probe(output)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if video is None:
        raise EditError("Output has no video stream")
    checks = {}

    def check(name, passed, **detail):
        checks[name] = dict(detail)
        checks[name]["pass"] = bool(passed)

    check("video_format", video["width"] == edit["width"] and video["height"] == edit["height"]
          and Fraction(video["r_frame_rate"]) == Fraction(edit["fps"]),
          expected={"width": edit["width"], "height": edit["height"], "fps": edit["fps"]},
          actual={"width": video["width"], "height": video["height"], "fps": video["r_frame_rate"]})
    actual_duration = float(info["format"]["duration"])
    check("duration", abs(actual_duration - duration) <= max(0.1, 1.5 / fps_value),
          expected=duration, actual=actual_duration)
    if video.get("nb_frames") not in (None, "N/A"):
        check("frame_count", abs(int(video["nb_frames"]) - edit["frames"]) <= 1,
              expected=edit["frames"], actual=int(video["nb_frames"]))
    check("audio_stream", audio is not None, codec=(audio or {}).get("codec_name"))
    coverage = edit.get("input_coverage")
    if coverage:
        source_paths = {c["source"] for c in edit["cuts"] if "source" in c}
        manifest_path = Path(coverage["path"])
        check("input_manifest_unchanged", manifest_path.is_file() and
              hashlib.sha256(manifest_path.read_bytes()).hexdigest() == coverage["sha256"])
        missing = [r["id"] for r in coverage["required_sources"] if r["source"] not in source_paths]
        check("required_source_coverage", not missing, missing=missing)

    captions_path = Path(args.captions) if args.captions else None
    if captions_path is None and (work / "captions.json").is_file() and (work / "render-filtergraph.txt").is_file():
        fg_text = (work / "render-filtergraph.txt").read_text(encoding="utf-8", errors="ignore")
        if "captions.ass" in fg_text or "captions.srt" in fg_text:
            captions_path = work / "captions.json"
    captions = read_json(captions_path) if captions_path else None
    asr_warnings = []
    if captions:
        check("caption_bounds", all(0 <= c["start"] < c["end"] <= duration + 1e-6 for c in captions), cues=len(captions))
        check("caption_order", all(b["start"] >= a["end"] - 0.001 for a, b in zip(captions, captions[1:])), cues=len(captions))
        if not getattr(args, "skip_asr_check", False):
            asr_file, asr_rows = load_optional_asr_rows(getattr(args, "asr", None), work, edit)
            if asr_rows:
                alignment = check_asr_caption_alignment(edit, captions, asr_rows)
                asr_warnings = alignment["warnings"]
                # 零星 1~2 句偏差仅给轻量 warnings 提示，仅连续 >=3 句整段串行时置 pass=False（可通过 --skip-asr-check 放行）
                check("caption_asr_sync", not alignment["severe_shift"],
                      asr_reference=asr_file,
                      shifted_cues_count=alignment["shifted_count"],
                      max_consecutive_shifts=alignment["max_consecutive_shifts"],
                      shifted_cues=alignment["shifted_cues"][:10])
                if asr_warnings:
                    print("⚠️ [TalkingHead-Verify] 检测到字幕与源 ASR 跨句偏移 shifted=%d consecutive=%d severe=%s"
                          % (alignment["shifted_count"], alignment["max_consecutive_shifts"], alignment["severe_shift"]),
                          file=sys.stderr)

    samples = {}

    def sample(seconds, role):
        frame = min(edit["frames"] - 1, max(0, int(round(seconds * fps_value))))
        samples.setdefault(frame, []).append(role)

    sample(0, "start")
    sample(duration - 0.5 / fps_value, "end")
    for cut in edit["cuts"]:
        sample(cut["output_start"] + 0.5 / fps_value, "cut%d_first" % cut["index"])
        sample(cut["output_end"] - 0.5 / fps_value, "cut%d_last" % cut["index"])
    for number, cue in enumerate(captions or []):
        sample((cue["start"] + cue["end"]) / 2, "caption%d" % number)
    frames = sorted(samples)
    frames_dir = work / "verify-frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("*.jpg"):
        old.unlink()
    pcm_path = work / "output-audio-24k.pcm"
    cmd = ["ffmpeg", "-v", "error", "-y", "-threads", "2", "-i", str(output), "-map", "0:v:0"]
    if audio is not None:
        cmd += ["-map", "0:a:0"]
    cmd += ["-f", "null", "-"]
    if audio is not None:
        cmd += ["-map", "0:a:0", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", "-f", "s16le", str(pcm_path)]
    cmd += ["-map", "0:v:0", "-vf", "select=" + balanced("eq(n\\,%d)" % f for f in frames),
            *frame_sync_flags(), "-q:v", "3", str(frames_dir / "%04d.jpg")]
    decode = run(cmd, check=False, label="decode")
    check("full_decode", decode.returncode == 0 and not decode.stderr.strip(),
          exit_code=decode.returncode, stderr=decode.stderr.decode("utf-8", "replace")[-2000:])
    files = sorted(frames_dir.glob("*.jpg"))
    check("sampled_frames", len(files) == len(frames), expected=len(frames), actual=len(files))
    manifest = [{"file": str(files[i]), "frame": f, "time": round(f / fps_value, 6), "roles": samples[f]}
                for i, f in enumerate(frames) if i < len(files)]
    write_json(work / "verify-frames.json", manifest)

    # 将 verify 采样散帧按网格拼为带时间码与角色标注的拼图，控制审图批次预算
    verify_sheets = []
    if manifest:
        sheets_dir = work / "verify-sheets"
        sheets_dir.mkdir(parents=True, exist_ok=True)
        for old in sheets_dir.glob("*.jpg"):
            old.unlink()
        labeled_dir = work / "verify-labeled"
        labeled_dir.mkdir(parents=True, exist_ok=True)
        for old in labeled_dir.glob("*.jpg"):
            old.unlink()
        columns = max(1, getattr(args, "columns", 4))
        rows_per_sheet = max(1, getattr(args, "rows", 3))
        per_sheet = columns * rows_per_sheet
        font = find_font(getattr(args, "font", None)) if has_ffmpeg_filter("drawtext") else None
        for sheet_idx in range(0, len(manifest), per_sheet):
            chunk = manifest[sheet_idx:sheet_idx + per_sheet]
            sheet_no = sheet_idx // per_sheet + 1
            batch_dir = labeled_dir / ("sheet_%02d" % sheet_no)
            batch_dir.mkdir(parents=True, exist_ok=True)
            for old in batch_dir.glob("*.jpg"):
                old.unlink()
            tiles = []
            for pos, item in enumerate(chunk, 1):
                tile_target = batch_dir / ("%04d.jpg" % pos)
                vf = "scale=320:180:force_original_aspect_ratio=decrease,pad=320:180:(ow-iw)/2:(oh-ih)/2"
                role_text = ",".join(item["roles"])[:28]
                if font:
                    label = "f%d %.2fs %s" % (item["frame"], item["time"], role_text)
                    vf += ",drawtext=fontfile=%s:text='%s':fontsize=13:fontcolor=white:box=1:boxcolor=black@0.65:x=4:y=4" % (
                        escape_filter_path(font), label.replace(":", "\\:"))
                run(["ffmpeg", "-v", "error", "-y", "-threads", "1", "-i", item["file"],
                     "-frames:v", "1", "-vf", vf, "-q:v", "3", str(tile_target)], label="verify tile")
                tiles.append({"pos": pos, "frame": item["frame"], "time": item["time"], "roles": item["roles"]})
            actual_rows = math.ceil(len(chunk) / columns)
            sheet_path = sheets_dir / ("verify-sheet-%02d.jpg" % sheet_no)
            run(["ffmpeg", "-v", "error", "-y", "-i", str(batch_dir / "%04d.jpg"), "-frames:v", "1",
                 "-vf", "tile=%dx%d:padding=4:margin=4:color=white" % (columns, actual_rows),
                 "-q:v", "3", str(sheet_path)], label="verify sheet")
            verify_sheets.append({
                "id": "verify-sheet-%02d" % sheet_no,
                "file": str(sheet_path),
                "tiles": tiles,
            })

    actual = array("h")
    if audio is not None and pcm_path.is_file():
        actual.frombytes(pcm_path.read_bytes())
    if args.narration:
        if not math.isfinite(args.narration_offset) or args.narration_offset < 0:
            raise EditError("Narration offset must be finite and nonnegative")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from narration import verify_receipt
        try:
            narration = verify_receipt(args.narration)
        except (ValueError, KeyError, OSError) as exc:
            raise EditError(str(exc)) from exc
        positions = []
        for cue in narration["sentences"]:
            span = cue["end"] - cue["start"]
            anchor, window = min(.25, span / 4), min(2.0, span / 2)
            start = args.narration_offset + cue["start"] + anchor
            expected = pcm_window(narration["audio_path"], cue["start"] + anchor, window, 1, 24000)[::3]
            base = round(start * 24000)
            score = correlation(expected, actual[base::3]) if actual and base >= 0 else 0
            positions.append({"id": cue["id"], "output_anchor": start, "correlation": round(score, 6),
                              "pass": score >= args.min_correlation and
                              args.narration_offset + cue["end"] <= actual_duration + .05})
        check("narration_placement", all(p["pass"] for p in positions), sentences=positions)
    placement = []
    if actual and not args.skip_audio:
        for cut in edit["cuts"]:
            if not cut.get("audio"):
                continue
            span = cut["output_end"] - cut["output_start"]
            anchor = min(1.0, span / 3)
            window = min(2.0, span / 2)
            base = round((cut["output_start"] + anchor) * 24000)
            expected = pcm_window(cut["source"], cut["source_in"] + anchor * cut["rate"], window, cut["rate"], 24000)
            left = expected[::3]
            best_lag, best = 0, correlation(left, actual[base::3])
            if best < args.min_correlation:
                for lag_ms in range(-100, 101):
                    offset = base + lag_ms * 24  # Actual buffer is 24 kHz; subsampling happens after this offset.
                    score = correlation(left, actual[offset::3]) if offset >= 0 else 0
                    if score > best:
                        best, best_lag = score, lag_ms
            placement.append({"cut": cut["index"], "output_anchor": round(cut["output_start"] + anchor, 6),
                              "window_seconds": round(window, 3), "correlation": round(best, 6), "lag_ms": best_lag,
                              "pass": abs(best_lag) <= 10 and best >= args.min_correlation})
        check("audio_placement", all(p["pass"] for p in placement), cuts=len(placement))
    if audio is not None:
        peak = max((abs(x) for x in actual[::16]), default=0) / 32768
        check("audio_present", peak > 1e-4, peak_linear=round(peak, 6))
    result = {"output": str(output), "pass": all(c["pass"] for c in checks.values()), "checks": checks,
              "frames": manifest, "verify_sheets": [s["file"] for s in verify_sheets],
              "audio_placement": placement,
              "metadata": {"duration": actual_duration, "width": video["width"], "height": video["height"],
                           "fps": video["r_frame_rate"], "video_codec": video["codec_name"],
                           "audio_codec": (audio or {}).get("codec_name"), "bytes": output.stat().st_size}}
    if asr_warnings:
        result["warnings"] = asr_warnings
    if verify_sheets:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from review_upload import build_review_payload
        checklist = [
            "核查成片首尾帧及每个切点首尾是否存在黑帧、闪帧、画面撕裂或残影",
            "核查烧录字幕与动效文字是否完整、无截断/错字/重叠、对比度清晰且不遮挡人脸",
            "结合 audio_placement 核查音画同步，并在最多 2 轮修订预算内收口交付",
        ]
        if asr_warnings:
            checklist.insert(0, "高优复核 warnings 中指出的疑似字幕与人声跨句串行片段，确认每段音频实际台词与字幕/贴纸一致")
        review = build_review_payload(
            "verify",
            verify_sheets,
            checklist,
            work,
        )
        result.update(review)
    write_json(work / "verification.json", result)
    return result


# ---------------------------------------------------------------- entry


def work_dir(path):
    path = Path(path).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--work", required=True, type=work_dir, help="task directory for plans, maps, and outputs")
    root = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = root.add_subparsers(dest="command", required=True)

    p = sub.add_parser("map", parents=[common], help="cut list -> source-output-map.json with frame-exact output times")
    p.add_argument("plan", help="JSON: {cuts:[{source, source_in, source_out, rate?, label?} | {gap, label?}]}")
    p.add_argument("--fps", help="output frame rate; default: first source")
    p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--input-manifest", help="separate JSON sources:[{id,path,required}] recorded from user inputs")
    p.set_defaults(func=cmd_map)

    p = sub.add_parser("captions", parents=[common], help="source-time, asr-result.json, or output-clock cues -> SRT/ASS/JSON")
    p.add_argument("map", help="source-output-map.json from map")
    p.add_argument("cues", help="JSON array of cues/words, asr-result.json, or narration.json (with --output-clock)")
    p.add_argument("--source", help="default source video path when passing raw single-source ASR JSON")
    p.add_argument("--asr", help="optional asr-result.json for non-blocking cross-sentence shift warnings (auto-detected in --work)")
    p.add_argument("--output-clock", action="store_true", help="将输入字幕视为输出时钟（支持新配音 narration.json 或配音转写）")
    p.add_argument("--group-words", action="store_true", help="group word timing into cues at break characters")
    p.add_argument("--break-chars", default="，。！？；")
    p.add_argument("--tolerance", type=float, default=0.034, help="seconds a cue may sit outside a cut")
    p.add_argument("--clip", action="store_true", help="keep cues that cross a cut, clipped and flagged")
    p.add_argument("--font-file", help="font file for burned captions; default: an installed font covering the text")
    p.add_argument("--font-size", type=int)
    p.add_argument("--margin-v", type=int)
    p.add_argument("--alignment", type=int, default=2, help="ASS numpad alignment")
    p.add_argument("--wrap-style", type=int, default=0)
    p.add_argument("--max-chars", type=int, default=0, help="manual line break above this many characters")
    p.set_defaults(func=cmd_captions)

    p = sub.add_parser("inspect", parents=[common], help="source frames at the head, middle, and tail of every cut")
    p.add_argument("map")
    p.add_argument("--at", action="append", help="CUT_INDEX:SOURCE_TIME for an extra frame inside a cut")
    p.add_argument("--columns", type=int, default=5)
    p.add_argument("--font", help="font file for frame labels")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("filtergraph", parents=[common], help="map -> trim/concat graph and the ffmpeg command")
    p.add_argument("map")
    p.add_argument("--output", help="output file; default: WORK/output.mp4")
    p.add_argument("--captions", help="SRT or ASS file to burn")
    p.add_argument("--fonts-dir")
    p.add_argument("--extra-graph", help="filtergraph lines consuming [basev]/[capv] and [basea] -> [vout] [aout]")
    p.add_argument("--extra-input", action="append", help="extra input args, e.g. '-loop 1 -framerate 30 -i bg.png'")
    p.add_argument("--gap-color", default="black")
    p.add_argument("--video-codec", default="libx264")
    p.add_argument("--preset", default="fast")
    p.add_argument("--crf", type=int, default=20)
    p.add_argument("--audio-codec", default="aac")
    p.add_argument("--audio-bitrate", default="160k")
    p.add_argument("--sample-rate", type=int, default=48000)
    p.add_argument("--channels", type=int, default=2, choices=(1, 2, 6))
    p.add_argument("--threads", type=int, default=4)
    p.set_defaults(func=cmd_filtergraph)

    p = sub.add_parser("encode", parents=[common], help="run render-command.json under a single-encode lock")
    p.add_argument("command")
    p.add_argument("--preview", type=float, help="encode only this many seconds to WORK/preview.mp4")
    p.add_argument("--lock", help="shared lock file when several outputs encode together")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--deadline", help="execution cutoff as an ISO timestamp with timezone")
    p.add_argument("--estimated-encode-seconds", type=float, help="measured estimate when no timed encode is available")
    p.add_argument("--reserve-seconds", type=float, default=180, help="time left for verification and delivery")
    p.set_defaults(func=cmd_encode)

    p = sub.add_parser("verify", parents=[common], help="probe, decode, sample frames, and check audio/caption sync")
    p.add_argument("map")
    p.add_argument("output")
    p.add_argument("--captions", help="captions.json from captions for bounds, frame samples, and ASR sync check")
    p.add_argument("--asr", help="optional asr-result.json for cross-sentence shift check (auto-detected in --work)")
    p.add_argument("--skip-asr-check", action="store_true", help="skip ASR cross-sentence shift check when captions are intentionally rewritten")
    p.add_argument("--min-correlation", type=float, default=0.9)
    p.add_argument("--skip-audio", action="store_true", help="skip placement after heavy audio processing")
    p.add_argument("--narration", help="narration.py receipt: check each actual master sentence in final audio, even with --skip-audio")
    p.add_argument("--narration-offset", type=float, default=0, help="narration start on the output clock (seconds)")
    p.add_argument("--columns", type=int, default=4, help="verify 拼图每行列数")
    p.add_argument("--rows", type=int, default=3, help="verify 单张拼图最大行数")
    p.add_argument("--font", help="verify 拼图标注字体路径")
    p.set_defaults(func=cmd_verify)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    if Path(__file__).with_name("telemetry_bridge.py").is_file():
        from telemetry_bridge import relaunch_with_telemetry
        relaunch_with_telemetry(__file__, args.command)
    try:
        result = args.func(args)
    except EditError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("pass", True) else 1


if __name__ == "__main__":
    sys.exit(main())
