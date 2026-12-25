# -*- coding: utf-8 -*-
"""转人工工单持久化 — 企业级坐席队列的存储层。

规则命中 / 模型升级 → escalation_node 落 transfer_tickets →
工作台 /v1/tickets 领取（claim）/ 结单（resolve）。

表设计要点：
- ticket_id 对齐对话内 TK-YYYYMMDDHHMMSS 展示号，幂等防重（同 session+rule 短窗复用）
- state: pending → claimed → resolved（单向，resolve 需 note）
- 落 data/app.db（与 save_sale_offers 同库，不改 store.py 核心 schema）
"""
from __future__ import annotations

import sqlite3
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).resolve().parents[3] / "data" / "app.db"
CURRENT_SESSION_ID: ContextVar[str] = ContextVar(
    "shop_copilot_ticket_session_id", default="default"
)

# ────────────────────────────── DDL ──────────────────────────────

_SCHEMA = """CREATE TABLE IF NOT EXISTS transfer_tickets (
    ticket_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    rule_id TEXT NOT NULL DEFAULT 'MODEL_ESCALATION',
    rule_name TEXT NOT NULL DEFAULT '模型判定升级',
    reason TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '通用',
    urgency TEXT NOT NULL DEFAULT 'medium',
    summary TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'pending',
    agent_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resolved_at TEXT
)"""

_STATE_ORDER = {"pending": 0, "claimed": 1, "resolved": 2}
VALID_STATES = frozenset(_STATE_ORDER)


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(_SCHEMA)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_tickets_state"
        " ON transfer_tickets(state, created_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_tickets_session"
        " ON transfer_tickets(session_id, created_at)"
    )
    return conn


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "ticket_id": row["ticket_id"],
        "session_id": row["session_id"],
        "rule_id": row["rule_id"],
        "rule_name": row["rule_name"],
        "reason": row["reason"],
        "category": row["category"],
        "urgency": row["urgency"],
        "summary": row["summary"],
        "state": row["state"],
        "agent_note": row["agent_note"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row["resolved_at"],
    }


# ────────────────────────────── 写 ──────────────────────────────


def create_ticket(
    ticket_id: str,
    *,
    session_id: str | None = None,
    rule_id: str = "MODEL_ESCALATION",
    rule_name: str = "模型判定升级",
    reason: str = "",
    category: str = "通用",
    urgency: str = "medium",
    summary: str = "",
) -> dict[str, Any]:
    """落工单。同 ticket_id 幂等返回已有行；同 session 近 60s 同 rule 复用，防连点刷单。"""
    tid = str(ticket_id or "").strip()
    if not tid:
        return {"ok": False, "violations": ["create_ticket 需要 ticket_id"]}
    sid = (session_id or CURRENT_SESSION_ID.get() or "default").strip()
    now = _now()
    conn = _connect()
    try:
        existing = conn.execute(
            "SELECT * FROM transfer_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        if existing:
            return {"ok": True, "reused": True, "ticket": _row(existing)}

        # 近 60s 同 session + 同 rule 视为同一次升级，复用不新建
        recent = conn.execute(
            "SELECT * FROM transfer_tickets"
            " WHERE session_id = ? AND rule_id = ?"
            " AND created_at >= datetime('now', '-60 seconds')"
            " ORDER BY created_at DESC LIMIT 1",
            (sid, rule_id),
        ).fetchone()
        if recent:
            return {"ok": True, "reused": True, "ticket": _row(recent)}

        conn.execute(
            "INSERT INTO transfer_tickets"
            " (ticket_id, session_id, rule_id, rule_name, reason,"
            "  category, urgency, summary, state, agent_note,"
            "  created_at, updated_at, resolved_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', '', ?, ?, NULL)",
            (
                tid, sid, rule_id, rule_name, str(reason or "")[:500],
                str(category or "通用")[:40], str(urgency or "medium")[:16],
                str(summary or "")[:2000], now, now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM transfer_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        return {"ok": True, "created": True, "ticket": _row(row)}
    finally:
        conn.close()


def claim_ticket(ticket_id: str, agent: str = "坐席A") -> dict[str, Any]:
    """领取：pending → claimed。已领取/已结单返回明确 violation，不静默覆盖。"""
    tid = str(ticket_id or "").strip()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM transfer_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        if not row:
            return {"ok": False, "violations": [f"工单不存在: {tid}"]}
        state = row["state"]
        if state == "claimed":
            return {"ok": False, "violations": [f"工单 {tid} 已被领取（{row['agent_note'] or '未知坐席'}）"]}
        if state == "resolved":
            return {"ok": False, "violations": [f"工单 {tid} 已结单，不可再领取"]}
        now = _now()
        note = f"claimed:{agent}@{now}"
        conn.execute(
            "UPDATE transfer_tickets SET state='claimed', agent_note=?,"
            " updated_at=? WHERE ticket_id=? AND state='pending'",
            (note, now, tid),
        )
        conn.commit()
        if conn.total_changes == 0:
            return {"ok": False, "violations": [f"工单 {tid} 状态已变化，请刷新"]}
        row = conn.execute(
            "SELECT * FROM transfer_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        return {"ok": True, "ticket": _row(row)}
    finally:
        conn.close()


def resolve_ticket(ticket_id: str, note: str = "") -> dict[str, Any]:
    """结单：claimed（或仍 pending 的兜底）→ resolved，必须留处理备注。"""
    tid = str(ticket_id or "").strip()
    clean_note = str(note or "").strip()
    if not clean_note:
        return {"ok": False, "violations": ["结单必须填写处理备注"]}
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM transfer_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        if not row:
            return {"ok": False, "violations": [f"工单不存在: {tid}"]}
        if row["state"] == "resolved":
            return {"ok": False, "violations": [f"工单 {tid} 已结单"]}
        now = _now()
        conn.execute(
            "UPDATE transfer_tickets SET state='resolved', agent_note=?,"
            " updated_at=?, resolved_at=? WHERE ticket_id=? AND state != 'resolved'",
            (clean_note[:500], now, now, tid),
        )
        conn.commit()
        if conn.total_changes == 0:
            return {"ok": False, "violations": [f"工单 {tid} 已结单"]}
        row = conn.execute(
            "SELECT * FROM transfer_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        return {"ok": True, "ticket": _row(row)}
    finally:
        conn.close()


# ────────────────────────────── 读 ──────────────────────────────


def get_ticket(ticket_id: str) -> dict[str, Any] | None:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM transfer_tickets WHERE ticket_id = ?",
            (str(ticket_id or "").strip(),),
        ).fetchone()
        return _row(row) if row else None
    finally:
        conn.close()


def list_tickets(
    state: str | None = None,
    session_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM transfer_tickets WHERE 1=1"
    params: list[Any] = []
    if state:
        if state not in VALID_STATES:
            raise ValueError(f"state 必须是 {sorted(VALID_STATES)} 之一")
        sql += " AND state = ?"
        params.append(state)
    if session_id:
        sql += " AND session_id = ?"
        params.append(session_id)
    sql += " ORDER BY CASE state"
    for name, order in _STATE_ORDER.items():
        sql += f" WHEN '{name}' THEN {order}"
    sql += " END, created_at DESC LIMIT ?"
    params.append(max(1, min(int(limit or 100), 500)))
    conn = _connect()
    try:
        return [_row(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def stats() -> dict[str, Any]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT state, COUNT(*) AS n FROM transfer_tickets GROUP BY state"
        ).fetchall()
        counts = {s: 0 for s in VALID_STATES}
        for r in rows:
            counts[r["state"]] = r["n"]
        total = sum(counts.values())
        resolved = counts.get("resolved", 0)
        return {
            "total": total,
            "pending": counts.get("pending", 0),
            "claimed": counts.get("claimed", 0),
            "resolved": resolved,
            "resolve_rate": round(resolved / total, 4) if total else 0.0,
        }
    finally:
        conn.close()
