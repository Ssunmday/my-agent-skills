# -*- coding: utf-8 -*-
"""语音转写层：本地 faster-whisper 推理，输出 TXT / SRT / 带时间戳 JSON。

原则：
- 优先本地识别，不使用付费转写服务；
- 模型按可用内存自适应降级，降级事实必须写入状态；
- 无人声、音轨损坏或转写不完整必须明确标记；
- 转写只处理音频，「画面识别」不在本层能力范围内，不得据此声称已识别画面内容。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from dv_core import (  # noqa: I001
    atomic_write_json,
    atomic_write_text,
    available_mem_mb,
    log,
    save_state,
    state_error,
    state_warning,
    ts_now,
)

MODEL_SIZES = ["tiny", "base", "small", "medium", "large-v3"]
MODEL_MEM_MB = {  # int8 CPU 推理加载后占用的粗略内存（MB），实测校准
    "tiny": 150,
    "base": 250,
    "small": 320,
    "medium": 900,
    "large-v3": 2000,
}


def _hf_endpoint(cfg: dict) -> str:
    return os.environ.get("HF_ENDPOINT", "https://hf-mirror.com")


def model_candidates(cfg: dict, force: str = "") -> tuple:
    """返回 (候选模型列表, 说明)。

    按可用内存排序候选，但始终保留完整降级链：内存估算存在偏差，
    让实际加载结果决定最终档位，比估算失败就跳到底档更可靠。
    """
    tcfg = cfg["transcribe"]
    order = []
    if force:
        order.append(force)
    else:
        order.append(tcfg.get("model", "small"))
        order.extend(tcfg.get("fallback_models") or [])
    seen, ordered = set(), []
    for name in order:
        if name and name not in seen:
            seen.add(name)
            ordered.append(name)

    avail = available_mem_mb()
    reserve = float(tcfg.get("min_free_mem_mb", 100))
    if avail < 0:
        return ordered, "可用内存探测不可用，按配置顺序尝试 {0}".format(ordered)

    fit = [n for n in ordered if avail - MODEL_MEM_MB.get(n, 800) >= reserve]
    rest = [n for n in ordered if n not in fit]
    if fit:
        note = "可用内存 {0} MB，首选 {1}（余量充足），失败时依次降级 {2}".format(
            avail, fit[0], (fit[1:] + rest) or "无")
        return fit + rest, note
    asc = sorted(ordered, key=lambda n: MODEL_MEM_MB.get(n, 800))
    note = "可用内存 {0} MB，低于全部安全余量，按小到大尝试：{1}".format(avail, asc)
    return asc, note


def pick_model(cfg: dict, force: str = "") -> tuple:
    """兼容接口：返回 (首选模型, 说明)。"""
    candidates, note = model_candidates(cfg, force)
    return candidates[0], note


def resolve_model(cfg: dict, model_id: str, model_dir: Path) -> tuple:
    """把模型标识解析成 faster-whisper 可用的参数。

    解析顺序：显式本地路径 → workdir/models/<dir>-plain/faster-whisper-<name> → HF 名称。
    第二条用于规避 Windows 上 huggingface_hub 符号链接失败的问题。
    """
    candidate = Path(model_id)
    if candidate.exists():
        return str(candidate), "本地路径 {0}".format(candidate)
    plain_root = model_dir.parent / (model_dir.name + "-plain")
    plain = plain_root / ("faster-whisper-" + model_id)
    if plain.exists() and (plain / "model.bin").exists():
        size_mb = round((plain / "model.bin").stat().st_size / (1024 * 1024), 1)
        return str(plain), "本地模型目录 {0}（model.bin {1} MB）".format(plain, size_mb)
    return model_id, "按 HF 名称加载（需要联网，镜像 {0}）".format(_hf_endpoint(cfg))


def load_model(cfg: dict, model_id: str, model_dir: Path):
    """加载 faster-whisper 模型，优先使用本地 plain 目录。"""
    os.environ.setdefault("HF_ENDPOINT", _hf_endpoint(cfg))
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("faster-whisper 不可用：{0}".format(exc)) from exc

    model_dir.mkdir(parents=True, exist_ok=True)
    resolved, note = resolve_model(cfg, model_id, model_dir)
    threads = max(1, min(8, (os.cpu_count() or 4)))
    log("加载模型 {0}（{1}，device=cpu, compute_type=int8, cpu_threads={2}）".format(
        model_id, note, threads))
    return WhisperModel(
        resolved,
        device=cfg["transcribe"].get("device", "cpu"),
        compute_type=cfg["transcribe"].get("compute_type", "int8"),
        download_root=str(model_dir),
        cpu_threads=threads,
        num_workers=1,
    ), note


def fmt_ts(seconds: float) -> str:
    seconds = max(0.0, float(seconds or 0.0))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return "{0:02d}:{1:02d}:{2:06.3f}".format(hours, minutes, secs)


def fmt_srt(seconds: float) -> str:
    seconds = max(0.0, float(seconds or 0.0))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int(round((seconds - int(seconds)) * 1000))
    if millis == 1000:
        secs += 1
        millis = 0
    return "{0:02d}:{1:02d}:{2:02d},{3:03d}".format(hours, minutes, secs, millis)


def transcribe_audio(audio_path: Path, cfg: dict, model_id: str,
                     model_dir: Path) -> dict:
    """执行转写，返回 {ok, segments, info, reason}。"""
    try:
        model, resolved_note = load_model(cfg, model_id, model_dir)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "模型加载失败：{0}".format(exc)}
    tcfg = cfg["transcribe"]
    started = time.time()
    try:
        segments_iter, info = model.transcribe(
            str(audio_path),
            language=tcfg.get("language", "zh") or None,
            beam_size=int(tcfg.get("beam_size", 1)),
            vad_filter=bool(tcfg.get("vad_filter", True)),
            vad_parameters={"min_silence_duration_ms": 500},
            condition_on_previous_text=False,
        )
        segments = []
        for seg in segments_iter:
            text = (seg.text or "").strip()
            if not text:
                continue
            segments.append({
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": text,
            })
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "转写执行失败：{0}: {1}".format(
            type(exc).__name__, exc)}
    elapsed = round(time.time() - started, 1)
    return {
        "ok": True,
        "segments": segments,
        "model": model_id,
        "model_source": resolved_note,
        "language": getattr(info, "language", "") or "",
        "language_probability": round(float(getattr(info, "language_probability", 0.0) or 0.0), 3),
        "audio_duration": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
        "elapsed_sec": elapsed,
    }


def write_transcripts(result: dict, outdir: Path, audio_probe: dict | None = None) -> dict:
    """写 transcript.json / transcript.raw.txt / transcript.srt，并计算覆盖率。"""
    outdir.mkdir(parents=True, exist_ok=True)
    segments = result.get("segments", [])

    json_path = outdir / "transcript.json"
    payload = {
        "model": result.get("model", ""),
        "language": result.get("language", ""),
        "language_probability": result.get("language_probability", 0.0),
        "audio_duration": result.get("audio_duration", 0.0),
        "transcribe_elapsed_sec": result.get("elapsed_sec", 0.0),
        "generated_at": ts_now(),
        "segments": segments,
    }
    atomic_write_json(json_path, payload)

    raw_lines = []
    for seg in segments:
        raw_lines.append("[{0}] {1}".format(fmt_ts(seg["start"]), seg["text"]))
    raw_path = outdir / "transcript.raw.txt"
    atomic_write_text(raw_path, "\n".join(raw_lines) + ("\n" if raw_lines else ""))

    srt_blocks = []
    for index, seg in enumerate(segments, start=1):
        srt_blocks.append("{0}\n{1} --> {2}\n{3}\n".format(
            index, fmt_srt(seg["start"]), fmt_srt(seg["end"]), seg["text"]))
    srt_path = outdir / "transcript.srt"
    atomic_write_text(srt_path, "\n".join(srt_blocks))

    duration = result.get("audio_duration") or 0.0
    if not duration and audio_probe:
        duration = audio_probe.get("duration_sec") or 0.0
    coverage = None
    if segments and duration:
        coverage = round(min(1.0, segments[-1]["end"] / float(duration)), 4)

    chars = sum(len(s["text"]) for s in segments)
    return {
        "json": str(json_path),
        "raw_txt": str(raw_path),
        "srt": str(srt_path),
        "segment_count": len(segments),
        "char_count": chars,
        "coverage": coverage,
        "audio_duration": duration,
    }


def run(state: dict, cfg: dict, model_dir: Path, force_model: str = "") -> dict:
    """转写入口：从 state 拿到音频 → 转写 → 落盘。"""
    tdir = Path(state["artifacts"]["task_dir"])
    media = state["artifacts"].get("media_path")
    if not media:
        state_error(state, "transcribe", "缺少媒体文件，无法转写")
        save_state(state, cfg)
        return {"ok": False, "reason": "缺少媒体文件"}

    media_path = Path(media)
    probe = state["artifacts"].get("media_probe") or {}
    if not probe.get("has_audio"):
        note = "媒体未检测到音频轨，无法转写人声"
        state_warning(state, "transcribe", note)
        state["text_source"] = "无音频轨"
        save_state(state, cfg)
        return {"ok": False, "reason": note, "no_audio": True}

    from dv_fetch import extract_audio  # 延迟导入，避免循环依赖

    audio = tdir / "media" / "audio16k.wav"
    extracted = extract_audio(media_path, audio, cfg)
    if not extracted.get("ok"):
        state_error(state, "extract_audio", extracted.get("reason", ""))
        save_state(state, cfg)
        return {"ok": False, "reason": extracted.get("reason", "")}
    state["artifacts"]["audio_path"] = extracted["path"]

    candidates, note = model_candidates(cfg, force_model)
    state["artifacts"]["model_choice_note"] = note
    log("模型候选链：{0}（{1}）".format(candidates, note))

    result = None
    tried = []
    for model_id in candidates:
        res = transcribe_audio(audio, cfg, model_id, model_dir)
        tried.append({"model": model_id, "ok": bool(res.get("ok")),
                      "reason": (res.get("reason") or "")[:200]})
        if res.get("ok"):
            result = res
            break
        log("模型 {0} 不可用：{1}；尝试下一档".format(
            model_id, (res.get("reason") or "")[:160]), "WARN")
    state["artifacts"]["model_attempts"] = tried
    if result is None:
        reason = "全部候选模型均加载或推理失败：{0}".format(tried)
        state_error(state, "transcribe", reason)
        save_state(state, cfg)
        return {"ok": False, "reason": reason}
    if len(tried) > 1:
        state_warning(state, "transcribe", "首选模型失败后降级成功：{0}".format(tried))
    if result.get("model") != candidates[0]:
        state_warning(state, "transcribe", "实际使用模型 {0} 低于首选 {1}".format(
            result.get("model"), candidates[0]))

    written = write_transcripts(result, tdir, extracted.get("probe"))

    # 16k 单声道 wav 往往比源文件还大，转写完成后按需清理（源文件仍在，可随时重抽）
    if not cfg["transcribe"].get("keep_wav", False):
        try:
            Path(extracted["path"]).unlink()
            state["artifacts"]["audio_path"] = ""
            log("已清理转写中间文件 audio16k.wav")
        except OSError:
            pass
    state["artifacts"]["transcript"] = written
    state["artifacts"]["transcribe_meta"] = {
        "model": result.get("model"),
        "language": result.get("language"),
        "language_probability": result.get("language_probability"),
        "elapsed_sec": result.get("elapsed_sec"),
        "coverage": written.get("coverage"),
    }
    state["text_source"] = state.get("text_source") or "在线视频语音转写"

    if written["segment_count"] == 0:
        state["status"] = "无人声"
        state_warning(state, "transcribe", "未识别到任何语音片段，判定为无人声或音轨不可用")
        state["stage"] = "TRANSCRIBED"
        save_state(state, cfg)
        return {"ok": True, "empty": True, "transcript": written}

    if written.get("coverage") is not None and written["coverage"] < 0.6:
        state_warning(state, "transcribe", "转写覆盖率仅 {0:.0%}，可能存在截断或静音段".format(
            written["coverage"]))
    if result.get("language") and not str(result["language"]).startswith("zh"):
        state_warning(state, "transcribe", "识别语种为 {0}，中文效果可能不佳".format(
            result["language"]))

    state["stage"] = "TRANSCRIBED"
    save_state(state, cfg)
    return {"ok": True, "transcript": written, "meta": state["artifacts"]["transcribe_meta"]}
