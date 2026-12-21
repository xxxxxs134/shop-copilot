"""挽单引擎 Save-the-Sale：退款/退货前先给 2-4 个替代方案并落库。

对标阿里店小蜜挽单：
- 客户提出退款/退货 → aftersales 先调 save_sale(create) 生成方案卡（不直接走退款）
- 用户点选/回复关键词（如「换XL」）→ detect_reply 命中 → accept 置 accepted 并确认换货，不执行退款
- 用户明确拒绝 → reject 置 rejected，后续才继续原退款链路

持久化：data/app.db 的 save_sale_offers 表（模块内自建，不改 store.py 核心 schema）。
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any

from . import Tool, param_schema, register

DB_PATH = Path(__file__).resolve().parents[4] / "data" / "app.db"
CURRENT_SESSION_ID: ContextVar[str] = ContextVar("save_sale_session_id", default="default")

# ── 可运营配置位：方案模板（type / 标题 / 理由，2-4 个选项）──
OFFER_TEMPLATES: tuple[tuple[str, str, str], ...] = (
    ("exchange_size", "换尺码（如换 XL）", "免费换合适尺码，保留原订单优惠，无需重新下单"),
    ("exchange_style", "换同价款式", "可换店内同价位其他款式，库存实时确认后为您登记"),
    ("delay_delivery", "延期发货 / 暂缓退款", "先为您保留订单 3 天，考虑清楚再发货，不必急着退款"),
    ("coupon", "¥15 无门槛优惠券补偿", "保留订单并补偿无门槛优惠券，比全额退款更划算"),
)

# ── 可运营配置位：接受 / 拒绝 / 方案 ID 识别规则 ──
OFFER_ID_RE = re.compile(r"(ss_[0-9a-f]{8,}|offer_id\s*[=:：]\s*[\w-]+)")
REJECT_RE = re.compile(
    r"(拒绝|不换|不选|不想要|不要方案|不要挽留|别挽留|算了|直接退|还是退|就要退|不用了|不需要|不要了)"
)
GENERIC_ACCEPT_RE = re.compile(r"(选这个|就这个|要这个|就它|(?<!不)接受|(?<!不)同意)")
CONTINUE_REFUND_RE = re.compile(r"(退款|退货|退钱|申请退|走退款)")
TYPE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("exchange_style", ("换款", "换个款", "换款式", "其他款", "别的款", "同价")),
    ("exchange_size", ("换尺码", "尺码", "换货", "换", "XL", "XXL", "大一码", "小一码")),
    ("delay_delivery", ("延期", "晚点发", "暂缓", "保留订单", "延迟", "先不")),
    ("coupon", ("优惠券", "补偿", "红包", "券")),
)

_SCHEMA = """CREATE TABLE IF NOT EXISTS save_sale_offers (
    offer_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)"""


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(_SCHEMA)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_save_sale_session"
        " ON save_sale_offers(session_id, status)"
    )
    return conn


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "offer_id": row["offer_id"],
        "session_id": row["session_id"],
        "order_id": row["order_id"],
        "type": row["type"],
        "title": row["title"],
        "reason": row["reason"],
        "status": row["status"],
        "created_at": row["created_at"],
    }


def _rows_for(conn: sqlite3.Connection, session_id: str, order_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM save_sale_offers WHERE session_id = ? AND order_id = ?"
        " ORDER BY created_at ASC, rowid ASC",
        (session_id, order_id),
    ).fetchall()
    return [_row(r) for r in rows]


def list_offers(
    session_id: str | None = None,
    order_id: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """查询挽单方案（供 HTTP 运维端点 / 自测核对落库）。"""
    sql = "SELECT * FROM save_sale_offers WHERE 1=1"
    params: list[Any] = []
    if session_id:
        sql += " AND session_id = ?"
        params.append(session_id)
    if order_id:
        sql += " AND order_id = ?"
        params.append(order_id)
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY created_at DESC, rowid DESC"
    conn = _connect()
    try:
        return [_row(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def create_offers(
    order_id: str,
    session_id: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """生成挽单方案（幂等）：已有 pending/已接受/已拒绝均复用，不重复建行。"""
    sid = (session_id or CURRENT_SESSION_ID.get() or "default").strip()
    oid = str(order_id or "").strip()
    if not oid:
        return {"ok": False, "violations": ["create 需要 order_id"]}
    conn = _connect()
    try:
        existing = _rows_for(conn, sid, oid)
        if existing:
            statuses = {o["status"] for o in existing}
            if "accepted" in statuses:
                return {
                    "ok": True, "action": "create", "order_id": oid, "session_id": sid,
                    "already_accepted": True, "offers": existing,
                    "message": "挽单方案已被客户接受，无需重复生成",
                }
            if "pending" in statuses:
                pending = [o for o in existing if o["status"] == "pending"]
                return {
                    "ok": True, "action": "create", "order_id": oid, "session_id": sid,
                    "reused": True, "offers": pending,
                    "message": "已存在待选挽单方案，请客户选择",
                }
            return {
                "ok": True, "action": "create", "order_id": oid, "session_id": sid,
                "rejected_before": True, "offers": existing,
                "message": "客户已拒绝挽单方案，请继续原退款/退货流程",
            }
        note = f"（已参考您反馈：{str(reason).strip()[:20]}）" if reason else ""
        created = _now()
        inserted: list[dict[str, Any]] = []
        for otype, title, why in OFFER_TEMPLATES[:4]:
            offer_id = f"ss_{uuid.uuid4().hex[:10]}"
            conn.execute(
                "INSERT INTO save_sale_offers"
                " (offer_id, session_id, order_id, type, title, reason, status, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                (offer_id, sid, oid, otype, title, why + note, created, created),
            )
            inserted.append({
                "offer_id": offer_id, "session_id": sid, "order_id": oid,
                "type": otype, "title": title, "reason": why + note,
                "status": "pending", "created_at": created,
            })
        conn.commit()
        return {
            "ok": True, "action": "create", "order_id": oid, "session_id": sid,
            "offers": inserted, "message": "已生成挽单方案，请客户选择",
        }
    finally:
        conn.close()


def _find_offer(offer_id: str) -> dict[str, Any] | None:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM save_sale_offers WHERE offer_id = ?", (offer_id,)
        ).fetchone()
        return _row(row) if row else None
    finally:
        conn.close()


def _pending_offers(session_id: str, raw_text: str = "") -> list[dict[str, Any]]:
    """取当前会话 pending 方案；会话无匹配时按文本内订单号/全局 pending 兜底（无 thread_id 场景）。"""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM save_sale_offers WHERE session_id = ? AND status = 'pending'"
            " ORDER BY created_at DESC, rowid DESC",
            (session_id,),
        ).fetchall()
        if not rows:
            m = re.search(r"(?<![A-Za-z0-9])SO\d+(?![A-Za-z0-9])", raw_text or "")
            if m:
                rows = conn.execute(
                    "SELECT * FROM save_sale_offers WHERE order_id = ? AND status = 'pending'"
                    " ORDER BY created_at DESC, rowid DESC",
                    (m.group(0),),
                ).fetchall()
        if not rows:
            rows = conn.execute(
                "SELECT * FROM save_sale_offers WHERE status = 'pending'"
                " ORDER BY created_at DESC, rowid DESC LIMIT 20"
            ).fetchall()
        return [_row(r) for r in rows]
    finally:
        conn.close()


def confirm_label(offer_type: str) -> str:
    """方案类型 → 客户可见的登记动作名（换货/延期收货/优惠券补偿）。"""
    if offer_type in ("exchange_size", "exchange_style"):
        return "换货"
    if offer_type == "delay_delivery":
        return "延期收货"
    if offer_type == "coupon":
        return "优惠券补偿"
    return "挽单方案"


def accept_message(offer: dict[str, Any]) -> str:
    label = confirm_label(str(offer.get("type", "")))
    return (
        f"已为您登记{label}：{offer.get('title', '')}。{offer.get('reason', '')}。"
        "本次不会为您发起退款，后续如需调整请随时告诉我。"
    )


def accept_offer(
    offer_id: str | None = None,
    session_id: str | None = None,
    order_id: str | None = None,
) -> dict[str, Any]:
    """接受方案：目标置 accepted，同批其余 pending 置 rejected；不执行任何退款。"""
    sid = (session_id or CURRENT_SESSION_ID.get() or "default").strip()
    conn = _connect()
    try:
        target: dict[str, Any] | None = None
        if offer_id:
            row = conn.execute(
                "SELECT * FROM save_sale_offers WHERE offer_id = ?", (offer_id,)
            ).fetchone()
            target = _row(row) if row else None
        else:
            sql = "SELECT * FROM save_sale_offers WHERE session_id = ? AND status = 'pending'"
            params: list[Any] = [sid]
            if order_id:
                sql += " AND order_id = ?"
                params.append(order_id)
            sql += " ORDER BY rowid ASC LIMIT 1"
            row = conn.execute(sql, params).fetchone()
            target = _row(row) if row else None
        if target is None:
            return {"ok": False, "violations": ["未找到待接受的挽单方案"]}
        if target["status"] == "rejected":
            return {"ok": False, "violations": ["挽单方案已被拒绝，无法再接受"]}
        now = _now()
        if target["status"] != "accepted":
            conn.execute(
                "UPDATE save_sale_offers SET status = 'accepted', updated_at = ? WHERE offer_id = ?",
                (now, target["offer_id"]),
            )
            conn.execute(
                "UPDATE save_sale_offers SET status = 'rejected', updated_at = ?"
                " WHERE session_id = ? AND order_id = ? AND status = 'pending' AND offer_id <> ?",
                (now, target["session_id"], target["order_id"], target["offer_id"]),
            )
            conn.commit()
            target["status"] = "accepted"
        offers = _rows_for(conn, target["session_id"], target["order_id"])
        return {
            "ok": True, "action": "accept", "offer_id": target["offer_id"],
            "session_id": target["session_id"], "order_id": target["order_id"],
            "type": target["type"], "title": target["title"], "reason": target["reason"],
            "status": "accepted", "offer": target, "offers": offers,
            "message": accept_message(target),
        }
    finally:
        conn.close()


def reject_pending(
    session_id: str | None = None,
    order_id: str | None = None,
) -> dict[str, Any]:
    """拒绝挽单：全部 pending 置 rejected，后续继续原退款链路。"""
    sid = (session_id or CURRENT_SESSION_ID.get() or "default").strip()
    conn = _connect()
    try:
        sql = "UPDATE save_sale_offers SET status = 'rejected', updated_at = ?" \
              " WHERE session_id = ? AND status = 'pending'"
        params: list[Any] = [_now(), sid]
        if order_id:
            sql += " AND order_id = ?"
            params.append(order_id)
        cur = conn.execute(sql, params)
        conn.commit()
        offers = _rows_for(conn, sid, order_id) if order_id else []
        return {
            "ok": True, "action": "reject", "status": "rejected",
            "session_id": sid, "order_id": order_id or "",
            "rejected_count": cur.rowcount, "offers": offers,
            "message": "已记录拒绝，请继续原退款流程",
        }
    finally:
        conn.close()


def reject_offer(offer_id: str) -> dict[str, Any]:
    """按 offer_id 拒绝单个 pending 方案（HTTP/工具入口）。"""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM save_sale_offers WHERE offer_id = ?", (offer_id,)
        ).fetchone()
        if row is None:
            return {"ok": False, "violations": ["未找到挽单方案"]}
        offer = _row(row)
        if offer["status"] == "pending":
            conn.execute(
                "UPDATE save_sale_offers SET status = 'rejected', updated_at = ? WHERE offer_id = ?",
                (_now(), offer_id),
            )
            conn.commit()
            offer["status"] = "rejected"
        return {
            "ok": True, "action": "reject", "offer_id": offer_id,
            "order_id": offer["order_id"], "status": offer["status"], "offer": offer,
            "message": "已记录拒绝，请继续原退款流程",
        }
    finally:
        conn.close()


def detect_reply(text: str, session_id: str | None = None) -> dict[str, Any] | None:
    """确定性识别用户对挽单方案的接受/拒绝回复；无 pending 方案返回 None。"""
    raw = (text or "").strip()
    if not raw:
        return None
    sid = (session_id or CURRENT_SESSION_ID.get() or "default").strip()
    m = OFFER_ID_RE.search(raw)
    if m:
        offer_id = m.group(1)
        offer_id = re.sub(r"^offer_id\s*[=:：]\s*", "", offer_id)
        target = _find_offer(offer_id)
        if target:
            if target["status"] == "accepted":
                return {"action": "accept", "offer": target, "already": True}
            if target["status"] == "rejected":
                return None
            return {"action": "accept", "offer": target}
    pending = _pending_offers(sid, raw)
    if not pending:
        return None
    if REJECT_RE.search(raw):
        return {"action": "reject", "order_id": pending[0]["order_id"]}
    lowered = raw.lower()
    for otype, keywords in TYPE_KEYWORDS:
        if any(kw.lower() in lowered for kw in keywords):
            for offer in pending:
                if offer["type"] == otype:
                    return {"action": "accept", "offer": offer}
    if CONTINUE_REFUND_RE.search(raw):
        return None
    if GENERIC_ACCEPT_RE.search(raw):
        return {"action": "accept", "offer": pending[0]}
    return None


def list_pending(session_id: str | None = None) -> list[dict[str, Any]]:
    return list_offers(session_id=session_id or CURRENT_SESSION_ID.get(), status="pending")


def latest_card(session_id: str | None = None, order_id: str | None = None) -> dict[str, Any] | None:
    """构造 done 事件里的结构化 save_sale 字段（offers 数组 + 当前状态）。"""
    sid = (session_id or CURRENT_SESSION_ID.get() or "default").strip()
    offers = list_offers(session_id=sid, order_id=order_id)
    if not offers and order_id:
        offers = list_offers(order_id=order_id)
    if not offers:
        return None
    offers = list(reversed(offers))
    accepted = next((o for o in offers if o["status"] == "accepted"), None)
    pending = [o for o in offers if o["status"] == "pending"]
    status = "accepted" if accepted else ("pending" if pending else "rejected")
    card: dict[str, Any] = {
        "order_id": order_id or offers[0]["order_id"],
        "session_id": sid,
        "status": status,
        "offers": offers,
    }
    if accepted:
        card["accepted_offer"] = accepted
    return card


def _tool(action: str, order_id: str | None = None, offer_id: str | None = None,
          reason: str | None = None, choice: str | None = None,
          session_id: str | None = None) -> str:
    if action == "create":
        if not order_id:
            return json.dumps({"ok": False, "violations": ["create 需要 order_id"]}, ensure_ascii=False)
        return json.dumps(create_offers(order_id, session_id=session_id, reason=reason), ensure_ascii=False)
    if action == "accept":
        if not offer_id and choice:
            decision = detect_reply(choice, session_id=session_id)
            if decision and decision.get("action") == "accept":
                offer_id = decision["offer"]["offer_id"]
        res = accept_offer(offer_id=offer_id, session_id=session_id, order_id=order_id)
        return json.dumps(res, ensure_ascii=False)
    if action == "reject":
        if offer_id:
            res = reject_offer(offer_id)
        else:
            res = reject_pending(session_id=session_id, order_id=order_id)
        return json.dumps(res, ensure_ascii=False)
    return json.dumps({"ok": False, "violations": [f"action 必须是 create/accept/reject，收到: {action!r}"]}, ensure_ascii=False)


register(Tool(
    name="save_sale",
    description=(
        "挽单引擎 Save-the-Sale：客户提出退款/退货时先调用 action='create' 生成 2-4 个挽单方案"
        "（换尺码/换款/延期收货/优惠券补偿）并展示给客户选择，不要直接走退款；"
        "客户点选或回复「换XL」等即 action='accept'（可传 offer_id 或 choice 原文），确认换货登记、不执行退款；"
        "客户明确拒绝才 action='reject'，之后才继续原退款链路。"
    ),
    parameters=param_schema(
        action={"type": "string", "enum": ["create", "accept", "reject"], "description": "create=生成挽单方案；accept=接受；reject=拒绝"},
        order_id={"type": "string", "description": "订单号（create 必填，accept/reject 可选）"},
        offer_id={"type": "string", "description": "方案 ID（accept/reject 精确匹配用，可选）"},
        reason={"type": "string", "description": "客户退款/退货原因（create 可选）"},
        choice={"type": "string", "description": "客户选择原文（如 换XL，accept 关键词匹配用）"},
        session_id={"type": "string", "description": "会话 ID（缺省取当前会话上下文）"},
        required=["action"],
    ),
    fn=_tool,
))
