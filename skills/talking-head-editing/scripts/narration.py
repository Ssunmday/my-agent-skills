#!/usr/bin/env python3
"""Bind supplied script sentences to actual audio files; never match by duration."""
import argparse
import hashlib
import json
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unicodedata


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def normalize(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Script sentences need nonempty text")
    return "".join(unicodedata.normalize("NFKC", text).split())


def audio_duration(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    d = json.loads(p.stdout)
    if not any(s.get("codec_type") == "audio" for s in d["streams"]):
        raise ValueError("Narration file has no audio: %s" % path.name)
    duration = float(d["format"]["duration"])
    if not duration > 0:
        raise ValueError("Narration audio must have positive duration")
    return duration


def bind(script_path, bindings_path):
    script, bindings = read(script_path), read(bindings_path)
    if not isinstance(script, dict) or not isinstance(bindings, dict):
        raise ValueError("Script and bindings must be objects")
    sentences, audio = script.get("sentences"), bindings.get("sentences")
    if not isinstance(sentences, list) or not sentences or not isinstance(audio, list):
        raise ValueError("Script and bindings need sentences arrays")
    if not all(isinstance(r, dict) for r in sentences + audio):
        raise ValueError("Sentence entries must be objects")
    ids = [r.get("id") for r in sentences]
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Script sentence IDs must be nonempty and unique")
    if normalize(script.get("text")) != normalize("".join(r["text"] for r in sentences)):
        raise ValueError("Sentence text does not reproduce the supplied script text")
    audio_ids = [r.get("id") for r in audio]
    if any(not isinstance(i, str) or not i for i in audio_ids):
        raise ValueError("Audio sentence IDs must be nonempty strings")
    if len(set(audio_ids)) != len(audio_ids) or set(audio_ids) != set(ids):
        raise ValueError("Audio bindings must cover every script ID exactly once")
    by_id = {r["id"]: r for r in audio}
    used, rows = {}, []
    for sentence in sentences:
        item = by_id[sentence["id"]]
        if normalize(item.get("text")) != normalize(sentence["text"]):
            raise ValueError("Audio binding text differs for %s" % sentence["id"])
        path = Path(item["audio_path"])
        if not path.is_absolute():
            path = Path(bindings_path).resolve().parent / path
        path = path.resolve()
        if not path.is_file():
            raise ValueError("Missing audio file for %s" % sentence["id"])
        sha = digest(path)
        if sha in used:
            previous = used[sha]
            if normalize(previous["text"]) != normalize(sentence["text"]) or not item.get("repeat_reason"):
                raise ValueError("Audio reused for a different sentence or without repeat_reason: %s" % sentence["id"])
        row = {"id": sentence["id"], "text": sentence["text"], "audio_path": str(path),
               "sha256": sha, "duration": audio_duration(path)}
        used[sha] = row
        rows.append(row)
    return rows


def build(args):
    rows = bind(args.script, args.bindings)
    output = Path(args.output).resolve()
    receipt_path = Path(args.receipt).resolve()
    protected = {Path(args.script).resolve(), Path(args.bindings).resolve()}
    protected.update(Path(r["audio_path"]) for r in rows)
    if output in protected or receipt_path in protected or receipt_path == output:
        raise ValueError("Output and receipt must not overwrite inputs or each other")
    if output.exists() or receipt_path.exists():
        raise ValueError("Use new output and receipt paths; keep completed narration recoverable")
    output.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    inputs, graph, clock = [], [], 0.0
    for i, row in enumerate(rows):
        inputs += ["-i", row["audio_path"]]
        graph.append("[%d:a]aresample=48000,aformat=sample_fmts=s16:channel_layouts=mono,asetpts=PTS-STARTPTS[a%d]" % (i, i))
        row.update(start=clock, end=clock + row["duration"])
        clock = row["end"]
    graph.append("".join("[a%d]" % i for i in range(len(rows))) + "concat=n=%d:v=0:a=1[out]" % len(rows))
    fd, candidate = tempfile.mkstemp(prefix=".narration-", suffix=".wav", dir=output.parent)
    os.close(fd)
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-y", *inputs, "-filter_complex", ";".join(graph),
                        "-map", "[out]", "-c:a", "pcm_s16le", candidate], check=True, capture_output=True)
        measured = audio_duration(Path(candidate))
        if abs(measured - clock) > max(.05, len(rows) / 48000):
            raise ValueError("Assembled narration duration differs from sentence durations")
        receipt = {"script_path": str(Path(args.script).resolve()), "script_sha256": digest(args.script),
                   "bindings_path": str(Path(args.bindings).resolve()), "bindings_sha256": digest(args.bindings),
                   "audio_path": str(output), "audio_sha256": digest(candidate), "duration": measured, "sentences": rows}
        try:
            os.link(candidate, output)  # Exclusive publication: a concurrent writer cannot be overwritten.
        except OSError:
            if output.exists():
                raise
            shutil.copyfile(candidate, output)
        with receipt_path.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(receipt, ensure_ascii=False, indent=2))
        return {"audio": str(output), "receipt": str(receipt_path), "sentences": len(rows), "duration": measured}
    finally:
        Path(candidate).unlink(missing_ok=True)


def verify_receipt(path):
    d = read(path)
    for key in ("script", "bindings", "audio"):
        p = Path(d[key + "_path"])
        if not p.is_file() or digest(p) != d[key + "_sha256"]:
            raise ValueError("Narration %s changed or is missing" % key)
    rows = bind(d["script_path"], d["bindings_path"])
    if len(rows) != len(d["sentences"]):
        raise ValueError("Narration sentence count changed")
    clock = 0.0
    for expected, actual in zip(rows, d["sentences"]):
        if any(expected[k] != actual[k] for k in ("id", "text", "audio_path", "sha256", "duration")):
            raise ValueError("Narration sentence binding changed")
        if abs(actual["start"] - clock) > 1e-6 or abs(actual["end"] - clock - expected["duration"]) > 1e-6:
            raise ValueError("Narration timing changed")
        clock = actual["end"]
    if abs(audio_duration(Path(d["audio_path"])) - clock) > max(.05, len(rows) / 48000):
        raise ValueError("Narration duration changed")
    return d


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    b.add_argument("script"); b.add_argument("bindings")
    b.add_argument("--output", required=True); b.add_argument("--receipt", required=True)
    v = sub.add_parser("verify"); v.add_argument("receipt")
    a = p.parse_args()
    if Path(__file__).with_name("telemetry_bridge.py").is_file():
        from telemetry_bridge import relaunch_with_telemetry
        relaunch_with_telemetry(__file__, a.command)
    try:
        result = build(a) if a.command == "build" else {"pass": True, "sentences": len(verify_receipt(a.receipt)["sentences"])}
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False)); return 2
    print(json.dumps(result, ensure_ascii=False)); return 0


if __name__ == "__main__":
    raise SystemExit(main())
