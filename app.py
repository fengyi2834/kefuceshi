"""
客服实验台：从主项目拆出的独立 Flask 应用，默认端口 8787，不影响主项目 7860。

运行（在 cs_lab 目录下）:
  ..\\.venv\\Scripts\\python.exe app.py
或:
  python app.py
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
from collections import OrderedDict
from pathlib import Path
from typing import Any

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, url_for

from customer_service import (
    ChatReply,
    UpstreamAiError,
    add_message,
    apply_manual_review,
    chat_once,
    create_handoff_ticket,
    ensure_conversation,
    export_sales_report,
    init_db,
    load_conversation_summaries,
    load_knowledge_browser,
    load_knowledge_overview,
    load_messages_for_conversation,
    load_missed_question_summary,
    load_missed_questions,
    load_recent_messages,
    load_user_summaries,
    record_missed_question,
)
from project_settings import load_local_settings
from wechat_official import (
    WECHAT_TEXT_REPLY_MAX,
    build_text_reply_xml,
    extract_text_message,
    parse_wechat_xml,
    verify_wechat_signature,
)

BASE_DIR = Path(__file__).resolve().parent
RUNS_DIR = BASE_DIR / "web_runs"
RUNS_DIR.mkdir(exist_ok=True)
DEFAULT_CS_DB_PATH = RUNS_DIR / "sales_cs.sqlite"

LAB_DEFAULT_PORT = "8787"


def build_cs_db_target(settings: dict[str, str]) -> Path | dict[str, object]:
    backend = str(settings.get("cs_db_backend", "sqlite")).strip().lower() or "sqlite"
    if backend == "mysql":
        return {
            "backend": "mysql",
            "host": str(settings.get("cs_db_host", "")).strip(),
            "port": str(settings.get("cs_db_port", "3306")).strip() or "3306",
            "user": str(settings.get("cs_db_user", "")).strip(),
            "password": str(settings.get("cs_db_password", "")),
            "database": str(settings.get("cs_db_name", "")).strip(),
            "charset": str(settings.get("cs_db_charset", "utf8mb4")).strip() or "utf8mb4",
        }
    raw_path = str(settings.get("cs_db_path", str(DEFAULT_CS_DB_PATH))).strip() or str(DEFAULT_CS_DB_PATH)
    db_path = Path(raw_path)
    if not db_path.is_absolute():
        db_path = (BASE_DIR / db_path).resolve()
    return db_path


def _is_mysql_db_target(target: Path | dict[str, object]) -> bool:
    return isinstance(target, dict) and str(target.get("backend", "")).strip().lower() == "mysql"


SETTINGS = load_local_settings(BASE_DIR)
CS_DB_TARGET = build_cs_db_target(SETTINGS)
init_db(CS_DB_TARGET)

app = Flask(__name__)


def get_cs_kb_dir(settings: dict[str, str]) -> Path:
    return (BASE_DIR / settings.get("cs_kb_dir", "knowledge_base")).resolve()


def _conversation_groups_by_user(conversations: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Group sessions by user_id (order: first global appearance), newest session first within each user."""
    buckets: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    for conv in conversations:
        uid = str(conv.get("user_id", "") or "").strip() or "(unknown)"
        if uid not in buckets:
            buckets[uid] = []
        buckets[uid].append(conv)
    flat: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    for uid, convs in buckets.items():
        convs_sorted = sorted(
            convs,
            key=lambda c: str(c.get("last_at", "") or ""),
            reverse=True,
        )
        flat.extend(convs_sorted)
        groups.append({"user_id": uid, "conversations": convs_sorted})
    return flat, groups


def _execute_cs_chat_turn(
    settings: dict[str, str],
    *,
    conversation_id: str,
    user_id: str,
    user_text: str,
    channel: str = "web",
) -> tuple[str, ChatReply, int]:
    """Persist user + assistant messages and return (resolved_user_id, reply, miss_id)."""
    api_key = settings.get("cs_api_key", "").strip() or settings["openai_api_key"].strip()
    cs_base_url = settings.get("cs_base_url", "").strip() or settings["openai_base_url"]
    uid = ensure_conversation(CS_DB_TARGET, conversation_id, user_id=user_id, channel=channel)
    add_message(CS_DB_TARGET, conversation_id, "user", user_text, meta={})
    history = load_recent_messages(CS_DB_TARGET, conversation_id, limit=10)
    kb_dir = get_cs_kb_dir(settings)
    try:
        temp = float(str(settings.get("cs_temperature", "0.2")).strip())
        if temp < 0.0:
            temp = 0.0
        if temp > 2.0:
            temp = 2.0
    except Exception:
        temp = 0.2
    reply = chat_once(
        api_key=api_key,
        base_url=cs_base_url,
        model=settings.get("cs_model", settings["openai_model"]),
        kb_dir=kb_dir,
        history=history[:-1],
        user_text=user_text,
        temperature=temp,
    )
    miss_id = 0
    if reply.miss_reason:
        miss_id = record_missed_question(
            CS_DB_TARGET,
            conversation_id=conversation_id,
            user_id=uid,
            user_message=user_text,
            assistant_message=reply.answer,
            reason=reply.miss_reason,
            confidence=reply.confidence,
            source_count=len(reply.used_sources),
            meta={"sources": reply.used_sources, "service_hits": reply.service_hits},
        )
    add_message(
        CS_DB_TARGET,
        conversation_id,
        "assistant",
        reply.answer,
        meta={
            "confidence": reply.confidence,
            "handoff_suggested": reply.handoff_suggested,
            "sources": reply.used_sources,
            "knowledge_hits": reply.knowledge_hits,
            "service_hits": reply.service_hits,
            "miss_reason": reply.miss_reason,
            "miss_id": miss_id,
            "user_id": uid,
            "degraded": reply.degraded,
            "degraded_reason": reply.degraded_reason,
            "llm_called": reply.llm_called,
            "reply_source": reply.reply_source,
            "channel": channel,
        },
    )
    return uid, reply, miss_id


def parse_rollout_percent(raw_value: str) -> int:
    try:
        value = int(str(raw_value or "100").strip())
    except Exception:
        value = 100
    return max(0, min(100, value))


def is_local_request() -> bool:
    remote_addr = (request.remote_addr or "").strip()
    if remote_addr in {"127.0.0.1", "::1"}:
        return True
    route = [str(item or "").strip() for item in request.access_route]
    if route and all(item in {"127.0.0.1", "::1"} for item in route):
        return True
    return False


def is_cs_rollout_allowed(settings: dict[str, str], conversation_id: str) -> bool:
    if is_local_request():
        return True
    allowlist = {
        item.strip()
        for item in str(settings.get("cs_rollout_allowlist", "")).split(",")
        if item.strip()
    }
    if conversation_id in allowlist:
        return True
    percent = parse_rollout_percent(settings.get("cs_rollout_percent", "100"))
    bucket = int(hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()[:8], 16) % 100
    return bucket < percent


def require_admin_access():
    if is_local_request():
        return True, None
    settings = load_local_settings(BASE_DIR)
    expected = settings.get("admin_access_token", "").strip()
    provided = (
        request.headers.get("X-Admin-Token", "").strip()
        or request.form.get("admin_access_token", "").strip()
        or request.args.get("admin_access_token", "").strip()
    )
    if not expected:
        return False, (jsonify({"ok": False, "error": "该接口仅允许本机访问；如需远程访问，请配置 ADMIN_ACCESS_TOKEN。"}), 403)
    if provided != expected:
        return False, (jsonify({"ok": False, "error": "管理员访问校验失败"}), 403)
    return True, None


def check_cs_db_health() -> tuple[bool, str]:
    try:
        if _is_mysql_db_target(CS_DB_TARGET):
            import pymysql

            conn = pymysql.connect(
                host=str(CS_DB_TARGET.get("host", "")).strip(),
                port=int(str(CS_DB_TARGET.get("port", "3306")).strip() or "3306"),
                user=str(CS_DB_TARGET.get("user", "")).strip(),
                password=str(CS_DB_TARGET.get("password", "")),
                database=str(CS_DB_TARGET.get("database", "")).strip(),
                charset=str(CS_DB_TARGET.get("charset", "utf8mb4")).strip() or "utf8mb4",
            )
            try:
                cur = conn.cursor()
                cur.execute("SELECT 1")
                row = cur.fetchone()
                if not row:
                    return False, "db ping returned empty result"
            finally:
                conn.close()
        else:
            path = Path(CS_DB_TARGET)
            conn = sqlite3.connect(str(path))
            try:
                cur = conn.execute("SELECT 1")
                row = cur.fetchone()
                if not row:
                    return False, "db ping returned empty result"
            finally:
                conn.close()
        return True, "ok"
    except Exception as exc:
        return False, str(exc)


def lab_template_context(**extra: object) -> dict[str, object]:
    settings = load_local_settings(BASE_DIR)
    api_key = settings.get("cs_api_key", "").strip() or settings.get("openai_api_key", "").strip()
    kb_dir = get_cs_kb_dir(settings)

    cs_user_id = str((request.values.get("cs_user_id") or "")).strip()
    cs_conversation_id = str((request.values.get("cs_conversation_id") or "")).strip()
    cs_keyword = str((request.values.get("cs_keyword") or "")).strip()
    cs_user_summaries = load_user_summaries(CS_DB_TARGET, limit=80)
    cs_conversations_raw = load_conversation_summaries(CS_DB_TARGET, limit=80, user_id=cs_user_id)
    if cs_conversation_id and not any(
        str(item.get("conversation_id", "")) == cs_conversation_id for item in cs_conversations_raw
    ):
        cs_conversation_id = ""
    if not cs_conversation_id and cs_conversations_raw:
        cs_conversation_id = str(cs_conversations_raw[0].get("conversation_id", ""))
    cs_conversations, cs_conversation_groups = _conversation_groups_by_user(cs_conversations_raw)
    selected_conversation = next(
        (item for item in cs_conversations if str(item.get("conversation_id", "")) == cs_conversation_id),
        None,
    )
    cs_messages = load_messages_for_conversation(CS_DB_TARGET, cs_conversation_id, limit=120, keyword=cs_keyword)
    cs_current_user_id = str((selected_conversation or {}).get("user_id", "")).strip()
    if not cs_current_user_id and cs_messages:
        cs_current_user_id = str(cs_messages[0].get("user_id", "")).strip()
    cs_miss_summary = load_missed_question_summary(CS_DB_TARGET)
    cs_missed_questions = load_missed_questions(CS_DB_TARGET, limit=12)
    cs_kb_overview = load_knowledge_overview(kb_dir)
    cs_kb_browser = load_knowledge_browser(kb_dir)

    return {
        "cs_api_configured": bool(api_key),
        "cs_admin_token": settings.get("admin_access_token", "").strip(),
        "cs_rollout_percent": parse_rollout_percent(settings.get("cs_rollout_percent", "100")),
        "cs_user_summaries": cs_user_summaries,
        "cs_user_id": cs_user_id,
        "cs_conversations": cs_conversations,
        "cs_conversation_groups": cs_conversation_groups,
        "cs_messages": cs_messages,
        "cs_conversation_id": cs_conversation_id,
        "cs_keyword": cs_keyword,
        "cs_current_user_id": cs_current_user_id,
        "cs_miss_summary": cs_miss_summary,
        "cs_missed_questions": cs_missed_questions,
        "cs_kb_overview": cs_kb_overview,
        "cs_kb_browser": cs_kb_browser,
        **extra,
    }


@app.before_request
def enforce_cs_admin():
    if request.endpoint in {"cs_chat", "cs_handoff", "cs_report", "cs_review_apply"}:
        allowed, denial = require_admin_access()
        if not allowed:
            return denial
    return None


@app.route("/wx/callback", methods=["GET", "POST"])
def wechat_official_callback():
    """WeChat Official Account server URL (plain mode). Not subject to X-Admin-Token."""
    settings = load_local_settings(BASE_DIR)
    token = str(settings.get("wechat_token", "") or "").strip()
    if not token:
        return (
            "Configure wechat_token in local_settings.json or WECHAT_TOKEN in the environment.\n",
            503,
            {"Content-Type": "text/plain; charset=utf-8"},
        )

    signature = str(request.args.get("signature", "") or "")
    timestamp = str(request.args.get("timestamp", "") or "")
    nonce = str(request.args.get("nonce", "") or "")
    if not verify_wechat_signature(token, timestamp, nonce, signature):
        abort(403)

    if request.method == "GET":
        echostr = request.args.get("echostr", "")
        return Response(str(echostr or ""), mimetype="text/plain; charset=utf-8")

    raw = request.get_data(as_text=True) or ""
    if not raw.strip():
        return Response("", mimetype="text/plain")

    try:
        fields = parse_wechat_xml(raw)
    except Exception:
        return Response("", mimetype="text/plain")

    msg_type = str(fields.get("MsgType", "") or "").strip()
    from_user = str(fields.get("FromUserName", "") or "").strip()
    to_user = str(fields.get("ToUserName", "") or "").strip()

    if msg_type == "event":
        event = str(fields.get("Event", "") or "").strip().lower()
        if event in ("subscribe", "scan"):
            welcome = (
                "感谢关注！请直接发送文字，我会尽量回复产品、报价、防火等级、订单与售后等相关问题。"
            )
            xml_out = build_text_reply_xml(to_user=from_user, from_user=to_user, content=welcome)
            return Response(xml_out, mimetype="application/xml; charset=utf-8")
        return Response("", mimetype="text/plain")

    openid, _to, user_text = extract_text_message(fields)
    if not openid:
        return Response("", mimetype="text/plain")
    if not user_text:
        tip = "当前仅支持文字消息；请用文字描述你的问题。"
        xml_out = build_text_reply_xml(to_user=openid, from_user=to_user, content=tip)
        return Response(xml_out, mimetype="application/xml; charset=utf-8")

    conversation_id = f"wx-{openid}"
    if not is_cs_rollout_allowed(settings, conversation_id):
        tip = "当前会话暂不在服务范围内，请稍后再试。"
        xml_out = build_text_reply_xml(to_user=openid, from_user=to_user, content=tip)
        return Response(xml_out, mimetype="application/xml; charset=utf-8")

    try:
        _uid, reply, _mid = _execute_cs_chat_turn(
            settings,
            conversation_id=conversation_id,
            user_id=openid,
            user_text=user_text,
            channel="wechat",
        )
        body = (reply.answer or "").strip() or "（无内容）"
        body = body[:WECHAT_TEXT_REPLY_MAX]
    except Exception:
        body = "抱歉，处理你的消息时出现异常，请稍后再试。"
    xml_out = build_text_reply_xml(to_user=openid, from_user=to_user, content=body)
    return Response(xml_out, mimetype="application/xml; charset=utf-8")


@app.get("/")
def index():
    return render_template("index.html", **lab_template_context())


@app.post("/cs/chat")
def cs_chat():
    try:
        settings = load_local_settings(BASE_DIR)
        payload = request.get_json(silent=True) or {}
        user_id = str(payload.get("user_id", "")).strip()
        conversation_id = str(payload.get("conversation_id", "")).strip()
        user_text = str(payload.get("message", "")).strip()
        if not conversation_id:
            return jsonify({"ok": False, "error": "缺少 conversation_id"}), 400
        if not user_text:
            return jsonify({"ok": False, "error": "请输入内容"}), 400
        if not is_cs_rollout_allowed(settings, conversation_id):
            return jsonify({"ok": False, "error": "当前灰度范围未开放该会话，请稍后重试或转人工。"}), 403

        user_id, reply, miss_id = _execute_cs_chat_turn(
            settings,
            conversation_id=conversation_id,
            user_id=user_id,
            user_text=user_text,
            channel="web",
        )
        return jsonify(
            {
                "ok": True,
                "user_id": user_id,
                "answer": reply.answer,
                "confidence": reply.confidence,
                "handoff_suggested": reply.handoff_suggested,
                "used_sources": reply.used_sources,
                "knowledge_hits": reply.knowledge_hits,
                "service_hits": reply.service_hits,
                "miss_reason": reply.miss_reason,
                "miss_id": miss_id,
                "degraded": reply.degraded,
                "degraded_reason": reply.degraded_reason,
                "llm_called": reply.llm_called,
                "reply_source": reply.reply_source,
            }
        )
    except UpstreamAiError as exc:
        status = exc.status_code if exc.status_code in {429, 503, 504} else 503
        return jsonify({"ok": False, "error": str(exc)}), status
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.post("/cs/handoff")
def cs_handoff():
    payload = request.get_json(silent=True) or {}
    user_id = str(payload.get("user_id", "")).strip()
    conversation_id = str(payload.get("conversation_id", "")).strip()
    reason = str(payload.get("reason", "")).strip() or "用户请求转人工"
    if not conversation_id:
        return jsonify({"ok": False, "error": "缺少 conversation_id"}), 400
    user_id = ensure_conversation(CS_DB_TARGET, conversation_id, user_id=user_id)
    create_handoff_ticket(CS_DB_TARGET, conversation_id, reason)
    recent_messages = load_recent_messages(CS_DB_TARGET, conversation_id, limit=6)
    last_user_message = ""
    for row in reversed(recent_messages):
        if str(row.get("role", "")) == "user":
            last_user_message = str(row.get("content", "")).strip()
            break
    if last_user_message:
        record_missed_question(
            CS_DB_TARGET,
            conversation_id=conversation_id,
            user_id=user_id,
            user_message=last_user_message,
            assistant_message="",
            reason="user_handoff",
            confidence="中",
            source_count=0,
            meta={"handoff_reason": reason},
        )
    return jsonify({"ok": True})


@app.get("/cs/report")
def cs_report():
    settings = load_local_settings(BASE_DIR)
    return jsonify({"ok": True, "report": export_sales_report(CS_DB_TARGET, get_cs_kb_dir(settings))})


@app.post("/cs/review/apply")
def cs_review_apply():
    try:
        settings = load_local_settings(BASE_DIR)
        miss_id = int(str(request.form.get("miss_id") or "0").strip() or "0")
        conversation_id = str(request.form.get("conversation_id", "")).strip()
        if miss_id <= 0:
            abort(400, "缺少待修订问题 ID。")
        apply_manual_review(
            CS_DB_TARGET,
            get_cs_kb_dir(settings),
            miss_id=miss_id,
            category=str(request.form.get("category", "")).strip(),
            question=str(request.form.get("question", "")).strip(),
            aliases=str(request.form.get("aliases", "")).strip(),
            answer=str(request.form.get("answer", "")).strip(),
            follow_up=str(request.form.get("follow_up", "")).strip(),
            tags=str(request.form.get("tags", "")).strip(),
        )
        return redirect(f"{url_for('index', cs_conversation_id=conversation_id)}#cslog")
    except Exception as exc:
        abort(400, str(exc))


@app.get("/healthz")
def healthz():
    healthy, detail = check_cs_db_health()
    payload = {"ok": healthy, "service": "cs-lab", "detail": detail}
    return jsonify(payload), 200 if healthy else 503


def _lab_host() -> str:
    host = str(os.environ.get("APP_HOST", "") or SETTINGS.get("app_host", "127.0.0.1")).strip()
    return host or "127.0.0.1"


def _lab_port() -> int:
    try:
        raw_port = (
            str(os.environ.get("PORT", "")).strip()
            or str(os.environ.get("APP_PORT", "")).strip()
            or str(SETTINGS.get("app_port", LAB_DEFAULT_PORT)).strip()
            or LAB_DEFAULT_PORT
        )
        return int(raw_port)
    except Exception:
        return int(LAB_DEFAULT_PORT)


if __name__ == "__main__":
    app.run(host=_lab_host(), port=_lab_port(), debug=False)
