# -*- coding: utf-8 -*-
"""主动服务持久层 —— stdlib sqlite3，零 ORM / 零额外依赖。

独立库 `data/proactive.db`，与会话库 `data/app.db` 分离：
worker 高频读写 outbox 时不会和前端会话写入抢同一把 SQLite 写锁。

四张表（全部 IF NOT EXISTS，首次连接/import 即建）：
    event_outbox      事件收件箱（pending → done / skipped）
    proactive_cases   主动服务工单（状态机 drafting→ready→pending_approval→sent / suppressed）
    contact_log       触达记录（channel + status + sent_at）
    contact_consents  退订意愿（user_hint → opted_out）

所有读写函数都接受可选 `db_path`，便于自测指向临时库；生产默认 `PROACTIVE_DB_PATH`。
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

PROACTIVE_DB_PATH = Path(__file__).resolve().parents[3] / "data" / "proactive.db"

# 工单可写字段白名单（update_case 防注入）
_CASE_FIELDS = frozenset({
    "session_id", "user_hint", "state", "next_run_at", "last_sent_at",
    "attempts", "draft_text", "risk", "reason", "payload_json",
})

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS event_outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at REAL NOT NULL,
        processed_at REAL
    )""",
    """CREATE TABLE IF NOT EXISTS proactive_cases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        dedupe_key TEXT NOT NULL UNIQUE,
        event_type TEXT NOT NULL,
        session_id TEXT,
        user_hint TEXT NOT NULL DEFAULT '',
        state TEXT NOT NULL DEFAULT 'drafting',
        next_run_at REAL NOT NULL,
        last_sent_at REAL,
        attempts INTEGER NOT NULL DEFAULT 0,
        draft_text TEXT,
        risk TEXT NOT NULL DEFAULT 'low',
        reason TEXT,
        payload_json TEXT NOT NULL DEFAULT '{}',
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS contact_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        case_id INTEGER NOT NULL,
        channel TEXT NOT NULL,
        status TEXT NOT NULL,
        sent_at REAL NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS contact_consents (
        user_hint TEXT PRIMARY KEY,
        opted_out INTEGER NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_outbox_status ON event_outbox(status, id)",
    "CREATE INDEX IF NOT EXISTS idx_cases_due ON proactive_cases(state, next_run_at)",
)

# 已建表的库路径（每进程一次；自测换临时库也能自动建）
_INITIALIZED: set[str] = set()


def _resolve(db_path: str | Path | None) -> Path:
    return Path(db_path) if db_path is not None else PROACTIVE_DB_PATH


def _connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = _resolve(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    conn.isolation_level = None  # autocommit：单机 demo 语义，与 store.py 一致
    conn.row_factory = sqlite3.Row
    if str(path) not in _INITIALIZED:
        for stmt in _SCHEMA:
            conn.execute(stmt)
        _INITIALIZED.add(str(path))
    return conn


def init_db(db_path: str | Path | None = None) -> Path:
    """幂等建表 + WAL；首次 import 时自动调用。"""
    path = _resolve(db_path)
    _INITIALIZED.discard(str(path))
    with _connect(path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
    return path


def _row(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


# ────────────────────────────── event_outbox ──────────────────────────────

def add_event(event_type: str, payload: dict, *, now: float | None = None, db_path: str | Path | None = None) -> int:
    """入队一条待处理事件，返回自增 id。"""
    ts = time.time() if now is None else now
    with _connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO event_outbox (event_type, payload_json, status, created_at) VALUES (?, ?, 'pending', ?)",
            (event_type, json.dumps(payload, ensure_ascii=False), ts),
        )
        return int(cur.lastrowid or 0)


def list_pending_events(limit: int = 50, *, db_path: str | Path | None = None) -> list[dict]:
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM event_outbox WHERE status = 'pending' ORDER BY id LIMIT ?", (max(1, limit),)
        ).fetchall()
        return [dict(r) for r in rows]


def mark_event(event_id: int, status: str, *, now: float | None = None, db_path: str | Path | None = None) -> None:
    ts = time.time() if now is None else now
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE event_outbox SET status = ?, processed_at = ? WHERE id = ?", (status, ts, event_id)
        )


# ────────────────────────────── proactive_cases ──────────────────────────────

def get_case(case_id: int, *, db_path: str | Path | None = None) -> dict | None:
    with _connect(db_path) as conn:
        return _row(conn.execute("SELECT * FROM proactive_cases WHERE id = ?", (case_id,)).fetchone())


def get_case_by_dedupe(dedupe_key: str, *, db_path: str | Path | None = None) -> dict | None:
    with _connect(db_path) as conn:
        return _row(
            conn.execute("SELECT * FROM proactive_cases WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
        )


def create_case(decision: Any, payload: dict, *, now: float | None = None, db_path: str | Path | None = None) -> dict:
    """按规则判定结果建单（decision 为 rules.Decision）。

    dedupe_key UNIQUE 兜底：并发重复插入时抛 sqlite3.IntegrityError，
    调用方应先用 get_case_by_dedupe 判定。
    """
    ts = time.time() if now is None else now
    with _connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO proactive_cases"
            " (dedupe_key, event_type, session_id, user_hint, state, next_run_at,"
            "  last_sent_at, attempts, draft_text, risk, reason, payload_json,"
            "  created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'drafting', ?, NULL, 0, NULL, ?, ?, ?, ?, ?)",
            (
                decision.dedupe_key, decision.event_type, decision.session_id, decision.user_hint,
                ts, decision.risk, decision.summary, json.dumps(payload, ensure_ascii=False), ts, ts,
            ),
        )
        case_id = int(cur.lastrowid or 0)
    return get_case(case_id, db_path=db_path) or {}


def update_case(case_id: int, fields: dict, *, now: float | None = None, db_path: str | Path | None = None) -> dict | None:
    """局部更新（字段白名单 + 自动刷新 updated_at）。"""
    clean = {k: v for k, v in fields.items() if k in _CASE_FIELDS}
    if not clean:
        return get_case(case_id, db_path=db_path)
    ts = time.time() if now is None else now
    sets = ", ".join(f"{k} = ?" for k in clean)
    params: list[Any] = list(clean.values())
    params.extend([ts, case_id])
    with _connect(db_path) as conn:
        conn.execute(f"UPDATE proactive_cases SET {sets}, updated_at = ? WHERE id = ?", params)
    return get_case(case_id, db_path=db_path)


def list_cases(state: str | None = None, limit: int = 50, *, db_path: str | Path | None = None) -> list[dict]:
    with _connect(db_path) as conn:
        if state:
            rows = conn.execute(
                "SELECT * FROM proactive_cases WHERE state = ? ORDER BY created_at DESC LIMIT ?",
                (state, max(1, limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM proactive_cases ORDER BY created_at DESC LIMIT ?", (max(1, limit),)
            ).fetchall()
        return [dict(r) for r in rows]


def list_due_cases(now: float, limit: int = 20, *, db_path: str | Path | None = None) -> list[dict]:
    """到点待处理：drafting / ready 且 next_run_at <= now。"""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM proactive_cases WHERE state IN ('drafting', 'ready') AND next_run_at <= ?"
            " ORDER BY next_run_at LIMIT ?",
            (now, max(1, limit)),
        ).fetchall()
        return [dict(r) for r in rows]


# ────────────────────────────── contact_log / consents ──────────────────────────────

def log_contact(case_id: int, channel: str, status: str, *, now: float | None = None, db_path: str | Path | None = None) -> None:
    ts = time.time() if now is None else now
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO contact_log (case_id, channel, status, sent_at) VALUES (?, ?, ?, ?)",
            (case_id, channel, status, ts),
        )


def list_contacts(case_id: int, *, db_path: str | Path | None = None) -> list[dict]:
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT case_id, channel, status, sent_at FROM contact_log WHERE case_id = ? ORDER BY sent_at",
            (case_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def last_sent_at_for_user(user_hint: str, *, db_path: str | Path | None = None) -> float | None:
    """该用户最近一次「成功触达」的时间戳（频控依据，跨 case 统计）。"""
    if not user_hint:
        return None
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT MAX(cl.sent_at) AS ts FROM contact_log cl JOIN proactive_cases c ON c.id = cl.case_id"
            " WHERE c.user_hint = ? AND cl.status = 'sent'",
            (user_hint,),
        ).fetchone()
        return float(row["ts"]) if row and row["ts"] is not None else None


def is_opted_out(user_hint: str, *, db_path: str | Path | None = None) -> bool:
    if not user_hint:
        return False
    with _connect(db_path) as conn:
        row = conn.execute("SELECT opted_out FROM contact_consents WHERE user_hint = ?", (user_hint,)).fetchone()
        return bool(row and row["opted_out"])


def set_consent(user_hint: str, opted_out: bool, *, now: float | None = None, db_path: str | Path | None = None) -> None:
    ts = time.time() if now is None else now
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO contact_consents (user_hint, opted_out, updated_at) VALUES (?, ?, ?)"
            " ON CONFLICT(user_hint) DO UPDATE SET opted_out = excluded.opted_out, updated_at = excluded.updated_at",
            (user_hint, 1 if opted_out else 0, ts),
        )


# 首次 import 即建表（幂等，失败不阻断 import）
try:  # pragma: no cover - 环境相关
    init_db()
except sqlite3.Error:  # pragma: no cover
    pass
