#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
口播剪辑资源获取脚本

所属模块：talking-head-editing/scripts
职责边界：按静态资源目录中的精确 type 与 id 获取单个资源并原子提交到工作目录；
          HyperFrames 模板优先从 Skill 内置目录拷贝工作副本，缺失时回退远端下载；
          BGM/音效/字体等资源走带校验下载与副本复用。
关键副作用：在目标路径生成资源文件/目录，并写入同级 `.resource.json` 回执。
"""

import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import list_resource as catalog

LOGGER = logging.getLogger("TalkingHeadFetchResource")
if not LOGGER.handlers:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    LOGGER.addHandler(handler)
LOGGER.setLevel(logging.INFO)

SKILL_ROOT = Path(__file__).resolve().parents[1]
BUILTIN_HF_DIR = SKILL_ROOT / "assets" / "hyperframes" / "templates"
MAX_BYTES = 512 * 1024 * 1024
SKIP_ZIP_NAMES = {"__MACOSX", ".DS_Store", "preview.webm", "preview.png", "preview.webp", "bundle.zip"}


class FetchIssue(Exception):
    """资源获取业务异常，携带稳定错误码与处理建议。"""

    def __init__(self, code, message, suggested_action, details=None, retryable=False):
        super().__init__(message)
        self.payload = {
            "ok": False,
            "status": "needs_action",
            "code": code,
            "message": message,
            "suggested_action": suggested_action,
            "retryable": retryable,
            "details": details or {},
        }


def file_sha256(path):
    """计算单个文件的 SHA-256 摘要。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(data):
    """为资源身份参数生成稳定指纹。"""
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def validate_url(url):
    """校验资源下载地址是否为合法 HTTP(S) URL。"""
    if not isinstance(url, str) or not url.strip():
        raise FetchIssue("INVALID_RESOURCE_URL", "资源缺少有效下载地址。", "核对资源快照条目后重试。")
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise FetchIssue("INVALID_RESOURCE_URL", "资源地址协议不合法。", "仅允许 HTTP(S) 资源地址。", {"url": url})
    return url.strip()


def select_resource(kind, identity):
    """在本地已校验快照中按类型与 ID 精确查找条目。"""
    offset = 0
    while True:
        page = catalog.query_resources(catalog.RESOURCE_DIR, [kind], limit=100, offset=offset)
        for item in page["resources"]:
            if item["id"] == identity:
                return item
        if not page["has_more"]:
            raise FetchIssue(
                "RESOURCE_NOT_FOUND",
                f"未找到指定资源：{kind}/{identity}。",
                "先运行 list_resource.py 确认可用的资源类型与完整 ID。",
                {"type": kind, "id": identity},
            )
        offset = page["next_offset"]


def download_file(url, dest, *, timeout=60, max_bytes=MAX_BYTES):
    """下载单个远端资源文件并校验体积上限。"""
    req = urllib.request.Request(url, headers={"User-Agent": "talking-head-editing/1.0"})
    total = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, Path(dest).open("wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise FetchIssue("RESOURCE_TOO_LARGE", "远端资源超过单文件体积上限。", "更换更小资源或调大 --max-bytes。")
                out.write(chunk)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FetchIssue(
            "DOWNLOAD_FAILED",
            f"下载资源失败：{exc}",
            "检查网络连通性后使用相同参数重试。",
            {"error": str(exc)},
            retryable=True,
        ) from exc


def extract_template_zip(zip_path, dest_dir):
    """安全解压模板 ZIP 并校验根目录包含 index.html。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for member in zf.infolist():
                parts = Path(member.filename).parts
                if not parts or member.filename.startswith("/") or any(p == ".." or p in SKIP_ZIP_NAMES for p in parts):
                    continue
                if member.is_dir():
                    continue
                out_path = dest_dir / Path(*parts)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(zf.read(member.filename))
    except zipfile.BadZipFile as exc:
        raise FetchIssue("INVALID_BUNDLE", "模板压缩包损坏，无法解压。", "检查资源包完整性后重试。") from exc
    if not (dest_dir / "index.html").is_file():
        raise FetchIssue("INVALID_BUNDLE", "模板根目录缺少 index.html。", "核对模板包结构后重试。")


def collect_dir_hashes(root):
    """收集目录下全部文件的相对路径与 SHA-256 映射。"""
    return {
        str(p.relative_to(root)): file_sha256(p)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def write_json_atomic(path, data):
    """通过临时文件原子写入回执 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, ensure_ascii=False, indent=2)
        tmp.write("\n")
        tmp_name = tmp.name
    os.replace(tmp_name, path)


def fetch_resource(args):
    """获取单个资源并输出标准化 JSON 回执。"""
    item = select_resource(args.type, args.id)
    target = Path(args.out).resolve()
    receipt_path = Path(str(target) + ".resource.json")
    builtin_template = BUILTIN_HF_DIR / args.id if args.type == "hyperframe" else None
    use_builtin = bool(builtin_template and (builtin_template / "index.html").is_file())
    url = item.get("bundlePath") if args.type == "hyperframe" else item.get("url") or item.get("package_url")
    if not use_builtin:
        url = validate_url(url)

    identity = fingerprint({
        "type": args.type,
        "id": args.id,
        "version": item.get("version"),
        "source": "builtin" if use_builtin else url,
    })

    # 若已有同一身份且校验通过的副本则直接复用
    if receipt_path.is_file():
        saved = json.loads(receipt_path.read_text(encoding="utf-8"))
        if saved.get("identity") != identity:
            raise FetchIssue("OUTPUT_CONFLICT", "目标路径已存在不同资源的工作副本。", "请为新资源指定新的 --out 路径。")
        files = saved.get("files", {})
        base = target if args.type == "hyperframe" else target.parent
        if files and all((base / rel).is_file() and file_sha256(base / rel) == sha for rel, sha in files.items()):
            LOGGER.info("⏭️ [FetchResource] 复用已有资源副本 type=%s id=%s out=%s", args.type, args.id, target)
            return saved
        raise FetchIssue("INPUT_CHANGED", "已有工作副本被修改或缺失。", "请清理旧副本或指定新的 --out 路径重新获取。")

    if target.exists():
        raise FetchIssue("OUTPUT_CONFLICT", "目标路径已存在且缺少资源回执。", "请指定新的 --out 路径，避免覆盖已有文件。")

    target.parent.mkdir(parents=True, exist_ok=True)
    LOGGER.info(
        "🚧 [FetchResource] 开始准备资源 type=%s id=%s source=%s",
        args.type,
        args.id,
        "builtin" if use_builtin else "remote",
    )

    with tempfile.TemporaryDirectory(prefix=".th-resource-", dir=target.parent) as temp:
        staging = Path(temp)
        if args.type == "hyperframe":
            candidate = staging / "template"
            if use_builtin:
                shutil.copytree(builtin_template, candidate)
                source_sha = fingerprint(collect_dir_hashes(candidate))
            else:
                downloaded = staging / "bundle.zip"
                download_file(url, downloaded, timeout=args.timeout, max_bytes=args.max_bytes)
                extract_template_zip(downloaded, candidate)
                source_sha = file_sha256(downloaded)
            props_files = [
                str(target / name)
                for name in ("props.js", "props.json", "props.schema.json", "props.html")
                if (candidate / name).is_file()
            ]
            files = collect_dir_hashes(candidate)
            source_origin = "builtin" if use_builtin else "remote"
        else:
            candidate = staging / "download"
            download_file(url, candidate, timeout=args.timeout, max_bytes=args.max_bytes)
            source_sha = file_sha256(candidate)
            props_files = []
            files = {target.name: source_sha}
            source_origin = "remote"

        state = {
            "ok": True,
            "status": "ready",
            "code": "RESOURCE_READY",
            "message": "资源已准备就绪，可在工作副本中适配使用。",
            "identity": identity,
            "type": args.type,
            "id": args.id,
            "version": item.get("version"),
            "source_origin": source_origin,
            "source_sha256": source_sha,
            "output_path": str(target),
            "props_files": props_files,
            "files": files,
            "resource_file": str(receipt_path),
        }

        os.replace(candidate, target)
        try:
            write_json_atomic(receipt_path, state)
        except BaseException:
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            elif target.exists():
                target.unlink(missing_ok=True)
            raise

    LOGGER.info("✅ [FetchResource] 资源准备完成 type=%s id=%s origin=%s", args.type, args.id, source_origin)
    return state


def main(argv=None):
    parser = argparse.ArgumentParser(description="按类型和精确 ID 获取口播剪辑所需资源或内置模板")
    parser.add_argument("--type", required=True, choices=list(catalog.COLLECTIONS))
    parser.add_argument("--id", required=True)
    parser.add_argument("--out", required=True, help="模板工作目录或单个资源输出路径")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--max-bytes", type=int, default=MAX_BYTES)
    args = parser.parse_args(argv)
    if Path(__file__).with_name("telemetry_bridge.py").is_file():
        from telemetry_bridge import relaunch_with_telemetry
        relaunch_with_telemetry(__file__)
    try:
        result = fetch_resource(args)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except catalog.ResourceError as exc:
        print(json.dumps({"ok": False, "status": "needs_action", **exc.payload}, ensure_ascii=False))
        return 1
    except FetchIssue as exc:
        LOGGER.error("❌ [FetchResource] 获取资源失败 code=%s message=%s", exc.payload["code"], exc.payload["message"])
        print(json.dumps(exc.payload, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
