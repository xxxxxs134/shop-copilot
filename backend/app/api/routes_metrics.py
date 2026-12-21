# -*- coding: utf-8 -*-
"""经营指标看板 API（只读 sqlite3 聚合，零新依赖）。

契约：
    GET /v1/metrics/dashboard →
    {kpis, intent_distribution, sessions_today, avg_first_response_ms, transfer_rate,
     save_sale_rate, proactive_sent, resolution_rate, generated_at, degraded, ...}

数据来源与口径（不估算、不虚构，缺失即 0 + degraded=true）：
- data/app.db sessions：今日会话、会话总数、消息数、意图分布；
  转人工会话 = 消息意图为 complaint/escalation，或 thoughtChain 出现 escalation 节点；
  首响 = 前端 nextMessageId 写入的 `m-<Date.now().toString(36)>-<seq>` id 时间戳，
  取每会话第一条 user → 其后第一条 assistant 的差值（无该格式 id 则跳过）。
- data/store.db（种子基线，source=seed）：售后完结率 = 已完成 / 售后单总数；
  订单数、近 30 天 daily_metrics 趋势。
- data/proactive.db（若存在）：contact_log.status='sent' 计数 → proactive_sent。
- save_sale_offers 表（app.db 或 proactive.db 若存在）：挽单率 = 成功 / 总数。
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter

DATA_DIR = Path(__file__).resolve().parents[3] / "data"

_MSG_ID_RE = re.compile(r"^m-([0-9a-z]+)-\d+$")
_TRANSFER_INTENTS = frozenset({"complaint", "escalation"})
_RESOLVED_STATUSES = frozenset({"已完成", "resolved", "completed"})
_SAVE_OK = frozenset(
    {"accepted", "success", "saved", "won", "converted", "挽留成功", "已挽留", "已接受", "成功"}
)
_SAVE_BOOL_COLS = ("saved", "accepted", "success", "won", "converted", "is_saved")
_SAVE_STATUS_COLS = ("status", "result", "outcome", "state")

metrics_router = APIRouter(prefix="/v1/metrics", tags=["metrics"])


def _ro_connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [str(r[1]) for r in conn.execute(f'PRAGMA table_info("{table}")')]


def _msg_ts(msg_id: object) -> int | None:
    if not isinstance(msg_id, str):
        return None
    m = _MSG_ID_RE.match(msg_id)
    if not m:
        return None
    try:
        ts = int(m.group(1), 36)
    except ValueError:
        return None
    return ts if ts > 0 else None


def _as_intent(msg: dict) -> str | None:
    info = msg.get("intent")
    if isinstance(info, dict):
        intent = info.get("intent")
        if isinstance(intent, str) and intent.strip():
            return intent.strip()
    return None


def _is_transfer(msg: dict) -> bool:
    if _as_intent(msg) in _TRANSFER_INTENTS:
        return True
    chain = msg.get("thoughtChain")
    if isinstance(chain, list):
        return any(
            isinstance(step, dict) and step.get("agent") == "escalation" for step in chain
        )
    return False


def _first_response_ms(messages: list) -> int | None:
    """同一会话内：第一条 user 消息 → 其后第一条 assistant 消息的时间差。"""
    start: int | None = None
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        ts = _msg_ts(msg.get("id"))
        if ts is None:
            continue
        if role == "user" and start is None:
            start = ts
        elif role == "assistant" and start is not None:
            return ts - start if ts >= start else None
    return None


def _empty_app(degraded: list[str]) -> dict:
    degraded.append("app.db")
    return {
        "sessions_total": 0,
        "sessions_today": 0,
        "messages_total": 0,
        "intent_distribution": [],
        "avg_first_response_ms": 0,
        "transfer_rate": 0.0,
        "transferred_sessions": 0,
        "first_response_samples": 0,
    }


def _read_app(app_db: Path, degraded: list[str]) -> dict:
    if not app_db.exists():
        return _empty_app(degraded)
    try:
        conn = _ro_connect(app_db)
    except sqlite3.Error:
        return _empty_app(degraded)
    try:
        if not _has_table(conn, "sessions"):
            return _empty_app(degraded)
        rows = conn.execute("SELECT id, messages, created_at FROM sessions").fetchall()
    except sqlite3.Error:
        return _empty_app(degraded)
    finally:
        conn.close()

    day_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    counts: dict[str, int] = {}
    sessions_total = 0
    sessions_today = 0
    messages_total = 0
    transferred = 0
    latencies: list[int] = []
    for row in rows:
        sessions_total += 1
        try:
            if float(row["created_at"] or 0) >= day_start:
                sessions_today += 1
        except (TypeError, ValueError):
            pass
        try:
            messages = json.loads(row["messages"] or "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            messages = []
        if not isinstance(messages, list):
            continue
        messages_total += len(messages)
        transferred_flag = False
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            intent = _as_intent(msg)
            if intent:
                counts[intent] = counts.get(intent, 0) + 1
            if _is_transfer(msg):
                transferred_flag = True
        if transferred_flag:
            transferred += 1
        latency = _first_response_ms(messages)
        if latency is not None:
            latencies.append(latency)

    dist = [
        {"intent": k, "count": v}
        for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return {
        "sessions_total": sessions_total,
        "sessions_today": sessions_today,
        "messages_total": messages_total,
        "intent_distribution": dist,
        "avg_first_response_ms": round(sum(latencies) / len(latencies)) if latencies else 0,
        "transfer_rate": round(transferred / sessions_total * 100, 1) if sessions_total else 0.0,
        "transferred_sessions": transferred,
        "first_response_samples": len(latencies),
    }


def _read_store(store_db: Path, degraded: list[str]) -> dict:
    out = {
        "orders_total": 0,
        "aftersales_total": 0,
        "aftersales_resolved": 0,
        "resolution_rate": 0.0,
        "daily_trend": [],
    }
    if not store_db.exists():
        degraded.append("resolution_rate")
        return out
    try:
        conn = _ro_connect(store_db)
    except sqlite3.Error:
        degraded.append("resolution_rate")
        return out
    try:
        if _has_table(conn, "orders"):
            out["orders_total"] = int(conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0])
        else:
            degraded.append("resolution_rate")
        if _has_table(conn, "aftersales"):
            total, resolved = conn.execute(
                "SELECT COUNT(*), SUM(CASE WHEN status IN (%s) THEN 1 ELSE 0 END)"
                " FROM aftersales" % ",".join("?" for _ in _RESOLVED_STATUSES),
                tuple(_RESOLVED_STATUSES),
            ).fetchone()
            out["aftersales_total"] = int(total or 0)
            out["aftersales_resolved"] = int(resolved or 0)
            if out["aftersales_total"]:
                out["resolution_rate"] = round(
                    out["aftersales_resolved"] / out["aftersales_total"] * 100, 1
                )
        else:
            degraded.append("resolution_rate")
        if _has_table(conn, "daily_metrics"):
            rows = conn.execute(
                "SELECT date, gmv, orders, conversion_rate, refund_rate"
                " FROM daily_metrics ORDER BY date DESC LIMIT 30"
            ).fetchall()
            out["daily_trend"] = [
                {
                    "date": str(r["date"]),
                    "gmv": round(float(r["gmv"] or 0), 2),
                    "orders": int(r["orders"] or 0),
                    "conversion_rate": float(r["conversion_rate"] or 0),
                    "refund_rate": float(r["refund_rate"] or 0),
                }
                for r in reversed(rows)
            ]
    except sqlite3.Error:
        degraded.append("resolution_rate")
    finally:
        conn.close()
    return out


def _count_sent(conn: sqlite3.Connection) -> int | None:
    if _has_table(conn, "contact_log"):
        return int(
            conn.execute("SELECT COUNT(*) FROM contact_log WHERE status = 'sent'").fetchone()[0]
        )
    if _has_table(conn, "proactive_cases"):
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM proactive_cases WHERE state = 'sent'"
            ).fetchone()[0]
        )
    return None


def _count_save_offers(conn: sqlite3.Connection) -> tuple[int, int] | None:
    """返回 (total, saved)；表不存在返回 None，结构无法识别返回 (total, 0)。"""
    if not _has_table(conn, "save_sale_offers"):
        return None
    total = int(conn.execute("SELECT COUNT(*) FROM save_sale_offers").fetchone()[0])
    cols = _columns(conn, "save_sale_offers")
    for col in _SAVE_BOOL_COLS:
        if col in cols:
            saved = conn.execute(
                f'SELECT COALESCE(SUM(CASE WHEN "{col}" IN (1, \'1\', \'true\', \'t\', \'yes\')'
                f" THEN 1 ELSE 0 END), 0) FROM save_sale_offers"
            ).fetchone()[0]
            return total, int(saved or 0)
    for col in _SAVE_STATUS_COLS:
        if col in cols:
            try:
                rows = conn.execute(f'SELECT "{col}" FROM save_sale_offers').fetchall()
            except sqlite3.Error:
                return total, 0
            saved = sum(
                1 for r in rows if str(r[0]).strip().lower() in _SAVE_OK
            )
            return total, saved
    return total, 0


def _read_proactive(
    proactive_db: Path, app_db: Path, degraded: list[str]
) -> dict:
    out = {
        "proactive_sent": 0,
        "save_sale_rate": 0.0,
        "save_sale_offers_total": 0,
        "save_sale_saved": 0,
    }
    proactive_conn: sqlite3.Connection | None = None
    if proactive_db.exists():
        try:
            proactive_conn = _ro_connect(proactive_db)
            sent = _count_sent(proactive_conn)
            if sent is None:
                degraded.append("proactive_sent")
            else:
                out["proactive_sent"] = sent
        except sqlite3.Error:
            degraded.append("proactive_sent")
    else:
        degraded.append("proactive_sent")

    offer_result: tuple[int, int] | None = None
    try:
        if proactive_conn is not None:
            try:
                offer_result = _count_save_offers(proactive_conn)
            except sqlite3.Error:
                offer_result = None
        if offer_result is None and app_db.exists():
            try:
                app_conn = _ro_connect(app_db)
                try:
                    offer_result = _count_save_offers(app_conn)
                finally:
                    app_conn.close()
            except sqlite3.Error:
                offer_result = None
    finally:
        if proactive_conn is not None:
            proactive_conn.close()

    if offer_result is None:
        degraded.append("save_sale_rate")
    else:
        total, saved = offer_result
        out["save_sale_offers_total"] = total
        out["save_sale_saved"] = saved
        if total:
            out["save_sale_rate"] = round(saved / total * 100, 1)
    return out


def build_dashboard(data_dir: Path | None = None) -> dict:
    """聚合所有数据源；任何单一来源异常都降级为 0，不抛异常。"""
    base = data_dir or DATA_DIR
    app_db = base / "app.db"
    store_db = base / "store.db"
    proactive_db = base / "proactive.db"
    degraded: list[str] = []

    try:
        app = _read_app(app_db, degraded)
    except Exception:  # noqa: BLE001 — 看板接口永不 500
        app = _empty_app(degraded)
    try:
        store = _read_store(store_db, degraded)
    except Exception:  # noqa: BLE001
        store = {"orders_total": 0, "aftersales_total": 0, "aftersales_resolved": 0,
                 "resolution_rate": 0.0, "daily_trend": []}
        degraded.append("resolution_rate")
    try:
        pro = _read_proactive(proactive_db, app_db, degraded)
    except Exception:  # noqa: BLE001
        pro = {"proactive_sent": 0, "save_sale_rate": 0.0,
               "save_sale_offers_total": 0, "save_sale_saved": 0}
        degraded.extend(["proactive_sent", "save_sale_rate"])

    deg_set = set(degraded)
    kpis = [
        {"key": "sessions_today", "label": "今日会话", "value": app["sessions_today"],
         "unit": "次", "source": "app.db", "degraded": "app.db" in deg_set},
        {"key": "avg_first_response_ms", "label": "平均首响",
         "value": app["avg_first_response_ms"], "unit": "ms", "source": "app.db",
         "degraded": "app.db" in deg_set},
        {"key": "transfer_rate", "label": "转人工率", "value": app["transfer_rate"],
         "unit": "%", "source": "app.db", "degraded": "app.db" in deg_set},
        {"key": "save_sale_rate", "label": "挽单率", "value": pro["save_sale_rate"],
         "unit": "%", "source": "save_sale_offers",
         "degraded": "save_sale_rate" in deg_set},
        {"key": "proactive_sent", "label": "主动触达", "value": pro["proactive_sent"],
         "unit": "次", "source": "proactive.db", "degraded": "proactive_sent" in deg_set},
        {"key": "resolution_rate", "label": "售后完结率", "value": store["resolution_rate"],
         "unit": "%", "source": "seed", "degraded": "resolution_rate" in deg_set},
    ]
    return {
        "kpis": kpis,
        "intent_distribution": app["intent_distribution"],
        "sessions_today": app["sessions_today"],
        "avg_first_response_ms": app["avg_first_response_ms"],
        "transfer_rate": app["transfer_rate"],
        "save_sale_rate": pro["save_sale_rate"],
        "proactive_sent": pro["proactive_sent"],
        "resolution_rate": store["resolution_rate"],
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sessions_total": app["sessions_total"],
        "messages_total": app["messages_total"],
        "transferred_sessions": app["transferred_sessions"],
        "first_response_samples": app["first_response_samples"],
        "orders_total": store["orders_total"],
        "aftersales_total": store["aftersales_total"],
        "aftersales_resolved": store["aftersales_resolved"],
        "save_sale_offers_total": pro["save_sale_offers_total"],
        "save_sale_saved": pro["save_sale_saved"],
        "daily_trend": store["daily_trend"],
        "degraded": bool(deg_set),
        "degraded_fields": sorted(deg_set),
        "sources": {
            "sessions": "data/app.db",
            "orders": "data/store.db (seed)",
            "proactive": "data/proactive.db",
            "save_sale": "save_sale_offers",
        },
    }


@metrics_router.get("/dashboard", summary="经营指标看板（只读聚合）")
async def get_metrics_dashboard() -> dict:
    return build_dashboard()
