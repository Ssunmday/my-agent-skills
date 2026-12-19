# -*- coding: utf-8 -*-
"""环境引导：独立虚拟环境、依赖安装、ffmpeg 就位、配置生成、模型预取。

用基础 Python 运行（不需要 venv 已就绪）：
    python bootstrap.py install
    python bootstrap.py models --model small
    python bootstrap.py doctor
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dv_core import (  # noqa: E402,I001
    default_workdir,
    ensure_dirs,
    ensure_utf8_stdout,
    get_ffmpeg,
    load_config,
    log,
    ts_now,
    wpaths,
)

PINNED = [
    "faster-whisper==1.2.1",
    "imageio-ffmpeg==0.6.0",
    "yt-dlp==2026.8.19",
    "openpyxl==3.1.5",
    "requests",
    "python-dotenv",
]

INDEXES = [
    "https://mirrors.aliyun.com/pypi/simple/",
    "https://pypi.org/simple/",
    "https://mirrors.cloud.tencent.com/pypi/simple/",
]
HF_ENDPOINTS = ["https://hf-mirror.com", "https://huggingface.co"]


def venv_dir(root: Path) -> Path:
    return root / ".venv"


def venv_python(root: Path) -> Path:
    if os.name == "nt":
        return venv_dir(root) / "Scripts" / "python.exe"
    return venv_dir(root) / "bin" / "python"


def run(cmd, timeout=1800, env=None):
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=env)
    return proc.returncode, (proc.stdout or ""), (proc.stderr or "")


def cmd_install(args) -> int:
    cfg = load_config()
    paths = ensure_dirs(cfg)
    root = paths["root"]
    log("工作目录：{0}".format(root))

    vpy = venv_python(root)
    if not vpy.exists():
        log("创建独立虚拟环境：{0}".format(venv_dir(root)))
        code, out, err = run([sys.executable, "-m", "venv", str(venv_dir(root))])
        if code != 0:
            log("虚拟环境创建失败：{0}".format((err or out)[-400:]), "ERROR")
            return 2
    else:
        log("复用已有虚拟环境：{0}".format(venv_dir(root)))

    env = dict(os.environ)
    env["HF_ENDPOINT"] = env.get("HF_ENDPOINT", HF_ENDPOINTS[0])
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"

    installed = False
    errors = []
    for index in INDEXES:
        log("尝试依赖源：{0}".format(index))
        code, out, err = run([str(vpy), "-m", "pip", "install", "--only-binary=:all:",
                              "-i", index] + PINNED, env=env)
        if code == 0:
            installed = True
            break
        errors.append("{0}: {1}".format(index, (err or out).strip()[-300:]))
        log("该源安装失败，换下一个", "WARN")
    if not installed:
        log("依赖安装失败：\n" + "\n".join(errors), "ERROR")
        return 3
    log("依赖安装完成")

    # ffmpeg 就位检查
    shutil.which("ffmpeg")
    exe, note = get_ffmpeg()
    if exe:
        marker = paths["bin"] / "ffmpeg_path.txt"
        marker.write_text("{0}\n{1}\n{2}\n".format(exe, note, ts_now()), encoding="utf-8")
        log("ffmpeg 可用（来源 {0}）：{1}".format(note, exe))
    else:
        log("未找到 ffmpeg，媒体校验与音频抽取将不可用", "ERROR")

    # 生成实际配置
    cfg_file = paths["config"] / "config.json"
    if not cfg_file.exists():
        example = Path(__file__).resolve().parent.parent / "assets" / "config.example.json"
        if example.exists():
            cfg_file.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
            log("已生成配置：{0}".format(cfg_file))
    return 0


SNAP_SCRIPT = (
    "import os,sys\n"
    "os.environ.setdefault('HF_ENDPOINT', sys.argv[3])\n"
    "os.environ.setdefault('HF_HUB_DISABLE_SYMLINKS_WARNING','1')\n"
    "from huggingface_hub import snapshot_download\n"
    "repo = 'Systran/faster-whisper-' + sys.argv[1]\n"
    "p = snapshot_download(repo_id=repo, cache_dir=sys.argv[2])\n"
    "print('SNAP_OK', p)\n"
)

LOAD_SCRIPT = (
    "import sys\n"
    "from faster_whisper import WhisperModel\n"
    "m = WhisperModel(sys.argv[1], device='cpu', compute_type='int8')\n"
    "print('LOAD_OK')\n"
)


def plain_model_dir(model_dir: Path, model: str) -> Path:
    return model_dir.parent / (model_dir.name + "-plain") / ("faster-whisper-" + model)


def rebuild_plain(model_dir: Path, model: str) -> tuple:
    """把 HF cache 里的完整 blob 重建为 plain 模型目录。

    Windows 未开启开发者模式时 huggingface_hub 无法创建符号链接，
    snapshot 目录会留下 0 字节文件，而 blobs/ 里的数据是完好的。
    """
    plain = plain_model_dir(model_dir, model)
    repo = model_dir / ("models--Systran--faster-whisper-" + model)
    trees = list((repo / "trees").glob("*.json")) if repo.exists() else []
    if not trees:
        return (plain / "model.bin").exists(), "无 trees 记录，无法重建"
    files = json.loads(trees[0].read_text(encoding="utf-8")).get("files", {})
    plain.mkdir(parents=True, exist_ok=True)
    copied = []
    for name, info in files.items():
        if name in (".gitattributes", "README.md"):
            continue
        blob = repo / "blobs" / info["blob_id"]
        if not blob.exists() and info.get("size"):
            # LFS 文件的 blob_id 是 sha1，实际存储名是 etag，按大小匹配
            for cand in (repo / "blobs").iterdir():
                if cand.is_file() and cand.stat().st_size == info["size"]:
                    blob = cand
                    break
        if not blob.exists():
            continue
        target = plain / name
        shutil.copy2(blob, target)
        copied.append("{0}({1}B)".format(name, target.stat().st_size))
    ok = (plain / "model.bin").exists() and (plain / "model.bin").stat().st_size > 1024
    return ok, "重建文件：" + ", ".join(copied) if copied else "未复制到任何文件"


def ensure_model(vpy: Path, model: str, model_dir: Path) -> bool:
    """确保某档模型可用：plain 已存在则跳过，否则下载并重建，最后加载验证。"""
    plain = plain_model_dir(model_dir, model)
    if (plain / "model.bin").exists() and (plain / "model.bin").stat().st_size > 1024:
        log("{0}: plain 目录已就绪（{1}）".format(model, plain))
        return True

    log("{0}: 开始下载".format(model))
    got_snapshot = False
    errors = []
    for endpoint in HF_ENDPOINTS:
        env = dict(os.environ)
        env["HF_ENDPOINT"] = endpoint
        env["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
        code, out, err = run([str(vpy), "-c", SNAP_SCRIPT, model, str(model_dir), endpoint],
                             timeout=1800, env=env)
        if code == 0 and "SNAP_OK" in out:
            got_snapshot = True
            log("{0}: 快照下载完成（{1}）".format(model, endpoint))
            break
        errors.append("{0}: {1}".format(endpoint, (err or out).strip()[-200:]))
        log("{0}: 源 {1} 失败，换下一个".format(model, endpoint), "WARN")

    ok, note = rebuild_plain(model_dir, model)
    if not ok:
        log("{0}: 重建 plain 目录失败（{1}）；下载错误：{2}".format(
            model, note, " | ".join(errors)), "ERROR")
        return False
    log("{0}: plain 目录就绪（{1}）".format(model, note))

    code, out, err = run([str(vpy), "-c", LOAD_SCRIPT, str(plain)], timeout=600,
                         env=dict(os.environ))
    if code == 0 and "LOAD_OK" in out:
        log("{0}: 加载验证通过".format(model))
        return True
    log("{0}: 加载验证失败：{1}".format(model, (err or out).strip()[-300:]), "ERROR")
    return False


def cmd_models(args) -> int:
    cfg = load_config()
    paths = ensure_dirs(cfg)
    vpy = venv_python(paths["root"])
    if not vpy.exists():
        log("虚拟环境不存在，请先执行 install", "ERROR")
        return 2
    tcfg = cfg["transcribe"]
    models = [args.model] if args.model else [tcfg["model"]] + list(tcfg.get("fallback_models") or [])
    model_dir = paths["models"]
    model_dir.mkdir(parents=True, exist_ok=True)

    failed = []
    for model in models:
        if not ensure_model(vpy, model, model_dir):
            failed.append(model)
    if failed:
        log("以下模型未能就绪：{0}".format(failed), "ERROR")
        return 3
    log("全部模型就绪：{0}".format(models))
    return 0


def cmd_doctor(args) -> int:
    cfg = load_config()
    paths = wpaths(cfg)
    root = paths["root"]
    report = {
        "generated_at": ts_now(),
        "skill_root": str(Path(__file__).resolve().parent.parent),
        "workdir": str(root),
        "workdir_exists": root.exists(),
        "venv": str(venv_dir(root)),
        "venv_exists": venv_python(root).exists(),
        "python_venv": "",
        "ffmpeg": {},
        "packages": {},
        "models": {},
        "excel": str(paths["out"] / cfg["excel"]["filename"]),
        "excel_exists": (paths["out"] / cfg["excel"]["filename"]).exists(),
        "sync": {
            "feishu_enabled": bool(cfg["sync"]["feishu"].get("enabled")),
            "notion_enabled": bool(cfg["sync"]["notion"].get("enabled")),
        },
        "memory_mb_available": None,
    }
    vpy = venv_python(root)
    if vpy.exists():
        code, out, err = run([str(vpy), "--version"])
        report["python_venv"] = (out or err).strip()
        code, out, err = run([str(vpy), "-m", "pip", "list", "--format=json"], timeout=180)
        try:
            pkgs = {}
            for p in json.loads(out):
                key = p["name"].lower()
                pkgs[key] = p["version"]
                pkgs[key.replace("-", "_")] = p["version"]
                pkgs[key.replace("_", "-")] = p["version"]
            for name in ("faster-whisper", "ctranslate2", "onnxruntime", "av", "numpy",
                         "yt-dlp", "imageio-ffmpeg", "openpyxl", "requests",
                         "huggingface-hub", "tokenizers"):
                report["packages"][name] = pkgs.get(name, "MISSING")
        except Exception as exc:  # noqa: BLE001
            report["packages"]["__error__"] = str(exc)

    exe, note = get_ffmpeg()
    report["ffmpeg"] = {"path": exe, "source": note, "ok": bool(exe)}
    if exe:
        code, out, err = run([exe, "-version"], timeout=60)
        report["ffmpeg"]["version"] = (out or "").splitlines()[0] if out else (err or "")[:120]

    model_dir = paths["models"]
    plain_root = model_dir.parent / (model_dir.name + "-plain")
    found = []
    for root in (model_dir, plain_root):
        if not root.exists():
            continue
        for child in sorted(root.iterdir()):
            if child.is_dir() and any(child.rglob("model.bin")):
                found.append(child.name)
    report["models"] = {
        "cache_dir": str(model_dir),
        "plain_dir": str(plain_root),
        "downloaded": sorted(set(found)),
        "usable": bool(found),
    }

    try:
        from dv_core import available_mem_mb
        report["memory_mb_available"] = available_mem_mb()
    except Exception:
        pass

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    ensure_utf8_stdout()
    parser = argparse.ArgumentParser(description="douyin-video-notes 环境引导")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("install")
    p_models = sub.add_parser("models")
    p_models.add_argument("--model", default="")
    sub.add_parser("doctor")
    args = parser.parse_args()
    if args.cmd == "install":
        return cmd_install(args)
    if args.cmd == "models":
        return cmd_models(args)
    if args.cmd == "doctor":
        return cmd_doctor(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
