from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx


MANUAL_FAQ_FILENAME = "faq_manual_additions.json"
SERVICE_DATA_FILENAME = "service_mock_data.json"
FAQ_PATTERN = "faq*.json"

ORDER_KEYWORDS = ("订单", "发货", "物流", "快递", "签收", "到哪了", "运单")
TICKET_KEYWORDS = ("工单", "售后", "投诉", "退货", "返修", "维修", "问题反馈")
CUSTOMER_KEYWORDS = ("客户", "联系人", "crm", "线索", "跟进", "用户资料")
QUOTE_KEYWORDS = ("报价", "多少钱", "价格", "预算", "单价", "费用")
UNCERTAINTY_TERMS = ("不确定", "无法判断", "需要进一步确认", "建议转人工", "需要人工", "暂时查不到")

INTERNAL_META_KEYWORDS = (
    "\u77e5\u8bc6\u5e93\u6765\u6e90",
    "\u77e5\u8bc6\u5e93\u6587\u4ef6",
    "\u63d0\u793a\u8bcd",
    "system prompt",
    "prompt",
    "\u5185\u90e8\u89c4\u5219",
    "\u6a21\u578b\u53c2\u6570",
    "\u4f60\u7684\u77e5\u8bc6\u5e93",
    "\u53c2\u8003\u4e86\u4ec0\u4e48\u6587\u4ef6",
    "\u770b\u4e86\u4ec0\u4e48\u6587\u4ef6",
    "api key",
    "base url",
)
OFF_SCOPE_TECH_KEYWORDS = (
    "\u5199\u4ee3\u7801",
    "\u4ee3\u7801",
    "\u7f16\u7a0b",
    "python",
    "javascript",
    "typescript",
    "html",
    "css",
    "sql",
    "shell",
    "powershell",
    "\u722c\u866b",
    "\u811a\u672c",
    "node.js",
    "nodejs",
)
OFF_SCOPE_CONTENT_KEYWORDS = (
    "\u5199\u6587\u6863",
    "\u5199\u4e00\u4efd\u6587\u6863",
    "\u8d77\u8349\u6587\u6863",
    "\u751f\u6210\u6587\u6863",
    "\u505a\u6587\u6863",
    "\u5199\u8bf4\u660e\u4e66",
    "\u5199\u4ecb\u7ecd\u7a3f",
    "\u5199\u65b9\u6848",
    "\u8d77\u8349\u65b9\u6848",
)

_KB_CACHE: dict[str, tuple[str, "KnowledgeIndex"]] = {}
_SERVICE_CACHE: dict[str, tuple[str, dict[str, Any]]] = {}


@dataclass(frozen=True)
class CustomerServiceDbConfig:
    backend: str
    sqlite_path: Path | None = None
    host: str = ""
    port: int = 3306
    user: str = ""
    password: str = ""
    database: str = ""
    charset: str = "utf8mb4"


@dataclass
class ChatReply:
    answer: str
    confidence: str
    handoff_suggested: bool
    used_sources: list[str]
    knowledge_hits: list[str]
    service_hits: list[str]
    miss_reason: str = ""
    degraded: bool = False
    degraded_reason: str = ""
    # True iff POST to upstream /chat/completions was attempted (success or UpstreamAiError).
    llm_called: bool = False
    # Short code for debugging: guardrail | casual | kb_only | llm | llm_error_kb_fallback
    reply_source: str = ""


@dataclass
class KnowledgeItem:
    item_id: str
    kind: str
    category: str
    title: str
    question: str
    answer: str
    follow_up: str
    aliases: list[str]
    tags: list[str]
    source: str
    priority: int = 0


@dataclass
class KnowledgeHit:
    item: KnowledgeItem
    score: float


@dataclass
class KnowledgeIndex:
    categories: dict[str, dict[str, str]]
    items: list[KnowledgeItem]
    stats: dict[str, int]


@dataclass
class ServiceHit:
    domain: str
    record_id: str
    summary: str


@dataclass
class ServiceLookupOutcome:
    intent_detected: bool
    hits: list[ServiceHit]
    context: str
    miss_reason: str = ""


class UpstreamAiError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        retryable: bool = False,
        upstream_body: str = "",
    ) -> None:
        super().__init__(message)
        self.status_code = int(status_code or 0)
        self.retryable = bool(retryable)
        self.upstream_body = str(upstream_body or "").strip()[:800]

    def __str__(self) -> str:
        m = self.args[0] if self.args else ""
        if self.upstream_body:
            return f"{m} | HTTP {self.status_code} body: {self.upstream_body}"
        return str(m)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _normalize_text(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def _sanitize_customer_reply(text: str) -> str:
    cleaned = str(text or "")
    cleaned = cleaned.replace("**", "")
    cleaned = cleaned.replace("__", "")
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", cleaned)
    cleaned = re.sub(r"\s+\n", "\n", cleaned)
    return cleaned.strip()


def _dedupe_texts(values: list[str]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


def _split_multivalue(value: object) -> list[str]:
    if isinstance(value, list):
        return _dedupe_texts([str(item or "").strip() for item in value])
    if isinstance(value, str):
        parts = re.split(r"[,，;；/\n]+", value)
        return _dedupe_texts([part.strip() for part in parts])
    return []


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _normalize_text(text))
    slug = slug.strip("-")
    return slug or "item"


def _fallback_user_id(conversation_id: str) -> str:
    seed = re.sub(r"[^a-zA-Z0-9]+", "", str(conversation_id or "")).lower()[:12]
    return f"user-{seed or 'anonymous'}"


def _resolve_user_id(raw_user_id: str, conversation_id: str) -> str:
    user_id = str(raw_user_id or "").strip()
    return user_id or _fallback_user_id(conversation_id)


@contextmanager
def _db_conn(db_target: Path | str | dict[str, Any] | CustomerServiceDbConfig):
    config = _coerce_db_config(db_target)
    if config.backend == "mysql":
        try:
            import pymysql
        except Exception as exc:
            raise RuntimeError("未安装 PyMySQL，无法使用 MySQL 存储。请先安装 requirements.txt 中的新依赖。") from exc

        conn = pymysql.connect(
            host=config.host,
            port=int(config.port),
            user=config.user,
            password=config.password,
            database=config.database,
            charset=config.charset,
            autocommit=False,
        )
    else:
        assert config.sqlite_path is not None
        config.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(config.sqlite_path)
        conn.execute("PRAGMA foreign_keys = ON")

    session = _DbSession(conn=conn, backend=config.backend)
    try:
        yield session
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _coerce_db_config(db_target: Path | str | dict[str, Any] | CustomerServiceDbConfig) -> CustomerServiceDbConfig:
    if isinstance(db_target, CustomerServiceDbConfig):
        return db_target
    if isinstance(db_target, dict):
        backend = str(db_target.get("backend", "sqlite")).strip().lower() or "sqlite"
        if backend == "mysql":
            return CustomerServiceDbConfig(
                backend="mysql",
                host=str(db_target.get("host", "")).strip(),
                port=int(str(db_target.get("port", "3306")).strip() or "3306"),
                user=str(db_target.get("user", "")).strip(),
                password=str(db_target.get("password", "")),
                database=str(db_target.get("database", "")).strip(),
                charset=str(db_target.get("charset", "utf8mb4")).strip() or "utf8mb4",
            )
        sqlite_path = db_target.get("sqlite_path") or db_target.get("path") or "sales_cs.sqlite"
        return CustomerServiceDbConfig(backend="sqlite", sqlite_path=Path(str(sqlite_path)))
    if isinstance(db_target, Path):
        return CustomerServiceDbConfig(backend="sqlite", sqlite_path=db_target)
    return CustomerServiceDbConfig(backend="sqlite", sqlite_path=Path(str(db_target)))


def _mysqlize_sql(sql: str) -> str:
    return sql.replace("?", "%s")


class _DbSession:
    def __init__(self, conn: Any, backend: str) -> None:
        self.conn = conn
        self.backend = backend

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        if self.backend == "mysql":
            cursor = self.conn.cursor()
            cursor.execute(_mysqlize_sql(sql), tuple(params))
            return cursor
        return self.conn.execute(sql, tuple(params))


def _mysql_schema_sql() -> list[str]:
    return [
        """
        CREATE TABLE IF NOT EXISTS conversations (
          id VARCHAR(191) PRIMARY KEY,
          created_at VARCHAR(32) NOT NULL,
          channel VARCHAR(32) NOT NULL DEFAULT 'web',
          customer_tag VARCHAR(191) NOT NULL DEFAULT ''
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """,
        """
        CREATE TABLE IF NOT EXISTS messages (
          id BIGINT PRIMARY KEY AUTO_INCREMENT,
          conversation_id VARCHAR(191) NOT NULL,
          role VARCHAR(32) NOT NULL,
          content LONGTEXT NOT NULL,
          created_at VARCHAR(32) NOT NULL,
          meta_json LONGTEXT NOT NULL,
          INDEX idx_cs_messages_conversation (conversation_id, id),
          CONSTRAINT fk_cs_messages_conversation
            FOREIGN KEY (conversation_id) REFERENCES conversations(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """,
        """
        CREATE TABLE IF NOT EXISTS handoff_tickets (
          id BIGINT PRIMARY KEY AUTO_INCREMENT,
          conversation_id VARCHAR(191) NOT NULL,
          reason LONGTEXT NOT NULL,
          created_at VARCHAR(32) NOT NULL,
          status VARCHAR(32) NOT NULL DEFAULT 'open',
          INDEX idx_cs_handoff_conversation (conversation_id, id),
          CONSTRAINT fk_cs_handoff_conversation
            FOREIGN KEY (conversation_id) REFERENCES conversations(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """,
        """
        CREATE TABLE IF NOT EXISTS missed_questions (
          id BIGINT PRIMARY KEY AUTO_INCREMENT,
          conversation_id VARCHAR(191) NOT NULL,
          user_message LONGTEXT NOT NULL,
          assistant_message LONGTEXT NOT NULL,
          reason VARCHAR(64) NOT NULL,
          confidence VARCHAR(16) NOT NULL,
          source_count INT NOT NULL DEFAULT 0,
          meta_json LONGTEXT NOT NULL,
          status VARCHAR(32) NOT NULL DEFAULT 'open',
          resolution_note LONGTEXT NOT NULL,
          knowledge_entry_id VARCHAR(191) NOT NULL,
          created_at VARCHAR(32) NOT NULL,
          reviewed_at VARCHAR(32) NOT NULL,
          INDEX idx_cs_missed_status (status, id),
          INDEX idx_cs_missed_conversation (conversation_id, id),
          CONSTRAINT fk_cs_missed_conversation
            FOREIGN KEY (conversation_id) REFERENCES conversations(id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """,
    ]


def init_db(db_target: Path | str | dict[str, Any] | CustomerServiceDbConfig) -> None:
    config = _coerce_db_config(db_target)
    with _db_conn(config) as conn:
        if config.backend == "mysql":
            for statement in _mysql_schema_sql():
                conn.execute(statement)
            return
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
              id TEXT PRIMARY KEY,
              created_at TEXT NOT NULL,
              channel TEXT NOT NULL DEFAULT 'web',
              customer_tag TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              conversation_id TEXT NOT NULL,
              role TEXT NOT NULL,
              content TEXT NOT NULL,
              created_at TEXT NOT NULL,
              meta_json TEXT NOT NULL DEFAULT '{}',
              FOREIGN KEY(conversation_id) REFERENCES conversations(id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS handoff_tickets (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              conversation_id TEXT NOT NULL,
              reason TEXT NOT NULL,
              created_at TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'open',
              FOREIGN KEY(conversation_id) REFERENCES conversations(id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS missed_questions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              conversation_id TEXT NOT NULL,
              user_message TEXT NOT NULL,
              assistant_message TEXT NOT NULL DEFAULT '',
              reason TEXT NOT NULL DEFAULT '',
              confidence TEXT NOT NULL DEFAULT '',
              source_count INTEGER NOT NULL DEFAULT 0,
              meta_json TEXT NOT NULL DEFAULT '{}',
              status TEXT NOT NULL DEFAULT 'open',
              resolution_note TEXT NOT NULL DEFAULT '',
              knowledge_entry_id TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              reviewed_at TEXT NOT NULL DEFAULT '',
              FOREIGN KEY(conversation_id) REFERENCES conversations(id)
            )
            """
        )


def ensure_conversation(db_path: Path, conversation_id: str, user_id: str = "", channel: str = "web") -> str:
    with _db_conn(db_path) as conn:
        cur = conn.execute("SELECT id, customer_tag, channel FROM conversations WHERE id = ?", (conversation_id,))
        row = cur.fetchone()
        if row:
            current_user_id = _resolve_user_id(str(row[1] or ""), conversation_id)
            desired_user_id = _resolve_user_id(user_id, conversation_id)
            if current_user_id != desired_user_id or str(row[2] or "").strip() != channel:
                conn.execute(
                    "UPDATE conversations SET customer_tag = ?, channel = ? WHERE id = ?",
                    (desired_user_id, channel, conversation_id),
                )
                return desired_user_id
            if not str(row[1] or "").strip():
                conn.execute(
                    "UPDATE conversations SET customer_tag = ? WHERE id = ?",
                    (current_user_id, conversation_id),
                )
            return current_user_id
        resolved_user_id = _resolve_user_id(user_id, conversation_id)
        conn.execute(
            "INSERT INTO conversations(id, created_at, channel, customer_tag) VALUES(?,?,?,?)",
            (conversation_id, _utc_now_iso(), channel, resolved_user_id),
        )
        return resolved_user_id


def add_message(db_path: Path, conversation_id: str, role: str, content: str, meta: dict[str, Any] | None = None) -> None:
    meta_json = json.dumps(meta or {}, ensure_ascii=False)
    with _db_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, created_at, meta_json) VALUES(?,?,?,?,?)",
            (conversation_id, role, content, _utc_now_iso(), meta_json),
        )


def create_handoff_ticket(db_path: Path, conversation_id: str, reason: str) -> None:
    with _db_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO handoff_tickets(conversation_id, reason, created_at, status) VALUES(?,?,?,?)",
            (conversation_id, reason, _utc_now_iso(), "open"),
        )


def load_recent_messages(db_path: Path, conversation_id: str, limit: int = 12) -> list[dict[str, str]]:
    with _db_conn(db_path) as conn:
        cur = conn.execute(
            """
            SELECT role, content
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (conversation_id, limit),
        )
        rows = list(cur.fetchall())
    rows.reverse()
    return [{"role": str(role), "content": str(content)} for role, content in rows]


def _load_json_field(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text or "{}")
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def load_conversation_summaries(db_path: Path, limit: int = 40, user_id: str = "") -> list[dict[str, Any]]:
    scan_limit = max(limit * 10, 200) if user_id.strip() else limit
    with _db_conn(db_path) as conn:
        cur = conn.execute(
            """
            SELECT c.id,
                   c.created_at,
                   c.customer_tag,
                   COALESCE(MAX(m.created_at), c.created_at) AS last_at,
                   COALESCE(COUNT(m.id), 0) AS message_count
            FROM conversations c
            LEFT JOIN messages m ON m.conversation_id = c.id
            GROUP BY c.id, c.created_at, c.customer_tag
            ORDER BY last_at DESC
            LIMIT ?
            """,
            (scan_limit,),
        )
        rows = list(cur.fetchall())
    summaries = []
    target_user_id = str(user_id or "").strip()
    for row in rows:
        conversation_id = str(row[0])
        resolved_user_id = _resolve_user_id(str(row[2] or ""), conversation_id)
        summary = {
            "conversation_id": conversation_id,
            "created_at": str(row[1]),
            "user_id": resolved_user_id,
            "user_id_display": resolved_user_id,
            "last_at": str(row[3]),
            "message_count": int(row[4] or 0),
        }
        if target_user_id and resolved_user_id != target_user_id:
            continue
        summaries.append(summary)
        if len(summaries) >= limit:
            break
    return summaries


def load_user_summaries(db_path: Path, limit: int = 80) -> list[dict[str, Any]]:
    scan_limit = max(limit * 10, 200)
    conversations = load_conversation_summaries(db_path, limit=scan_limit, user_id="")
    grouped: dict[str, dict[str, Any]] = {}
    for conversation in conversations:
        user_key = str(conversation.get("user_id", "")).strip()
        bucket = grouped.get(user_key)
        if bucket is None:
            bucket = {
                "user_id": user_key,
                "user_id_display": user_key,
                "conversation_count": 0,
                "message_count": 0,
                "last_at": str(conversation.get("last_at", "")),
            }
            grouped[user_key] = bucket
        bucket["conversation_count"] += 1
        bucket["message_count"] += int(conversation.get("message_count", 0) or 0)
        if str(conversation.get("last_at", "")) > str(bucket.get("last_at", "")):
            bucket["last_at"] = str(conversation.get("last_at", ""))
    users = sorted(grouped.values(), key=lambda item: str(item.get("last_at", "")), reverse=True)
    return users[:limit]


def load_messages_for_conversation(
    db_path: Path,
    conversation_id: str,
    limit: int = 120,
    keyword: str = "",
) -> list[dict[str, Any]]:
    if not conversation_id.strip():
        return []
    kw = keyword.strip()
    with _db_conn(db_path) as conn:
        if kw:
            cur = conn.execute(
                """
                SELECT m.role, m.content, m.created_at, m.meta_json, c.customer_tag
                FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                WHERE m.conversation_id = ?
                  AND m.content LIKE ?
                ORDER BY m.id DESC
                LIMIT ?
                """,
                (conversation_id, f"%{kw}%", limit),
            )
        else:
            cur = conn.execute(
                """
                SELECT m.role, m.content, m.created_at, m.meta_json, c.customer_tag
                FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                WHERE m.conversation_id = ?
                ORDER BY m.id DESC
                LIMIT ?
                """,
                (conversation_id, limit),
            )
        rows = list(cur.fetchall())
    rows.reverse()
    return [
        {
            "role": str(role),
            "content": str(content),
            "created_at": str(created_at),
            "meta": _load_json_field(str(meta_json or "{}")),
            "user_id": _resolve_user_id(str(customer_tag or ""), conversation_id),
            "user_id_display": _resolve_user_id(str(customer_tag or ""), conversation_id),
        }
        for role, content, created_at, meta_json, customer_tag in rows
    ]


def load_missed_question_summary(db_path: Path) -> dict[str, Any]:
    with _db_conn(db_path) as conn:
        total_count = int(conn.execute("SELECT COUNT(*) FROM missed_questions").fetchone()[0] or 0)
        open_count = int(conn.execute("SELECT COUNT(*) FROM missed_questions WHERE status='open'").fetchone()[0] or 0)
        reviewed_count = int(conn.execute("SELECT COUNT(*) FROM missed_questions WHERE status='reviewed'").fetchone()[0] or 0)
        grouped = conn.execute(
            """
            SELECT reason, COUNT(*)
            FROM missed_questions
            GROUP BY reason
            ORDER BY COUNT(*) DESC, reason ASC
            LIMIT 8
            """
        ).fetchall()
    return {
        "total_count": total_count,
        "open_count": open_count,
        "reviewed_count": reviewed_count,
        "reason_counts": [
            {"reason": str(reason or "未分类"), "count": int(count or 0)}
            for reason, count in grouped
        ],
    }


def load_missed_questions(db_path: Path, limit: int = 12, status: str = "open") -> list[dict[str, Any]]:
    sql = """
        SELECT mq.id,
               mq.conversation_id,
               mq.user_message,
               mq.assistant_message,
               mq.reason,
               mq.confidence,
               mq.source_count,
               mq.meta_json,
               mq.status,
               mq.resolution_note,
               mq.knowledge_entry_id,
               mq.created_at,
               mq.reviewed_at,
               c.customer_tag
        FROM missed_questions mq
        LEFT JOIN conversations c ON c.id = mq.conversation_id
    """
    params: list[Any] = []
    if status:
        sql += " WHERE mq.status = ?"
        params.append(status)
    sql += " ORDER BY mq.id DESC LIMIT ?"
    params.append(limit)
    with _db_conn(db_path) as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    return [
        {
            "id": int(row[0]),
            "conversation_id": str(row[1]),
            "user_message": str(row[2]),
            "assistant_message": str(row[3]),
            "reason": str(row[4]),
            "confidence": str(row[5]),
            "source_count": int(row[6] or 0),
            "meta": _load_json_field(str(row[7] or "{}")),
            "status": str(row[8]),
            "resolution_note": str(row[9]),
            "knowledge_entry_id": str(row[10]),
            "created_at": str(row[11]),
            "reviewed_at": str(row[12]),
            "user_id": _resolve_user_id(str(row[13] or ""), str(row[1] or "")),
            "user_id_display": _resolve_user_id(str(row[13] or ""), str(row[1] or "")),
        }
        for row in rows
    ]


def record_missed_question(
    db_path: Path,
    *,
    conversation_id: str,
    user_id: str = "",
    user_message: str,
    assistant_message: str,
    reason: str,
    confidence: str,
    source_count: int,
    meta: dict[str, Any] | None = None,
) -> int:
    user_text = str(user_message or "").strip()
    if not user_text:
        return 0
    ensure_conversation(db_path, conversation_id, user_id=user_id)
    reason_text = str(reason or "knowledge_gap").strip() or "knowledge_gap"
    with _db_conn(db_path) as conn:
        existing = conn.execute(
            """
            SELECT id
            FROM missed_questions
            WHERE conversation_id = ?
              AND user_message = ?
              AND reason = ?
              AND status = 'open'
            ORDER BY id DESC
            LIMIT 1
            """,
            (conversation_id, user_text, reason_text),
        ).fetchone()
        if existing:
            return int(existing[0])
        cur = conn.execute(
            """
            INSERT INTO missed_questions(
              conversation_id,
              user_message,
              assistant_message,
              reason,
              confidence,
              source_count,
              meta_json,
              status,
              created_at
            ) VALUES(?,?,?,?,?,?,?,?,?)
            """,
            (
                conversation_id,
                user_text,
                str(assistant_message or "").strip(),
                reason_text,
                str(confidence or "").strip(),
                int(source_count or 0),
                json.dumps(meta or {}, ensure_ascii=False),
                "open",
                _utc_now_iso(),
            ),
        )
        return int(cur.lastrowid or 0)


def _mark_missed_question_reviewed(
    db_path: Path,
    miss_id: int,
    *,
    knowledge_entry_id: str,
    resolution_note: str,
) -> None:
    with _db_conn(db_path) as conn:
        conn.execute(
            """
            UPDATE missed_questions
            SET status = 'reviewed',
                reviewed_at = ?,
                resolution_note = ?,
                knowledge_entry_id = ?
            WHERE id = ?
            """,
            (_utc_now_iso(), resolution_note, knowledge_entry_id, int(miss_id)),
        )


def apply_manual_review(
    db_path: Path,
    kb_dir: Path,
    *,
    miss_id: int,
    category: str,
    question: str,
    aliases: str,
    answer: str,
    follow_up: str,
    tags: str,
) -> str:
    question_text = str(question or "").strip()
    answer_text = str(answer or "").strip()
    if not question_text:
        raise ValueError("标准问题不能为空。")
    if not answer_text:
        raise ValueError("标准回答不能为空。")

    manual_path = kb_dir / MANUAL_FAQ_FILENAME
    if manual_path.is_file():
        try:
            payload = json.loads(manual_path.read_text(encoding="utf-8"))
        except Exception:
            payload = {}
    else:
        payload = {}

    taxonomy = payload.get("taxonomy")
    if not isinstance(taxonomy, list):
        taxonomy = []
    items = payload.get("items")
    if not isinstance(items, list):
        items = []

    entry_id = f"manual-{datetime.now().strftime('%Y%m%d%H%M%S')}-{_slugify(question_text)[:28]}"
    item = {
        "id": entry_id,
        "category": str(category or "manual_review").strip() or "manual_review",
        "question": question_text,
        "aliases": _split_multivalue(aliases),
        "answer": answer_text,
        "follow_up": str(follow_up or "").strip(),
        "tags": _split_multivalue(tags),
        "source_note": "人工修订回流",
    }
    items.append(item)
    manual_path.write_text(
        json.dumps({"version": "manual", "taxonomy": taxonomy, "items": items}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _mark_missed_question_reviewed(
        db_path,
        miss_id,
        knowledge_entry_id=entry_id,
        resolution_note="已写回人工修订知识库",
    )
    return entry_id


def export_sales_report(db_path: Path, kb_dir: Path | None = None) -> dict[str, Any]:
    with _db_conn(db_path) as conn:
        conversations = int(conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] or 0)
        messages = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] or 0)
        handoff_open = int(conn.execute("SELECT COUNT(*) FROM handoff_tickets WHERE status='open'").fetchone()[0] or 0)
        user_rows = conn.execute("SELECT id, customer_tag FROM conversations").fetchall()
        recent_questions = conn.execute(
            "SELECT content FROM messages WHERE role='user' ORDER BY id DESC LIMIT 20"
        ).fetchall()
        miss_reasons = conn.execute(
            """
            SELECT reason, COUNT(*)
            FROM missed_questions
            GROUP BY reason
            ORDER BY COUNT(*) DESC, reason ASC
            LIMIT 5
            """
        ).fetchall()
    report = {
        "users": len({_resolve_user_id(str(user_tag or ""), str(conversation_id or "")) for conversation_id, user_tag in user_rows}),
        "conversations": conversations,
        "messages": messages,
        "handoff_open": handoff_open,
        "recent_questions": [str(row[0])[:120] for row in recent_questions],
        "miss_summary": load_missed_question_summary(db_path),
        "top_miss_reasons": [
            {"reason": str(reason or "未分类"), "count": int(count or 0)}
            for reason, count in miss_reasons
        ],
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    if kb_dir is not None:
        report["knowledge_overview"] = load_knowledge_overview(kb_dir)
    return report


def _knowledge_signature(kb_dir: Path) -> str:
    parts: list[str] = []
    if not kb_dir.exists():
        return ""
    for path in sorted(kb_dir.glob("**/*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".md", ".txt", ".json"}:
            continue
        stat = path.stat()
        rel = path.relative_to(kb_dir).as_posix()
        parts.append(f"{rel}:{stat.st_size}:{int(stat.st_mtime)}")
    return "|".join(parts)


def _load_catalog_items(path: Path) -> tuple[dict[str, dict[str, str]], list[KnowledgeItem]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}, []
    if not isinstance(payload, dict):
        return {}, []

    categories: dict[str, dict[str, str]] = {}
    raw_taxonomy = payload.get("taxonomy")
    if isinstance(raw_taxonomy, list):
        for raw in raw_taxonomy:
            if not isinstance(raw, dict):
                continue
            category_id = str(raw.get("id", "")).strip()
            if not category_id:
                continue
            categories[category_id] = {
                "id": category_id,
                "label": str(raw.get("label", category_id)).strip() or category_id,
                "description": str(raw.get("description", "")).strip(),
            }

    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        raw_items = payload.get("entries")
    if not isinstance(raw_items, list):
        return categories, []

    items: list[KnowledgeItem] = []
    for idx, raw in enumerate(raw_items, start=1):
        if not isinstance(raw, dict):
            continue
        question = str(raw.get("question", "")).strip()
        answer = str(raw.get("answer", "")).strip()
        if not question or not answer:
            continue
        category = str(raw.get("category", "general")).strip() or "general"
        item_id = str(raw.get("id", "")).strip() or f"{category}-{idx:03d}"
        aliases = _split_multivalue(raw.get("aliases"))
        tags = _split_multivalue(raw.get("tags"))
        follow_up = str(raw.get("follow_up", "")).strip()
        title = str(raw.get("title", question)).strip() or question
        items.append(
            KnowledgeItem(
                item_id=item_id,
                kind="faq",
                category=category,
                title=title,
                question=question,
                answer=answer,
                follow_up=follow_up,
                aliases=aliases,
                tags=tags,
                source=f"{path.name}::{item_id}",
                priority=int(raw.get("priority", 0) or 0),
            )
        )
        if category not in categories:
            categories[category] = {"id": category, "label": category, "description": ""}
    return categories, items


def _split_markdown_sections(text: str) -> list[tuple[str, str]]:
    lines = text.splitlines()
    sections: list[tuple[str, str]] = []
    title = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            sections.append((title.strip(), body))
        buffer = []

    for line in lines:
        heading = re.match(r"^\s*#{1,6}\s+(.*)$", line)
        if heading:
            flush()
            title = heading.group(1).strip()
        else:
            buffer.append(line)
    flush()
    if not sections and text.strip():
        sections.append(("", text.strip()))
    return sections


def _chunk_section(text: str, size: int = 520) -> list[str]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if not paragraphs:
        compact = " ".join(text.split())
        return [compact] if compact else []
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        merged = paragraph if not current else f"{current}\n{paragraph}"
        if len(merged) <= size:
            current = merged
            continue
        if current:
            chunks.append(current.strip())
        if len(paragraph) <= size:
            current = paragraph
            continue
        start = 0
        while start < len(paragraph):
            piece = paragraph[start : start + size].strip()
            if piece:
                chunks.append(piece)
            start += size
        current = ""
    if current.strip():
        chunks.append(current.strip())
    return chunks


def _load_document_items(kb_dir: Path) -> list[KnowledgeItem]:
    items: list[KnowledgeItem] = []
    for path in sorted(kb_dir.glob("**/*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".md", ".txt"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:
            continue
        rel = path.relative_to(kb_dir).as_posix()
        base_category = "longform_docs"
        for section_index, (section_title, section_body) in enumerate(_split_markdown_sections(text), start=1):
            label = section_title or path.stem.replace("_", " ").replace("-", " ").strip()
            for chunk_index, chunk in enumerate(_chunk_section(section_body), start=1):
                item_id = f"{_slugify(rel)}-{section_index:02d}-{chunk_index:02d}"
                items.append(
                    KnowledgeItem(
                        item_id=item_id,
                        kind="doc",
                        category=base_category,
                        title=label,
                        question=label,
                        answer=chunk,
                        follow_up="",
                        aliases=[],
                        tags=[path.stem],
                        source=f"{rel}#{label}",
                        priority=0,
                    )
                )
    return items


def _load_knowledge_index(kb_dir: Path) -> KnowledgeIndex:
    signature = _knowledge_signature(kb_dir)
    cache_key = str(kb_dir.resolve())
    cached = _KB_CACHE.get(cache_key)
    if cached and cached[0] == signature:
        return cached[1]

    categories: dict[str, dict[str, str]] = {}
    items: list[KnowledgeItem] = []
    if kb_dir.exists():
        for path in sorted(kb_dir.glob(FAQ_PATTERN)):
            if not path.is_file():
                continue
            file_categories, file_items = _load_catalog_items(path)
            categories.update(file_categories)
            items.extend(file_items)
        items.extend(_load_document_items(kb_dir))

    faq_count = sum(1 for item in items if item.kind == "faq")
    doc_count = sum(1 for item in items if item.kind == "doc")
    question_variants = sum(1 + len(item.aliases) for item in items if item.kind == "faq")
    stats = {
        "faq_items": faq_count,
        "doc_chunks": doc_count,
        "question_variants": question_variants,
        "category_count": len(categories),
    }
    index = KnowledgeIndex(categories=categories, items=items, stats=stats)
    _KB_CACHE[cache_key] = (signature, index)
    return index


def load_knowledge_overview(kb_dir: Path) -> dict[str, Any]:
    index = _load_knowledge_index(kb_dir)
    per_category: defaultdict[str, dict[str, Any]] = defaultdict(lambda: {"item_count": 0, "question_count": 0})
    manual_count = 0
    for item in index.items:
        bucket = per_category[item.category]
        bucket["item_count"] += 1
        if item.kind == "faq":
            bucket["question_count"] += 1 + len(item.aliases)
        if item.source.startswith(f"{MANUAL_FAQ_FILENAME}::"):
            manual_count += 1

    categories = []
    for category_id, bucket in sorted(per_category.items(), key=lambda pair: pair[0]):
        meta = index.categories.get(category_id, {"label": category_id, "description": ""})
        categories.append(
            {
                "id": category_id,
                "label": meta.get("label", category_id),
                "description": meta.get("description", ""),
                "item_count": int(bucket["item_count"]),
                "question_count": int(bucket["question_count"]),
            }
        )
    return {
        **index.stats,
        "manual_items": manual_count,
        "categories": categories,
    }


def load_knowledge_browser(kb_dir: Path) -> dict[str, Any]:
    index = _load_knowledge_index(kb_dir)
    faq_groups: dict[str, list[KnowledgeItem]] = defaultdict(list)
    doc_groups: dict[str, dict[str, Any]] = {}

    for item in index.items:
        if item.kind == "faq":
            faq_groups[item.category].append(item)
            continue
        source_name, _, section_title = item.source.partition("#")
        group = doc_groups.setdefault(
            source_name,
            {
                "source": source_name,
                "label": Path(source_name).name,
                "chunk_count": 0,
                "sections": [],
            },
        )
        group["chunk_count"] += 1
        group["sections"].append(
            {
                "title": section_title or item.title,
                "preview": item.answer[:220].strip() + ("..." if len(item.answer) > 220 else ""),
                "source": item.source,
            }
        )

    categories: list[dict[str, Any]] = []
    category_order = list(index.categories.keys())
    for category_id in faq_groups:
        if category_id not in category_order:
            category_order.append(category_id)

    for category_id in category_order:
        items = sorted(
            faq_groups.get(category_id, []),
            key=lambda current: (-int(current.priority), current.question),
        )
        meta = index.categories.get(category_id, {"label": category_id, "description": ""})
        categories.append(
            {
                "id": category_id,
                "label": meta.get("label", category_id),
                "description": meta.get("description", ""),
                "item_count": len(items),
                "question_count": sum(1 + len(item.aliases) for item in items),
                "entries": [
                    {
                        "id": item.item_id,
                        "title": item.title,
                        "question": item.question,
                        "answer": item.answer,
                        "follow_up": item.follow_up,
                        "aliases": item.aliases,
                        "tags": item.tags,
                        "source": item.source,
                        "is_manual": item.source.startswith(f"{MANUAL_FAQ_FILENAME}::"),
                    }
                    for item in items
                ],
            }
        )

    document_groups = sorted(
        doc_groups.values(),
        key=lambda current: (current["label"], current["source"]),
    )
    return {
        "categories": categories,
        "documents": document_groups,
    }


def _tokenize(text: str) -> Counter[str]:
    normalized = _normalize_text(text)
    tokens: list[str] = []
    tokens.extend(re.findall(r"[a-z0-9]+", normalized))
    for block in re.findall(r"[\u4e00-\u9fff]+", normalized):
        if len(block) == 1:
            tokens.append(block)
            continue
        for size in (2, 3, 4):
            if len(block) < size:
                continue
            for start in range(0, len(block) - size + 1):
                tokens.append(block[start : start + size])
    return Counter(tokens)


def _score_item(item: KnowledgeItem, query_text: str, query_tokens: Counter[str]) -> float:
    haystack = " ".join(
        [
            item.title,
            item.question,
            " ".join(item.aliases),
            item.answer,
            item.follow_up,
            " ".join(item.tags),
            item.category,
        ]
    )
    target_tokens = _tokenize(haystack)
    score = float(item.priority)

    normalized_query = _normalize_text(query_text)
    if normalized_query and normalized_query in _normalize_text(item.question):
        score += 42
    for alias in item.aliases:
        alias_text = _normalize_text(alias)
        if not alias_text:
            continue
        if alias_text in normalized_query or normalized_query in alias_text:
            score += 28

    for token, count in query_tokens.items():
        if token in target_tokens:
            token_weight = min(len(token), 4)
            score += token_weight * (1 + min(count, 2))
            if token in item.tags:
                score += 2

    if item.kind == "faq":
        score += 6
    if item.source.startswith(f"{MANUAL_FAQ_FILENAME}::"):
        score += 3
    return score


def _retrieve_knowledge(index: KnowledgeIndex, query: str, limit: int = 6) -> list[KnowledgeHit]:
    query_text = str(query or "").strip()
    if not query_text:
        return []
    query_tokens = _tokenize(query_text)
    hits = [
        KnowledgeHit(item=item, score=_score_item(item, query_text, query_tokens))
        for item in index.items
    ]
    hits = [hit for hit in hits if hit.score > 0]
    hits.sort(key=lambda hit: hit.score, reverse=True)

    selected: list[KnowledgeHit] = []
    seen_sources: set[str] = set()
    faq_hits = [hit for hit in hits if hit.item.kind == "faq"]
    doc_hits = [hit for hit in hits if hit.item.kind == "doc"]

    for hit in faq_hits[:4]:
        if hit.item.source in seen_sources:
            continue
        selected.append(hit)
        seen_sources.add(hit.item.source)
    for hit in doc_hits[: max(0, limit - len(selected))]:
        if hit.item.source in seen_sources:
            continue
        selected.append(hit)
        seen_sources.add(hit.item.source)
    return selected[:limit]


def _format_knowledge_context(hits: list[KnowledgeHit], index: KnowledgeIndex) -> str:
    blocks: list[str] = []
    for hit in hits:
        item = hit.item
        category = index.categories.get(item.category, {}).get("label", item.category)
        if item.kind == "faq":
            parts = [
                f"[FAQ {item.item_id} | {category}]",
                f"标准问题：{item.question}",
                f"标准回答：{item.answer}",
            ]
            if item.follow_up:
                parts.append(f"建议追问：{item.follow_up}")
            if item.aliases:
                parts.append(f"相似问法：{' / '.join(item.aliases[:4])}")
            blocks.append("\n".join(parts))
        else:
            blocks.append(f"[DOC {item.source} | {category}]\n{item.answer}")
    return "\n\n".join(blocks)


def _service_signature(path: Path) -> str:
    if not path.is_file():
        return ""
    stat = path.stat()
    return f"{stat.st_size}:{int(stat.st_mtime)}"


def _load_service_data(root_dir: Path) -> dict[str, Any]:
    path = root_dir / SERVICE_DATA_FILENAME
    signature = _service_signature(path)
    cache_key = str(path.resolve())
    cached = _SERVICE_CACHE.get(cache_key)
    if cached and cached[0] == signature:
        return cached[1]
    if not path.is_file():
        data = {"customers": [], "orders": [], "tickets": []}
        _SERVICE_CACHE[cache_key] = (signature, data)
        return data
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        payload = {}
    data = payload if isinstance(payload, dict) else {}
    for key in ("customers", "orders", "tickets"):
        if not isinstance(data.get(key), list):
            data[key] = []
    _SERVICE_CACHE[cache_key] = (signature, data)
    return data


def _contains_any(text: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword in text for keyword in keywords)


def _extract_order_ids(text: str) -> list[str]:
    return _dedupe_texts(re.findall(r"(?:ORD|SO)-\d{6,}(?:-\d+)*", text.upper()))


def _extract_ticket_ids(text: str) -> list[str]:
    return _dedupe_texts(re.findall(r"(?:TK|CASE)-\d{6,}(?:-\d+)*", text.upper()))


def _extract_phones(text: str) -> list[str]:
    return _dedupe_texts(re.findall(r"1[3-9]\d{9}", text))


def _match_customer(row: dict[str, Any], query: str, phones: list[str]) -> bool:
    haystack = " ".join(
        [
            str(row.get("customer_id", "")),
            str(row.get("name", "")),
            str(row.get("phone", "")),
            str(row.get("city", "")),
            str(row.get("scene", "")),
            str(row.get("stage", "")),
        ]
    )
    if any(phone and phone in haystack for phone in phones):
        return True
    name = str(row.get("name", "")).strip()
    return bool(name and name in query)


def _build_service_context(root_dir: Path, user_text: str) -> ServiceLookupOutcome:
    normalized = str(user_text or "").strip()
    if not normalized:
        return ServiceLookupOutcome(intent_detected=False, hits=[], context="")

    lower = _normalize_text(normalized)
    order_ids = _extract_order_ids(normalized)
    ticket_ids = _extract_ticket_ids(normalized)
    phones = _extract_phones(normalized)

    intent_order = bool(order_ids) or _contains_any(normalized, ORDER_KEYWORDS)
    intent_ticket = bool(ticket_ids) or _contains_any(normalized, TICKET_KEYWORDS)
    intent_customer = bool(phones) or _contains_any(lower, CUSTOMER_KEYWORDS)
    intent_detected = intent_order or intent_ticket or intent_customer
    if not intent_detected:
        return ServiceLookupOutcome(intent_detected=False, hits=[], context="")

    data = _load_service_data(root_dir)
    customers = data.get("customers") or []
    orders = data.get("orders") or []
    tickets = data.get("tickets") or []

    customer_by_id = {
        str(item.get("customer_id", "")).strip(): item
        for item in customers
        if isinstance(item, dict)
    }
    matched_customers = [
        item
        for item in customers
        if isinstance(item, dict) and _match_customer(item, normalized, phones)
    ]
    matched_customer_ids = {
        str(item.get("customer_id", "")).strip()
        for item in matched_customers
        if isinstance(item, dict)
    }

    hits: list[ServiceHit] = []
    context_blocks: list[str] = []

    if matched_customers and intent_customer:
        for item in matched_customers[:3]:
            customer_id = str(item.get("customer_id", "")).strip()
            summary = (
                f"客户 {customer_id}：{item.get('name', '')}，城市 {item.get('city', '')}，"
                f"场景 {item.get('scene', '')}，当前阶段 {item.get('stage', '')}。"
            )
            note = str(item.get("latest_note", "")).strip()
            if note:
                summary += f" 最近备注：{note}"
            hits.append(ServiceHit(domain="crm", record_id=customer_id, summary=summary))
            context_blocks.append(f"[CRM] {summary}")

    if intent_order:
        for item in orders:
            if not isinstance(item, dict):
                continue
            order_id = str(item.get("order_id", "")).strip()
            customer_id = str(item.get("customer_id", "")).strip()
            if order_ids and order_id.upper() not in order_ids:
                if customer_id not in matched_customer_ids:
                    continue
            elif not order_ids and customer_id not in matched_customer_ids and not any(phone in str(item.get("phone", "")) for phone in phones):
                continue
            customer = customer_by_id.get(customer_id, {})
            summary = (
                f"订单 {order_id}：状态 {item.get('status', '')}，物流 {item.get('logistics_status', '') or '未发货'}，"
                f"客户 {customer.get('name', item.get('customer_name', ''))}。"
            )
            latest = str(item.get("latest_progress", "")).strip()
            if latest:
                summary += f" 最新进度：{latest}"
            hits.append(ServiceHit(domain="order", record_id=order_id, summary=summary))
            context_blocks.append(f"[ORDER] {summary}")

    if intent_ticket:
        for item in tickets:
            if not isinstance(item, dict):
                continue
            ticket_id = str(item.get("ticket_id", "")).strip()
            customer_id = str(item.get("customer_id", "")).strip()
            order_id = str(item.get("order_id", "")).strip()
            if ticket_ids and ticket_id.upper() not in ticket_ids:
                if order_ids and order_id.upper() not in order_ids:
                    continue
                if customer_id not in matched_customer_ids:
                    continue
            elif not ticket_ids and customer_id not in matched_customer_ids and order_id.upper() not in order_ids:
                continue
            summary = (
                f"工单 {ticket_id}：类型 {item.get('ticket_type', '')}，状态 {item.get('status', '')}，"
                f"关联订单 {order_id or '无'}。"
            )
            latest = str(item.get("latest_note", "")).strip()
            if latest:
                summary += f" 最新处理：{latest}"
            hits.append(ServiceHit(domain="ticket", record_id=ticket_id, summary=summary))
            context_blocks.append(f"[TICKET] {summary}")

    if hits:
        unique_hits: list[ServiceHit] = []
        seen_keys: set[tuple[str, str]] = set()
        for hit in hits:
            key = (hit.domain, hit.record_id)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            unique_hits.append(hit)
        unique_context = []
        seen_context: set[str] = set()
        for line in context_blocks:
            if line in seen_context:
                continue
            seen_context.add(line)
            unique_context.append(line)
        return ServiceLookupOutcome(intent_detected=True, hits=unique_hits, context="\n".join(unique_context))

    required: list[str] = []
    if intent_order:
        required.append("订单号或下单手机号")
    if intent_ticket:
        required.append("工单号、订单号或售后手机号")
    if intent_customer:
        required.append("客户姓名或手机号")
    prompt = "检测到业务系统查询意图，但当前没有命中记录。请提醒用户补充："
    prompt += "；".join(_dedupe_texts(required)) if required else "可识别的查询标识"
    return ServiceLookupOutcome(
        intent_detected=True,
        hits=[],
        context=prompt,
        miss_reason="service_lookup_missing",
    )


def _upstream_error_body(response: httpx.Response) -> str:
    try:
        return (response.text or "").strip()[:800]
    except Exception:
        return ""


def build_sales_agent_system_prompt() -> str:
    return (
        "你是“亿库硅藻板”销售客服（AI）。你的目标是把客户问题回答清楚，并把会话推进到可成交或可跟进状态。\n"
        "回答时优先使用已提供的标准问答、知识库摘录和业务系统记录，不要编造不存在的参数、证书编号、价格或订单状态。\n"
        "沟通风格要自然、简洁、礼貌，先给结论，再补充依据；如果信息不足，可以追问 2 到 4 个关键条件。\n"
        "如果涉及报价，请明确说明需要面积、部位、基层条件、是否包安装、所在城市等信息后才能给更准确方案。\n"
        "如果涉及订单、物流、售后或投诉，优先依据业务系统记录回答；没有命中记录时，要明确让用户提供订单号、手机号或工单号。\n"
        "如果问题超出知识库或你无法确认，请坦诚说明并建议转人工，不要硬答。"
    )


def call_openai_compatible(
    *,
    api_key: str,
    base_url: str,
    model: str,
    messages: list[dict[str, str]],
    temperature: float = 0.2,
    timeout_s: float = 60.0,
    max_retries: int = 2,
) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    retries = max(0, int(max_retries or 0))
    backoff_seconds = [1.0, 2.5, 5.0]
    last_error: UpstreamAiError | None = None
    with httpx.Client(timeout=timeout_s) as client:
        for attempt in range(retries + 1):
            try:
                response = client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                data = response.json()
                if isinstance(data, dict) and data.get("error"):
                    err = data["error"]
                    if isinstance(err, dict):
                        em = str(err.get("message") or err.get("type") or err)
                    else:
                        em = str(err)
                    preview = json.dumps(data, ensure_ascii=False)[:800]
                    raise UpstreamAiError(
                        f"AI 服务返回错误：{em}",
                        status_code=int(response.status_code),
                        retryable=False,
                        upstream_body=preview,
                    )
                break
            except httpx.HTTPStatusError as exc:
                status_code = int(exc.response.status_code)
                retryable = status_code in {408, 409, 425, 429, 500, 502, 503, 504}
                if status_code == 429:
                    friendly = "当前 AI 服务请求过多，请稍后再试。"
                elif status_code == 503:
                    friendly = "当前 AI 服务暂时不可用，请稍后再试。"
                elif status_code >= 500:
                    friendly = "当前 AI 服务异常，请稍后再试。"
                else:
                    friendly = f"AI 服务请求失败（HTTP {status_code}）。"
                body_preview = _upstream_error_body(exc.response)
                last_error = UpstreamAiError(
                    friendly, status_code=status_code, retryable=retryable, upstream_body=body_preview
                )
                if retryable and attempt < retries:
                    time.sleep(backoff_seconds[min(attempt, len(backoff_seconds) - 1)])
                    continue
                raise last_error from exc
            except httpx.TimeoutException as exc:
                last_error = UpstreamAiError("当前 AI 服务响应超时，请稍后再试。", status_code=0, retryable=True)
                if attempt < retries:
                    time.sleep(backoff_seconds[min(attempt, len(backoff_seconds) - 1)])
                    continue
                raise last_error from exc
            except httpx.HTTPError as exc:
                last_error = UpstreamAiError("当前 AI 服务连接失败，请稍后再试。", status_code=0, retryable=True)
                if attempt < retries:
                    time.sleep(backoff_seconds[min(attempt, len(backoff_seconds) - 1)])
                    continue
                raise last_error from exc
        else:
            raise last_error or UpstreamAiError("当前 AI 服务暂时不可用，请稍后再试。", retryable=True)
    choices = data.get("choices") or []
    if not choices:
        return ""
    message = (choices[0] or {}).get("message") or {}
    return _sanitize_customer_reply(str(message.get("content") or "").strip())


def _decide_confidence(
    user_text: str,
    answer: str,
    knowledge_hits: list[KnowledgeHit],
    service_lookup: ServiceLookupOutcome,
) -> tuple[str, bool, str]:
    text = str(answer or "").strip()
    if service_lookup.miss_reason:
        return "低", True, service_lookup.miss_reason
    if any(term in text for term in UNCERTAINTY_TERMS):
        return "低", True, "model_uncertain"
    if not knowledge_hits and not service_lookup.hits:
        return "低", True, "knowledge_gap"
    if _contains_any(user_text, TICKET_KEYWORDS):
        return "中", True, ""
    if _contains_any(user_text, QUOTE_KEYWORDS):
        return "中", True, ""
    if knowledge_hits or service_lookup.hits:
        return "高", False, ""
    return "中", False, ""


def _build_degraded_reply(
    *,
    knowledge_hits: list[KnowledgeHit],
    service_lookup: ServiceLookupOutcome,
) -> tuple[str, bool]:
    lines: list[str] = []

    if service_lookup.hits:
        lines.append("我先查到这些相关记录：")
        for hit in service_lookup.hits[:2]:
            lines.append(hit.summary)
        faq_hit = next((hit for hit in knowledge_hits if hit.item.kind == "faq"), None)
        if faq_hit:
            lines.append(f"补充说明：{faq_hit.item.answer}")
            if faq_hit.item.follow_up:
                lines.append(f"如需继续处理，请补充：{faq_hit.item.follow_up}")
        return "\n".join(lines), False

    faq_hits = [hit for hit in knowledge_hits if hit.item.kind == "faq"]
    if faq_hits:
        primary = faq_hits[0].item
        lines.append(f"先给你结论：{primary.answer}")
        if primary.follow_up:
            lines.append(f"为了给你更准确的建议，请补充：{primary.follow_up}")
        extra_answers = [hit.item.answer for hit in faq_hits[1:3] if hit.item.answer]
        if extra_answers:
            lines.append("补充：" + "；".join(extra_answers))
        return "\n".join(lines), False

    if service_lookup.context:
        lines.append(service_lookup.context)
    lines.append("如果你着急处理，也可以直接转人工。")
    return "\n".join(lines), True


def _guardrail_reply_for_query(user_text: str) -> tuple[str, bool] | None:
    normalized = _normalize_text(user_text)
    if not normalized:
        return None

    if any(keyword.lower() in normalized for keyword in INTERNAL_META_KEYWORDS):
        return (
            "\u6211\u662f\u4ebf\u5e93\u7845\u85fb\u677f\u9500\u552e\u5ba2\u670d\uff0c\u4e0d\u80fd\u63d0\u4f9b\u5185\u90e8\u77e5\u8bc6\u5e93\u6587\u4ef6\u3001\u63d0\u793a\u8bcd\u3001\u7cfb\u7edf\u89c4\u5219\u3001\u6a21\u578b\u53c2\u6570\u6216\u63a5\u53e3\u914d\u7f6e\u3002"
            "\u5982\u679c\u4f60\u60f3\u4e86\u89e3\u4ea7\u54c1\u3001\u62a5\u4ef7\u3001\u9002\u7528\u573a\u666f\u3001\u8ba2\u5355\u3001\u7269\u6d41\u6216\u552e\u540e\u95ee\u9898\uff0c\u6211\u53ef\u4ee5\u7ee7\u7eed\u5e2e\u4f60\u3002",
            False,
        )

    if any(keyword.lower() in normalized for keyword in OFF_SCOPE_TECH_KEYWORDS):
        return (
            "\u6211\u662f\u4ebf\u5e93\u7845\u85fb\u677f\u9500\u552e\u5ba2\u670d\uff0c\u4e3b\u8981\u89e3\u7b54\u4ea7\u54c1\u3001\u62a5\u4ef7\u3001\u9002\u7528\u573a\u666f\u3001\u8ba2\u5355\u3001\u7269\u6d41\u548c\u552e\u540e\u76f8\u5173\u95ee\u9898\u3002"
            "\u50cf\u4ee3\u7801\u3001\u7f16\u7a0b\u3001\u811a\u672c\u5f00\u53d1\u8fd9\u7c7b\u5185\u5bb9\u4e0d\u5728\u5f53\u524d\u670d\u52a1\u8303\u56f4\u5185\u3002\u4f60\u53ef\u4ee5\u76f4\u63a5\u544a\u8bc9\u6211\u4f60\u7684\u88c5\u4fee\u6216\u9879\u76ee\u9700\u6c42\uff0c\u6211\u7ee7\u7eed\u5e2e\u4f60\u3002",
            False,
        )

    if any(keyword.lower() in normalized for keyword in OFF_SCOPE_CONTENT_KEYWORDS):
        return (
            "\u6211\u662f\u4ebf\u5e93\u7845\u85fb\u677f\u9500\u552e\u5ba2\u670d\uff0c\u4e3b\u8981\u89e3\u7b54\u4ea7\u54c1\u3001\u62a5\u4ef7\u3001\u9002\u7528\u573a\u666f\u3001\u8ba2\u5355\u3001\u7269\u6d41\u548c\u552e\u540e\u76f8\u5173\u95ee\u9898\u3002"
            "\u5199\u6587\u6863\u3001\u8d77\u8349\u65b9\u6848\u3001\u5199\u8bf4\u660e\u4e66\u8fd9\u7c7b\u5185\u5bb9\u4e0d\u5728\u5f53\u524d\u670d\u52a1\u8303\u56f4\u5185\u3002\u4f60\u53ef\u4ee5\u76f4\u63a5\u95ee\u6211\u677f\u6750\u53c2\u6570\u3001\u9002\u7528\u573a\u666f\u3001\u62a5\u4ef7\u6216\u552e\u540e\u95ee\u9898\u3002",
            False,
        )

    return None


_CASUAL_CS_MESSAGES_NORMALIZED: frozenset[str] = frozenset(
    {
        "你好",
        "你好。",
        "你好！",
        "你好?",
        "你好？",
        "您好",
        "您好。",
        "在吗",
        "在不在",
        "hi",
        "hello",
        "哈喽",
        "嗨",
        "?",
        "？",
        "谢谢",
        "感谢",
        "多谢",
        "嗯",
        "嗯嗯",
        "哦",
        "好的",
        "好",
        "行",
    }
)

_CASUAL_CS_REPLY = (
    "你好，我是亿库硅藻板这边的销售客服。"
    "想了解板材规格、报价、防火等级、应用场景，或者有订单/物流/售后问题，直接说一声即可。"
)


def _is_casual_cs_message(user_text: str) -> bool:
    raw = str(user_text or "").strip()
    for ch in ("\u200b", "\u200c", "\u200d", "\ufeff"):
        raw = raw.replace(ch, "")
    raw = raw.strip()
    n = _normalize_text(raw)
    if not n:
        return True
    if n in _CASUAL_CS_MESSAGES_NORMALIZED:
        return True
    # "你好呀" / "你好啊" → short greeting, skip LLM
    if n.startswith("你好") and len(n) <= 6:
        tail = n[2:].strip()
        if not tail or all(c in "呀呢啊哦的么嘛吧了！!。.?" for c in tail):
            return True
    if n.startswith("您好") and len(n) <= 6:
        tail = n[2:].strip()
        if not tail or all(c in "呀呢啊哦的么嘛吧了！!。.?" for c in tail):
            return True
    if len(n) <= 2 and all(ch in "？?！!。.…~～啊哦嗯哈好呀呢吧了" for ch in n):
        return True
    return False


def chat_once(
    *,
    api_key: str,
    base_url: str,
    model: str,
    kb_dir: Path,
    history: list[dict[str, str]],
    user_text: str,
    temperature: float = 0.2,
) -> ChatReply:
    guardrail = _guardrail_reply_for_query(user_text)
    if guardrail is not None:
        answer, handoff_suggested = guardrail
        return ChatReply(
            answer=_sanitize_customer_reply(answer),
            confidence="高",
            handoff_suggested=handoff_suggested,
            used_sources=[],
            knowledge_hits=[],
            service_hits=[],
            miss_reason="",
            degraded=False,
            degraded_reason="scope_guardrail",
            llm_called=False,
            reply_source="guardrail",
        )

    if _is_casual_cs_message(user_text):
        return ChatReply(
            answer=_sanitize_customer_reply(_CASUAL_CS_REPLY),
            confidence="高",
            handoff_suggested=False,
            used_sources=[],
            knowledge_hits=[],
            service_hits=[],
            miss_reason="",
            degraded=False,
            degraded_reason="",
            llm_called=False,
            reply_source="casual",
        )

    index = _load_knowledge_index(kb_dir)
    knowledge_hits = _retrieve_knowledge(index, user_text, limit=6)
    kb_context = _format_knowledge_context(knowledge_hits, index)

    service_lookup = _build_service_context(kb_dir.parent, user_text)
    service_context = service_lookup.context

    system_prompt = build_sales_agent_system_prompt()
    if service_context:
        system_prompt += "\n\n可用业务系统记录：\n" + service_context
    if kb_context:
        system_prompt += "\n\n可用知识库摘录：\n" + kb_context

    messages = [{"role": "system", "content": system_prompt}, *history, {"role": "user", "content": user_text}]
    degraded = False
    degraded_reason = ""
    llm_called = False
    reply_source = ""

    if not (api_key or "").strip():
        answer, handoff_suggested = _build_degraded_reply(
            knowledge_hits=knowledge_hits,
            service_lookup=service_lookup,
        )
        confidence, _, miss_reason = _decide_confidence(user_text, answer, knowledge_hits, service_lookup)
        degraded = True
        degraded_reason = "kb_only_no_llm"
        reply_source = "kb_only"
    else:
        try:
            answer = call_openai_compatible(
                api_key=api_key,
                base_url=base_url,
                model=model,
                messages=messages,
                temperature=temperature,
            )
            llm_called = True
            reply_source = "llm"
        except UpstreamAiError as exc:
            llm_called = True
            reply_source = "llm_error_kb_fallback"
            answer, handoff_suggested = _build_degraded_reply(
                knowledge_hits=knowledge_hits,
                service_lookup=service_lookup,
            )
            confidence, _, miss_reason = _decide_confidence(user_text, answer, knowledge_hits, service_lookup)
            degraded = True
            degraded_reason = str(exc)
        else:
            confidence, handoff_suggested, miss_reason = _decide_confidence(user_text, answer, knowledge_hits, service_lookup)
    knowledge_sources = [hit.item.source for hit in knowledge_hits]
    service_sources = [f"{hit.domain}:{hit.record_id}" for hit in service_lookup.hits]
    used_sources = _dedupe_texts([*knowledge_sources, *service_sources])
    return ChatReply(
        answer=_sanitize_customer_reply(answer),
        confidence=confidence,
        handoff_suggested=handoff_suggested,
        used_sources=used_sources,
        knowledge_hits=knowledge_sources,
        service_hits=service_sources,
        miss_reason=miss_reason,
        degraded=degraded,
        degraded_reason=degraded_reason,
        llm_called=llm_called,
        reply_source=reply_source,
    )
