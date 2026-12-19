# -*- coding: utf-8 -*-
"""外部同步层：飞书多维表格 / Notion 数据库出口，默认不配置、可选启用。

原则：
- 尚未配置时标记「未配置」，不影响本地流程；
- 凭证仅从本地配置或环境变量读取，不写入技能正文、报告与日志；
- 同步失败保留本地结果，可单独重试，不重新下载、不重新转写；
- 必须真实写入并读回验证，才可报告「已同步」。
"""
from __future__ import annotations

from pathlib import Path

from dv_core import log, save_state, state_warning, ts_now  # noqa: I001

STATUS_NOT_CONFIGURED = "未配置"
STATUS_READY = "待配置"
USER_AGENT = "douyin-video-notes/1.0 (WorkBuddy Skill)"


def _payload_from_state(state: dict) -> dict:
    """同步载荷：飞书/Notion 字段名与 Excel 汇总字段保持一致。"""
    ai = state.get("ai") or {}
    points = ai.get("key_points") or []
    transcript = state.get("artifacts", {}).get("transcript") or {}
    return {
        "处理时间": state.get("updated_at", ts_now()),
        "视频ID": state.get("video_id", ""),
        "作者": state.get("author", ""),
        "标题": state.get("title", ""),
        "来源链接": state.get("source", ""),
        "时长": state.get("duration_sec") or "",
        "文字来源": state.get("text_source", ""),
        "摘要": (ai.get("summary") or "")[:5000],
        "核心观点": "\n".join("{0}. {1}".format(i, p) for i, p in enumerate(points, 1))[:5000],
        "处理状态": state.get("status", ""),
        "错误原因": "; ".join(e.get("reason", "") for e in (state.get("errors") or []))[:1000],
        "完整文案路径": state.get("artifacts", {}).get("cleaned_md", ""),
        "报告路径": state.get("artifacts", {}).get("report_md", ""),
        "原始转写路径": transcript.get("raw_txt", ""),
    }


# --------------------------------------------------------------------------
# 飞书多维表格
# --------------------------------------------------------------------------
def feishu_ready(cfg: dict) -> tuple:
    fc = cfg["sync"]["feishu"]
    missing = []
    if not fc.get("enabled"):
        return False, "enabled=false"
    for key in ("app_id", "app_secret", "app_token", "table_id"):
        if not str(fc.get(key) or "").strip():
            missing.append(key)
    if missing:
        return False, "缺少配置项：" + ", ".join(missing)
    return True, "ok"


def _feishu_token(fc: dict) -> tuple:
    import requests

    url = fc["base_url"].rstrip("/") + "/auth/v3/tenant_access_token/internal"
    resp = requests.post(url, json={"app_id": fc["app_id"], "app_secret": fc["app_secret"]},
                         timeout=20)
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError("获取 tenant_access_token 失败：code={0} msg={1}".format(
            data.get("code"), data.get("msg")))
    return data["tenant_access_token"]


def sync_feishu(state: dict, cfg: dict) -> dict:
    ready, why = feishu_ready(cfg)
    if not ready:
        return {"status": STATUS_NOT_CONFIGURED, "detail": why}
    fc = cfg["sync"]["feishu"]
    import requests

    try:
        token = _feishu_token(fc)
    except Exception as exc:  # noqa: BLE001
        return {"status": "失败", "detail": "鉴权失败：{0}".format(exc)}

    headers = {"Authorization": "Bearer {0}".format(token),
               "Content-Type": "application/json; charset=utf-8"}
    base = fc["base_url"].rstrip("/") + "/bitable/v1/apps/{0}/tables/{1}".format(
        fc["app_token"], fc["table_id"])
    payload = _payload_from_state(state)
    video_id = str(payload.get("视频ID") or "")

    try:
        record_id = ""
        if video_id:
            query = requests.post(base + "/records/search", headers=headers, timeout=25,
                                  json={"filter": {"conjunction": "and", "conditions": [
                                      {"field_name": "视频ID", "operator": "is",
                                       "value": [video_id]}]}})
            if query.status_code == 200:
                items = (query.json().get("data") or {}).get("items") or []
                if items:
                    record_id = items[0].get("record_id", "")
        fields = {k: v for k, v in payload.items() if v not in ("", None)}
        if record_id:
            resp = requests.put(base + "/records/" + record_id, headers=headers,
                                json={"fields": fields}, timeout=25)
        else:
            resp = requests.post(base + "/records", headers=headers,
                                 json={"fields": fields}, timeout=25)
        data = resp.json()
        if data.get("code") != 0:
            return {"status": "失败", "detail": "code={0} msg={1}".format(
                data.get("code"), data.get("msg"))}
        rid = ((data.get("data") or {}).get("record") or {}).get("record_id") or record_id
    except Exception as exc:  # noqa: BLE001
        return {"status": "失败", "detail": "{0}: {1}".format(type(exc).__name__, exc)}

    # 读回验证
    try:
        verify = requests.get(base + "/records/" + rid, headers=headers, timeout=25)
        vdata = verify.json()
        if vdata.get("code") != 0:
            return {"status": "已写入未读回", "detail": "读回失败：{0}".format(vdata.get("msg"))}
        got = ((vdata.get("data") or {}).get("record") or {}).get("fields") or {}
        if video_id and str(got.get("视频ID") or "") != video_id:
            return {"status": "已写入未读回", "detail": "读回字段不匹配"}
        return {"status": "已同步（已读回验证）", "detail": "record_id={0}".format(rid)}
    except Exception as exc:  # noqa: BLE001
        return {"status": "已写入未读回", "detail": "{0}".format(exc)}


# --------------------------------------------------------------------------
# Notion
# --------------------------------------------------------------------------
def notion_ready(cfg: dict) -> tuple:
    nc = cfg["sync"]["notion"]
    if not nc.get("enabled"):
        return False, "enabled=false"
    missing = [k for k in ("token", "database_id") if not str(nc.get(k) or "").strip()]
    if missing:
        return False, "缺少配置项：" + ", ".join(missing)
    return True, "ok"


def _notion_rich(text: str, limit: int = 1900) -> list:
    text = (text or "")[:limit]
    if not text:
        return []
    return [{"type": "text", "text": {"content": text}}]


def sync_notion(state: dict, cfg: dict) -> dict:
    ready, why = notion_ready(cfg)
    if not ready:
        return {"status": STATUS_NOT_CONFIGURED, "detail": why}
    nc = cfg["sync"]["notion"]
    import requests

    headers = {
        "Authorization": "Bearer {0}".format(nc["token"]),
        "Notion-Version": nc.get("api_version", "2022-06-28"),
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    base = nc["base_url"].rstrip("/")
    payload = _payload_from_state(state)
    video_id = str(payload.get("视频ID") or "")
    props = {
        "标题": {"title": _notion_rich(payload.get("标题") or "（无标题）")},
        "视频ID": {"rich_text": _notion_rich(video_id)},
        "作者": {"rich_text": _notion_rich(payload.get("作者", ""))},
        "来源链接": {"url": payload.get("来源链接") or None},
        "摘要": {"rich_text": _notion_rich(payload.get("摘要", ""))},
        "核心观点": {"rich_text": _notion_rich(payload.get("核心观点", ""))},
        "处理状态": {"rich_text": _notion_rich(payload.get("处理状态", ""))},
        "报告路径": {"rich_text": _notion_rich(payload.get("报告路径", ""))},
    }
    try:
        page_id = ""
        if video_id:
            query = requests.post(base + "/databases/{0}/query".format(nc["database_id"]),
                                  headers=headers, timeout=25,
                                  json={"filter": {"property": "视频ID", "rich_text":
                                                   {"equals": video_id}}})
            if query.status_code == 200:
                results = query.json().get("results") or []
                if results:
                    page_id = results[0].get("id", "")
        if page_id:
            resp = requests.patch(base + "/pages/" + page_id, headers=headers,
                                  json={"properties": props}, timeout=25)
        else:
            resp = requests.post(base + "/pages", headers=headers, timeout=25,
                                 json={"parent": {"database_id": nc["database_id"]},
                                       "properties": props})
        if resp.status_code >= 300:
            return {"status": "失败", "detail": "HTTP {0}: {1}".format(
                resp.status_code, resp.text[:300])}
        page_id = page_id or (resp.json().get("id") or "")
    except Exception as exc:  # noqa: BLE001
        return {"status": "失败", "detail": "{0}: {1}".format(type(exc).__name__, exc)}

    try:
        verify = requests.get(base + "/pages/" + page_id, headers=headers, timeout=25)
        if verify.status_code >= 300:
            return {"status": "已写入未读回", "detail": "读回 HTTP {0}".format(verify.status_code)}
        got = (verify.json().get("properties") or {}).get("视频ID", {})
        got_text = "".join(seg.get("plain_text", "") for seg in (got.get("rich_text") or []))
        if video_id and got_text.strip() != video_id:
            return {"status": "已写入未读回", "detail": "读回字段不匹配"}
        return {"status": "已同步（已读回验证）", "detail": "page_id={0}".format(page_id)}
    except Exception as exc:  # noqa: BLE001
        return {"status": "已写入未读回", "detail": "{0}".format(exc)}


# --------------------------------------------------------------------------
# 顶层
# --------------------------------------------------------------------------
def sync_task(state: dict, cfg: dict, targets=None) -> dict:
    targets = targets or ["feishu", "notion"]
    out = dict(state.get("sync") or {"feishu": STATUS_NOT_CONFIGURED,
                                     "notion": STATUS_NOT_CONFIGURED})
    details = {}
    if "feishu" in targets:
        res = sync_feishu(state, cfg)
        out["feishu"] = res["status"]
        details["feishu"] = res.get("detail", "")
        if res["status"] not in ("已同步（已读回验证）", STATUS_NOT_CONFIGURED):
            state_warning(state, "sync-feishu", res.get("detail", ""))
    if "notion" in targets:
        res = sync_notion(state, cfg)
        out["notion"] = res["status"]
        details["notion"] = res.get("detail", "")
        if res["status"] not in ("已同步（已读回验证）", STATUS_NOT_CONFIGURED):
            state_warning(state, "sync-notion", res.get("detail", ""))
    state["sync"] = out
    state["sync_detail"] = details
    if out.get("feishu", "").startswith("已同步") or out.get("notion", "").startswith("已同步"):
        state["stage"] = "SYNCED"
    save_state(state, cfg)
    return out
