# -*- coding: utf-8 -*-
"""保存层：Markdown / JSON 落盘 + Excel 汇总表安全写入与去重。

原则：
- 完整文案保存在独立文件，Excel 只存摘要与路径，避免长文本被截断；
- 同一视频重复提交时更新已有记录，本地文件按内容哈希去重；
- 写入采用安全替换（临时文件 + os.replace）；Excel 被占用时排队待写，绝不覆盖损坏原表；
- 外部文本按普通文本写入，避免被识别为公式。
"""
from __future__ import annotations

from pathlib import Path

from dv_core import (  # noqa: I001
    EXCEL_COLUMNS,
    append_jsonl,
    atomic_write_json,
    atomic_write_text,
    excel_safe_text,
    load_registry,
    read_jsonl,
    register_task,
    safe_slug,
    save_registry,
    save_state,
    state_warning,
    ts_now,
    wpaths,
    to_simplified,
)

SHEET_NAME = "视频笔记"


# --------------------------------------------------------------------------
# 报告渲染
# --------------------------------------------------------------------------
def render_report(state: dict, notes: dict) -> str:
    head = [
        "# {0}".format(state.get("title") or "（无标题）"),
        "",
        "| 项 | 值 |",
        "| --- | --- |",
        "| 任务 ID | {0} |".format(state.get("task_id", "")),
        "| 视频 ID | {0} |".format(state.get("video_id") or "（未取到）"),
        "| 作者 | {0} |".format(state.get("author") or "（未取到）"),
        "| 来源链接 | {0} |".format(state.get("source", "")),
        "| 最终链接 | {0} |".format(state.get("artifacts", {}).get("final_url", "")),
        "| 时长 | {0} |".format(
            "{0} 秒".format(state.get("duration_sec")) if state.get("duration_sec") else "（未取到）"),
        "| 文字来源 | {0} |".format(state.get("text_source") or "（未标注）"),
        "| 处理时间 | {0} |".format(state.get("updated_at", "")),
        "| 处理状态 | {0} |".format(state.get("status", "")),
        "",
    ]

    body = []
    if notes.get("summary"):
        body += ["## 摘要", "", notes["summary"].strip(), ""]
    points = notes.get("key_points") or []
    if points:
        body += ["## 核心观点", ""]
        body += ["{0}. {1}".format(i, p) for i, p in enumerate(points, 1)]
        body += [""]
    steps = notes.get("steps") or []
    if steps:
        body += ["## 操作步骤", ""]
        body += ["{0}. {1}".format(i, s) for i, s in enumerate(steps, 1)]
        body += [""]
    stamps = notes.get("timestamps") or []
    if stamps:
        body += ["## 关键结论时间戳", "", "| 时间 | 结论 |", "| --- | --- |"]
        for item in stamps:
            body.append("| {0} | {1} |".format(
                item.get("time", ""), str(item.get("point", "")).replace("|", "/")))
        body += [""]

    trade = notes.get("trade_notes") or {}
    if notes.get("is_trading_video") and isinstance(trade, dict) and trade:
        body += ["## 交易要素（仅记录作者陈述，未经验证）", "",
                 "| 要素 | 内容 |", "| --- | --- |"]
        labels = [
            ("symbol", "交易品种"),
            ("timeframe", "周期"),
            ("range_definition", "区间定义"),
            ("entry", "入场条件"),
            ("stop_loss", "止损"),
            ("take_profit", "止盈"),
            ("invalidation", "失效条件"),
        ]
        for key, label in labels:
            value = str(trade.get(key) or "未说明")
            body.append("| {0} | {1} |".format(label, value.replace("|", "/")))
        body += [""]
        for key, label in (("author_claims", "作者原话"),
                           ("ai_inference", "AI 推断"),
                           ("to_verify", "待验证假设")):
            if trade.get(key):
                body += ["**{0}**：{1}".format(label, trade[key]), ""]

    pending = notes.get("pending_check") or []
    if pending:
        body += ["## 待核对事项", ""]
        body += ["- {0}".format(p) for p in pending]
        body += [""]
    missing = notes.get("missing_info") or []
    if missing:
        body += ["## 信息缺失", ""]
        body += ["- {0}".format(m) for m in missing]
        body += [""]

    warnings = state.get("warnings") or []
    if warnings:
        body += ["## 过程告警", ""]
        for item in warnings:
            body.append("- [{0}] {1}".format(item.get("step", ""), item.get("note", "")))
        body += [""]

    errors = state.get("errors") or []
    if errors:
        body += ["## 错误记录", ""]
        for item in errors:
            body.append("- [{0}] {1}".format(item.get("step", ""), item.get("reason", "")))
        body += [""]

    transcript = state.get("artifacts", {}).get("transcript") or {}
    body += [
        "## 附件路径",
        "",
        "- 完整文案：{0}".format(notes.get("cleaned_path", "")),
        "- 原始转写 TXT：{0}".format(transcript.get("raw_txt", "")),
        "- 字幕 SRT：{0}".format(transcript.get("srt", "")),
        "- 带时间戳 JSON：{0}".format(transcript.get("json", "")),
        "",
        "> 说明：本报告的语音转写来自音频；未对视频画面做识别，因此不包含图表、屏幕文字或画面中交易点位的判读结论。",
        "",
    ]
    return "\n".join(head + body)


# --------------------------------------------------------------------------
# 纯文本结果（默认输出）
# --------------------------------------------------------------------------
BAR = "-" * 56


def fmt_duration(seconds) -> str:
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return "（未取到）"
    if total <= 0:
        return "（未取到）"
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return "{0}小时{1}分{2}秒".format(hours, minutes, secs)
    if minutes:
        return "{0}分{1}秒".format(minutes, secs)
    return "{0}秒".format(secs)


def render_text(state: dict, notes: dict) -> str:
    """生成简洁纯文本结果：人可读、可直接复制，不依赖任何表格软件。"""
    lines = []
    title = (state.get("title") or "（无标题）").strip()
    lines += [title, BAR]
    for label, value in (
        ("视频ID", state.get("video_id") or "（未取到）"),
        ("作者", state.get("author") or "（未取到）"),
        ("来源", state.get("source") or ""),
        ("时长", fmt_duration(state.get("duration_sec"))),
        ("文字来源", state.get("text_source") or "（未标注）"),
        ("处理时间", state.get("updated_at") or ""),
        ("处理状态", state.get("status") or ""),
    ):
        lines.append("{0}：{1}".format(label, value))
    lines.append("")

    if notes.get("summary"):
        lines += ["【摘要】", str(notes["summary"]).strip(), ""]

    points = notes.get("key_points") or []
    if points:
        lines.append("【核心观点】")
        lines += ["{0}. {1}".format(i, p) for i, p in enumerate(points, 1)]
        lines.append("")

    stamps = notes.get("timestamps") or []
    if stamps:
        lines.append("【关键时间戳】")
        lines += ["{0}  {1}".format(s.get("time", ""), s.get("point", "")) for s in stamps]
        lines.append("")

    steps = notes.get("steps") or []
    if steps:
        lines.append("【操作步骤】")
        lines += ["{0}. {1}".format(i, s) for i, s in enumerate(steps, 1)]
        lines.append("")

    trade = notes.get("trade_notes") or {}
    if notes.get("is_trading_video") and isinstance(trade, dict) and trade:
        lines.append("【交易要素】（仅记录作者陈述，未经验证）")
        for key, label in (("symbol", "交易品种"), ("timeframe", "周期"),
                           ("range_definition", "区间定义"), ("entry", "入场条件"),
                           ("stop_loss", "止损"), ("take_profit", "止盈"),
                           ("invalidation", "失效条件")):
            lines.append("{0}：{1}".format(label, trade.get(key) or "未说明"))
        for key, label in (("author_claims", "作者宣称"), ("ai_inference", "AI 推断"),
                           ("to_verify", "待验证假设")):
            if trade.get(key):
                lines.append("· {0}：{1}".format(label, trade[key]))
        lines.append("")

    cleaned = (notes.get("cleaned_text") or "").strip()
    if cleaned:
        lines += ["【完整文案】", cleaned, ""]

    pending = notes.get("pending_check") or []
    if pending:
        lines.append("【待核对】")
        lines += ["- " + str(p) for p in pending]
        lines.append("")

    missing = notes.get("missing_info") or []
    if missing:
        lines.append("【信息缺失】")
        lines += ["- " + str(m) for m in missing]
        lines.append("")

    errors = state.get("errors") or []
    if errors:
        lines.append("【未解决错误】")
        lines += ["- [{0}] {1}".format(e.get("step", ""), e.get("reason", "")) for e in errors]
        lines.append("")

    warnings = state.get("warnings") or []
    if warnings:
        lines.append("【过程告警】")
        lines += ["- [{0}] {1}".format(w.get("step", ""), w.get("note", "")) for w in warnings]
        lines.append("")

    transcript = state.get("artifacts", {}).get("transcript") or {}
    meta = state.get("artifacts", {}).get("transcribe_meta") or {}
    lines.append(BAR)
    tail = "转写模型 {0}".format(meta.get("model") or "（未转写）")
    if transcript.get("coverage") is not None:
        try:
            tail += "｜覆盖率 {0:.1%}".format(float(transcript["coverage"]))
        except (TypeError, ValueError):
            pass
    lines.append(tail)
    if transcript.get("raw_txt"):
        lines.append("原始转写：{0}".format(transcript["raw_txt"]))
    if transcript.get("srt"):
        lines.append("字幕文件：{0}".format(transcript["srt"]))
    lines.append("说明：转写来自音频，未识别画面，不含图表或屏幕文字判读结论。")
    return "\n".join(lines) + "\n"


def output_filename(state: dict, cfg: dict) -> str:
    date = (state.get("updated_at") or ts_now())[:10].replace("-", "")
    title = safe_slug(state.get("title") or "抖音视频", fallback="video", limit=30)
    parts = [date, title]
    vid = state.get("video_id")
    if vid:
        parts.append(str(vid))
    return "_".join(parts) + ".txt"


# --------------------------------------------------------------------------
# Excel
# --------------------------------------------------------------------------
def _excel_path(cfg: dict) -> Path:
    return wpaths(cfg)["out"] / cfg["excel"]["filename"]


def _cleanup_tmp(cfg: dict) -> None:
    """清理写入失败残留的临时文件，避免污染 out 目录。"""
    out_dir = wpaths(cfg)["out"]
    if not out_dir.exists():
        return
    for leftover in list(out_dir.glob("*.xlsx.tmp*")):
        try:
            leftover.unlink()
        except OSError:
            pass


def _row_values(state: dict, notes: dict, cfg: dict) -> dict:
    transcript = state.get("artifacts", {}).get("transcript") or {}
    sync = state.get("sync") or {}
    points = notes.get("key_points") or []
    return {
        "处理时间": state.get("updated_at", ts_now()),
        "视频ID": state.get("video_id", ""),
        "作者": state.get("author", ""),
        "标题": state.get("title", ""),
        "来源链接": state.get("source", ""),
        "时长": state.get("duration_sec") if state.get("duration_sec") else "",
        "文字来源": state.get("text_source", ""),
        "摘要": (notes.get("summary") or "").strip(),
        "核心观点": "\n".join("{0}. {1}".format(i, p) for i, p in enumerate(points, 1)),
        "处理状态": state.get("status", ""),
        "错误原因": "; ".join(e.get("reason", "") for e in (state.get("errors") or []))[:500],
        "完整文案路径": notes.get("cleaned_path", ""),
        "报告路径": notes.get("report_path", ""),
        "飞书同步状态": sync.get("feishu", "未配置"),
        "Notion同步状态": sync.get("notion", "未配置"),
    }


def _open_workbook(path: Path):
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    if path.exists():
        wb = load_workbook(str(path))
        ws = wb[SHEET_NAME] if SHEET_NAME in wb.sheetnames else wb.create_sheet(SHEET_NAME)
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = SHEET_NAME
    if ws.max_row == 1 and not ws.cell(row=1, column=1).value:
        headers = [name for name, _ in EXCEL_COLUMNS]
        for col, name in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col, value=name)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="4472C4")
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for col, (name, width) in enumerate(EXCEL_COLUMNS, start=1):
            ws.column_dimensions[ws.cell(row=1, column=col).column_letter].width = width
        ws.freeze_panes = "A2"
    return wb, ws


def _write_cell(ws, row: int, col: int, value):
    """外部文本按普通文本写入，避免被识别为公式。"""
    from openpyxl.styles import Alignment

    cell = ws.cell(row=row, column=col)
    raw = "" if value is None else value
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        cell.value = raw
        cell.data_type = "n"
    else:
        cell.value = excel_safe_text(raw)
        cell.data_type = "s"
    cell.alignment = Alignment(vertical="top", wrap_text=True)
    return cell


def _find_row(ws, video_id: str, content_hash: str) -> int:
    headers = [name for name, _ in EXCEL_COLUMNS]
    col_id = headers.index("视频ID") + 1
    for row in range(2, ws.max_row + 1):
        existing = ws.cell(row=row, column=col_id).value
        if video_id and existing and str(existing) == str(video_id):
            return row
    return 0


def _locate_row(ws, video_id: str, content_hash: str, state: dict, cfg: dict) -> int:
    """定位已有记录行：在线视频按视频ID，本地文件按内容哈希（经 registry）。"""
    headers = [name for name, _ in EXCEL_COLUMNS]
    if video_id:
        found = _find_row(ws, video_id, "")
        if found:
            return found
    if not content_hash:
        return 0
    reg = load_registry(cfg)
    entry = reg["by_hash"].get(content_hash) or reg["by_video_id"].get(video_id or "")
    if not entry:
        return 0
    row = entry.get("excel_row")
    try:
        row = int(row)
    except (TypeError, ValueError):
        return 0
    if row < 2 or row > ws.max_row:
        return 0
    # 校验该行确实属于同一来源，防止表格被手工编辑后误更新
    src_col = headers.index("来源链接") + 1
    existing = str(ws.cell(row=row, column=src_col).value or "")
    if existing and existing == str(state.get("source") or ""):
        return row
    return 0


def _pending_path(cfg: dict) -> Path:
    return wpaths(cfg)["index"] / "pending_writes.jsonl"


def upsert_excel(state: dict, notes: dict, cfg: dict) -> dict:
    """写入或更新 Excel 行。被占用时入队待写，不破坏原表。"""
    path = _excel_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    values = _row_values(state, notes, cfg)
    headers = [name for name, _ in EXCEL_COLUMNS]
    video_id = str(state.get("video_id") or "")
    content_hash = str(state.get("artifacts", {}).get("content_hash") or "")

    try:
        wb, ws = _open_workbook(path)
        row = _locate_row(ws, video_id, content_hash, state, cfg)
        if row == 0:
            row = ws.max_row + 1 if ws.max_row >= 1 else 2
        for col, name in enumerate(headers, start=1):
            _write_cell(ws, row, col, values.get(name, ""))
        tmp = path.with_name(path.name + ".tmp{0}".format(__import__("os").getpid()))
        wb.save(str(tmp))
        wb.close()
    except PermissionError as exc:
        reason = "Excel 文件被占用，已保留待写记录：{0}".format(exc)
        _cleanup_tmp(cfg)
        append_jsonl(_pending_path(cfg), {
            "task_id": state.get("task_id"), "video_id": video_id,
            "values": values, "reason": reason, "at": ts_now(),
        })
        state_warning(state, "excel", reason)
        save_state(state, cfg)
        return {"ok": False, "pending": True, "reason": reason}
    except Exception as exc:  # noqa: BLE001
        reason = "Excel 写入失败：{0}: {1}".format(type(exc).__name__, exc)
        _cleanup_tmp(cfg)
        state_warning(state, "excel", reason)
        save_state(state, cfg)
        return {"ok": False, "reason": reason}

    try:
        import os
        os.replace(str(tmp), str(path))
    except PermissionError as exc:
        reason = "Excel 文件被占用（替换阶段），已保留待写记录：{0}".format(exc)
        append_jsonl(_pending_path(cfg), {
            "task_id": state.get("task_id"), "video_id": video_id,
            "values": values, "reason": reason, "at": ts_now(),
        })
        try:
            Path(tmp).unlink()
        except OSError:
            pass
        state_warning(state, "excel", reason)
        save_state(state, cfg)
        return {"ok": False, "pending": True, "reason": reason}

    state["artifacts"]["excel_row"] = row
    register_task(cfg, video_id, content_hash, state["task_id"], excel_row=row)
    save_state(state, cfg)
    return {"ok": True, "row": row, "path": str(path)}


def flush_pending(cfg: dict) -> dict:
    """重试待写队列；成功一条移除一条。

    同一任务的多条待写只保留最新一条；任务目录已被删除的记录视为作废丢弃。
    """
    path = _pending_path(cfg)
    rows = read_jsonl(path)
    if not rows:
        return {"ok": True, "flushed": 0, "remaining": 0, "dropped": 0}

    tasks_root = wpaths(cfg)["tasks"]
    latest = {}
    for item in rows:
        key = item.get("task_id") or "__anonymous__"
        latest[key] = item  # 后写覆盖先写

    remaining = []
    flushed = 0
    dropped = 0
    for item in latest.values():
        tid = item.get("task_id")
        if tid and not (tasks_root / tid).exists():
            dropped += 1
            continue
        if flush_one(item, cfg):
            flushed += 1
        else:
            remaining.append(item)
    atomic_write_text(path, "".join(
        __import__("json").dumps(r, ensure_ascii=False) + "\n" for r in remaining))
    return {"ok": True, "flushed": flushed, "remaining": len(remaining), "dropped": dropped}


def flush_one(item: dict, cfg: dict) -> bool:
    """把一条待写记录直接写入 Excel（不经过任务状态）。"""
    path = _excel_path(cfg)
    headers = [name for name, _ in EXCEL_COLUMNS]
    values = item.get("values") or {}
    try:
        wb, ws = _open_workbook(path)
        video_id = str(item.get("video_id") or "")
        row = _find_row(ws, video_id, "") if video_id else 0
        if row == 0:
            row = ws.max_row + 1 if ws.max_row >= 1 else 2
        for col, name in enumerate(headers, start=1):
            _write_cell(ws, row, col, values.get(name, ""))
        import os
        tmp = path.with_name(path.name + ".tmp{0}".format(os.getpid()))
        wb.save(str(tmp))
        wb.close()
        os.replace(str(tmp), str(path))
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------
# 顶层
# --------------------------------------------------------------------------
def _simplify_notes(notes):
    """递归把 notes 里的所有字符串繁体转简体（归一化 Whisper 繁简混杂输出）。"""
    if isinstance(notes, dict):
        return {k: _simplify_notes(v) for k, v in notes.items()}
    if isinstance(notes, (list, tuple)):
        return [_simplify_notes(v) for v in notes]
    if isinstance(notes, str):
        return to_simplified(notes)
    return notes


def save_all(state: dict, cfg: dict, ai_result: dict) -> dict:
    """保存结果。

    主输出是一份简洁纯文本 `out/<日期>_<标题>_<视频ID>.txt`；
    任务目录内保留 cleaned.md / notes.json / report.md 便于追溯；
    Excel 汇总表按 output.format 或 excel.enabled 决定是否写入。
    """
    tdir = Path(state["artifacts"]["task_dir"])
    tdir.mkdir(parents=True, exist_ok=True)
    out_cfg = cfg.get("output") or {}
    keep = bool(out_cfg.get("keep_task_artifacts", True))

    # 先定稿状态，保证渲染出去的就是最终值
    state["stage"] = "SAVED"
    if state.get("status") != "无人声":
        errors = state.get("errors") or []
        steps = {e.get("step") for e in errors}
        if {"resolve", "download"} & steps:
            # 拿不到媒体即受限：需要用户提供本地文件或完成必要操作，不是普通失败
            state["status"] = "受限"
        elif errors:
            state["status"] = "部分完成"
        else:
            state["status"] = "已完成"

    notes = _simplify_notes(dict(ai_result))

    cleaned_path = tdir / "cleaned.md"
    atomic_write_text(cleaned_path, (notes.get("cleaned_text") or "").strip() + "\n")
    notes["cleaned_path"] = str(cleaned_path)

    # 主输出：简洁纯文本
    out_dir = wpaths(cfg)["out"]
    out_dir.mkdir(parents=True, exist_ok=True)
    text = to_simplified(render_text(state, notes))
    txt_path = out_dir / output_filename(state, cfg)
    atomic_write_text(txt_path, text)
    atomic_write_text(tdir / "notes.txt", text)

    if keep:
        report_path = tdir / "report.md"
        notes["report_path"] = str(report_path)
        atomic_write_text(report_path, to_simplified(render_report(state, notes)))

    notes_path = tdir / "notes.json"
    atomic_write_json(notes_path, notes)

    state["artifacts"]["cleaned_md"] = str(cleaned_path)
    state["artifacts"]["notes_json"] = str(notes_path)
    state["artifacts"]["result_txt"] = str(txt_path)
    if keep:
        state["artifacts"]["report_md"] = notes.get("report_path", "")
    state["ai"] = {
        "summary": notes.get("summary", ""),
        "key_points": notes.get("key_points", []),
        "is_trading_video": bool(notes.get("is_trading_video")),
    }

    fmt = str(out_cfg.get("format", "text")).lower()
    excel_result = {"ok": False, "reason": "未启用（output.format={0}）".format(fmt)}
    if cfg["excel"].get("enabled") or fmt in ("text+excel", "all"):
        excel_result = upsert_excel(state, notes, cfg)

    save_state(state, cfg)
    return {
        "ok": True,
        "result_txt": str(txt_path),
        "cleaned_md": str(cleaned_path),
        "notes_json": str(notes_path),
        "report_md": notes.get("report_path", ""),
        "excel": excel_result,
        "notes": notes,
    }
