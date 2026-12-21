# -*- coding: utf-8 -*-
"""主动服务规则引擎 —— 纯函数，无 IO、无 LLM，可独立单测。

原则：**规则决定是否打扰，Agent 决定说什么**。
本模块只回答四个问题：
    1. 这条事件该不该升级为一次主动触达？（hit）
    2. 去重键是什么？（dedupe_key，同键不重复建单）
    3. 风险等级？（low=自动写入会话 / high=待人工审批）
    4. 触达对象是谁？（user_hint / session_id）

时区统一 Asia/Shanghai（中国自 1991 年起无夏令时，固定 UTC+8；
Windows 上 zoneinfo 缺 tzdata，故用固定偏移，零依赖且正确）。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

SHANGHAI_TZ = timezone(timedelta(hours=8), "Asia/Shanghai")

QUIET_START_HOUR = 22  # 22:00 起静默
QUIET_END_HOUR = 8  # 08:00 恢复
QUIET_END_MINUTE = 8 * 60

FREQ_WINDOW_SECONDS = 24 * 3600  # 同用户 24h 内最多触达 1 次

LOGISTICS_DELAY_THRESHOLD_SECONDS = 24 * 3600  # 预计送达变化 > 24h 才播报

KNOWN_EVENT_TYPES = ("logistics_delay", "refund_failed")

RISK_LOW = "low"
RISK_HIGH = "high"


@dataclass(frozen=True)
class Decision:
    """规则判定结果（不可变，worker / API 共用）。"""

    hit: bool
    event_type: str
    dedupe_key: str
    risk: str
    user_hint: str
    session_id: str | None
    summary: str
    skip_reason: str | None = None


# ────────────────────────────── 时间工具 ──────────────────────────────

def now_ts() -> float:
    return time.time()


def to_shanghai(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, SHANGHAI_TZ)


def parse_ts(value: Any) -> float | None:
    """接受 epoch 数字 / ISO 8601 / `YYYY-MM-DD`；无时区按 Asia/Shanghai 解释。

    解析不出来返回 None（规则层据此降级，不抛异常）。
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    iso = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.timestamp()


def format_ts(ts: float | None) -> str:
    """`12-19 18:00`（上海本地，人读文案用）。"""
    if ts is None:
        return "待确认"
    return to_shanghai(ts).strftime("%m-%d %H:%M")


def in_quiet_hours(now: float) -> bool:
    """22:00–08:00（Asia/Shanghai）不触达。"""
    hour = to_shanghai(now).hour
    return hour >= QUIET_START_HOUR or hour < QUIET_END_HOUR


def next_allowed_ts(now: float) -> float:
    """当前若处于静默时段，返回下一个 08:00 的时间戳；否则原样返回。"""
    local = to_shanghai(now)
    if not in_quiet_hours(now):
        return now
    target = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
        minutes=QUIET_END_MINUTE
    )
    if local.hour >= QUIET_START_HOUR:
        target += timedelta(days=1)
    return target.timestamp()


# ────────────────────────────── 去重键 ──────────────────────────────

def dedupe_key(event_type: str, payload: dict) -> str:
    """确定性去重键：显式传入优先，否则按场景语义构造。

    - 物流延迟：订单号 + 新预计送达时刻（同一单再次推迟算新事件）
    - 退款失败：退款单号（无则订单号）——同一笔退款只告知一次
    - 其它：事件类型 + payload 规范化哈希
    """
    explicit = str(payload.get("dedupe_key") or "").strip()
    if explicit:
        return explicit

    if event_type == "logistics_delay":
        order_id = str(payload.get("order_id") or "").strip()
        new_eta = parse_ts(payload.get("new_eta"))
        if order_id and new_eta is not None:
            return f"logistics_delay:{order_id}:{to_shanghai(new_eta).strftime('%Y%m%d%H%M')}"
        if order_id:
            return f"logistics_delay:{order_id}"

    if event_type == "refund_failed":
        ref = str(payload.get("refund_id") or payload.get("order_id") or "").strip()
        if ref:
            return f"refund_failed:{ref}"

    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:12]
    return f"{event_type}:{digest}"


# ────────────────────────────── 规则 ──────────────────────────────

def _user_hint(payload: dict) -> str:
    for key in ("user_hint", "user_id", "buyer", "buyer_id"):
        value = str(payload.get(key) or "").strip()
        if value:
            return value
    order_id = str(payload.get("order_id") or "").strip()
    return f"order:{order_id}" if order_id else "anonymous"


def _session_id(payload: dict) -> str | None:
    for key in ("session_id", "thread_id"):
        value = str(payload.get(key) or "").strip()
        if value:
            return value
    return None


def _logistics_delay(payload: dict) -> Decision:
    key = dedupe_key("logistics_delay", payload)
    user = _user_hint(payload)
    sid = _session_id(payload)
    order_id = str(payload.get("order_id") or "该订单")
    original = parse_ts(payload.get("original_eta"))
    updated = parse_ts(payload.get("new_eta"))

    if original is None or updated is None:
        return Decision(
            hit=False,
            event_type="logistics_delay",
            dedupe_key=key,
            risk=RISK_LOW,
            user_hint=user,
            session_id=sid,
            summary="",
            skip_reason="缺少 original_eta / new_eta，无法判断延迟幅度",
        )

    delay = updated - original
    if delay <= LOGISTICS_DELAY_THRESHOLD_SECONDS:
        return Decision(
            hit=False,
            event_type="logistics_delay",
            dedupe_key=key,
            risk=RISK_LOW,
            user_hint=user,
            session_id=sid,
            summary="",
            skip_reason=f"延迟 {delay / 3600:.1f}h 未超过 24h 阈值",
        )

    summary = (
        f"订单 {order_id} 预计送达由 {format_ts(original)} 推迟到 {format_ts(updated)}"
        f"（延迟约 {delay / 3600:.0f} 小时）"
    )
    return Decision(
        hit=True,
        event_type="logistics_delay",
        dedupe_key=key,
        risk=RISK_LOW,
        user_hint=user,
        session_id=sid,
        summary=summary,
    )


def _refund_failed(payload: dict) -> Decision:
    key = dedupe_key("refund_failed", payload)
    user = _user_hint(payload)
    sid = _session_id(payload)
    order_id = str(payload.get("order_id") or "该订单")
    reason = str(payload.get("reason") or "").strip()

    if not reason:
        return Decision(
            hit=False,
            event_type="refund_failed",
            dedupe_key=key,
            risk=RISK_HIGH,
            user_hint=user,
            session_id=sid,
            summary="",
            skip_reason="退款失败事件缺少 reason，无法给出可解释通知",
        )

    amount = payload.get("amount")
    amount_text = f"¥{amount}" if amount not in (None, "") else "该笔退款"
    summary = f"订单 {order_id} 的退款（{amount_text}）失败，原因：{reason}"
    return Decision(
        hit=True,
        event_type="refund_failed",
        dedupe_key=key,
        risk=RISK_HIGH,  # 涉及资金，必须人工审批后再触达
        user_hint=user,
        session_id=sid,
        summary=summary,
    )


_RULES = {
    "logistics_delay": _logistics_delay,
    "refund_failed": _refund_failed,
}


def evaluate(event_type: str, payload: dict) -> Decision:
    """事件 → 规则判定。未知事件类型不打扰用户（hit=False）。"""
    rule = _RULES.get(event_type)
    if rule is None:
        return Decision(
            hit=False,
            event_type=event_type,
            dedupe_key=dedupe_key(event_type, payload),
            risk=RISK_LOW,
            user_hint=_user_hint(payload),
            session_id=_session_id(payload),
            summary="",
            skip_reason=f"未注册的事件类型：{event_type}",
        )
    return rule(payload)
