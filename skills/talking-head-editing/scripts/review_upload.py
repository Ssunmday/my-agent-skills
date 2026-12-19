#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
口播剪辑本地审图分批与审查说明组装模块

所属模块：talking-head-editing/scripts
职责边界：按每批最多 4 张拼图的预算为本地审图拼图自动分批，生成统一的 review_images（本地路径与格子索引）
          与 review_instructions（分批清单与检查项），供 talking_head.py 与 hyperframe_helper.py 复用。
关键副作用：无远端上传或网络副作用，仅解析本地拼图绝对路径。
"""

import os
from pathlib import Path
import shutil

MAX_SHEETS_PER_BATCH = 4


def _resolve_node_bin():
    """查找可用 Node.js 可执行文件，兼容 Unix nvm 与 Windows 安装目录。"""
    candidates = []
    env_node = os.environ.get("NODE_BIN")
    if env_node:
        candidates.append(env_node)
    for name in ("node", "node.exe"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    nvm_dir = Path.home() / ".nvm" / "versions" / "node"
    if nvm_dir.is_dir():
        for ver_dir in sorted(nvm_dir.iterdir(), reverse=True):
            for rel in (Path("bin") / "node", Path("node.exe")):
                cand = ver_dir / rel
                if cand.is_file():
                    candidates.append(str(cand))
    if os.name == "nt":
        for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            root = os.environ.get(env_key)
            if root:
                cand = Path(root) / "nodejs" / "node.exe"
                if cand.is_file():
                    candidates.append(str(cand))
    for path in candidates:
        if path and Path(path).is_file() and (os.name == "nt" or os.access(path, os.X_OK)):
            return path
    return None


def build_review_payload(stage, sheets, checklist, work_dir=None):
    """
    为本地审图拼图自动分批并组装统一的审查说明结构。

    参数：
      stage: 审图阶段标识（inspect / verify / hyperframes）
      sheets: 拼图列表，每项为 {"id": str, "file": str, "tiles": list}
      checklist: 当前阶段重点核查项列表
      work_dir: 保留参数位（兼容旧调用）
    返回：
      包含 review_images 与 review_instructions 的字典
    """
    _ = work_dir
    review_images = []
    batches_map = {}
    for idx, item in enumerate(sheets):
        batch_no = idx // MAX_SHEETS_PER_BATCH + 1
        entry = {
            "id": item["id"],
            "file": str(Path(item["file"]).resolve()),
            "batch": batch_no,
            "tiles": item.get("tiles", []),
        }
        review_images.append(entry)
        batches_map.setdefault(batch_no, []).append(item["id"])

    batches = [{"batch": no, "image_ids": ids} for no, ids in sorted(batches_map.items())]
    instructions = {
        "stage": stage,
        "batch_policy": (
            f"每批最多审查 {MAX_SHEETS_PER_BATCH} 张拼图；本次共 {len(batches)} 批，"
            "请按 batch 顺序查看全部本地拼图文件，并将文字观察结论记录到任务审查记录中后再决定是否修订。"
        ),
        "checklist": checklist,
        "batches": batches,
    }
    return {
        "review_images": review_images,
        "review_instructions": instructions,
    }
