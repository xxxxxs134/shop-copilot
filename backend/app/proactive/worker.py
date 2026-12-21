# -*- coding: utf-8 -*-
"""主动服务 Worker —— 事件接入 → 规则判定 → Case 状态机 → 草拟 → 触达。

单次 tick（默认）：
    python -m backend.app.proactive.worker
常驻（每 30s 一轮）：
    python -m backend.app.proactive.worker --loop --interval 30

一次 tick 做两件事：
    1. 消费 event_outbox.pending：规则命中则建 case（dedupe_key 幂等），否则 skipped
    2. 处理到点的 case：退订 → 静默时段 → 频控 → 草拟 → 低风险写入会话 / 高风险待审批

触达落点复用 `backend/app/store.py` 的会话存储 API（只调用，不改 schema）：
把通知作为 assistant 消息追加进目标会话，用户下次打开 /chat 即可看到「主动播报」。
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path

from .. import store
from . import draft, models, rules

logger = logging.getLogger("shop-copilot.proactive.worker")

CHANNEL = "inbox"
EVENT_LIMIT = 50
CASE_LIMIT = 20
MAX_TICK_ATTEMPTS = 5


# ────────────────────────────── 事件接入 ──────────────────────────────

def _apply_decision(
    event_id: int,
    event_type: str,
    payload: dict,
    decision: rules.Decision,
    now: float,
    db_path: str | Path | None,
) -> tuple[dict | None, str]:
    """返回 (case, outcome)，outcome ∈ skipped / deduped / created。"""
    if not decision.hit:
        models.mark_event(event_id, "skipped", now=now, db_path=db_path)
        return None, "skipped"
    existing = models.get_case_by_dedupe(decision.dedupe_key, db_path=db_path)
    if existing is not None:
        models.mark_event(event_id, "skipped", now=now, db_path=db_path)
        return existing, "deduped"
    case = models.create_case(decision, payload, now=now, db_path=db_path)
    models.mark_event(event_id, "done", now=now, db_path=db_path)
    return case, "created"


def ingest_event(
    event_type: str,
    payload: dict,
    *,
    now: float | None = None,
    db_path: str | Path | None = None,
) -> dict:
    """同步完成「入队 + 判定 + 建单」，供 POST /v1/proactive/events 使用。

    幂等：同 dedupe_key 已存在 case 时直接返回它（deduped=True），不再建单。
    """
    ts = rules.now_ts() if now is None else now
    decision = rules.evaluate(event_type, payload)

    existing = models.get_case_by_dedupe(decision.dedupe_key, db_path=db_path)
    if existing is not None:
        return {
            "event_id": None,
            "case": existing,
            "deduped": True,
            "skip_reason": None,
            "risk": existing.get("risk"),
        }

    event_id = models.add_event(event_type, payload, now=ts, db_path=db_path)
    case, _outcome = _apply_decision(event_id, event_type, payload, decision, ts, db_path)
    return {
        "event_id": event_id,
        "case": case,
        "deduped": False,
        "skip_reason": None if case else decision.skip_reason,
        "risk": decision.risk,
    }


def process_events(
    *, now: float | None = None, db_path: str | Path | None = None
) -> dict:
    """消费 outbox 中 pending 的事件（ingest_event 之外的生产者走这里）。"""
    ts = rules.now_ts() if now is None else now
    created = skipped = deduped = 0
    for event in models.list_pending_events(EVENT_LIMIT, db_path=db_path):
        try:
            payload = json.loads(event.get("payload_json") or "{}")
        except (TypeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        decision = rules.evaluate(str(event.get("event_type") or ""), payload)
        _case, outcome = _apply_decision(
            int(event["id"]), str(event["event_type"]), payload, decision, ts, db_path
        )
        if outcome == "created":
            created += 1
        elif outcome == "deduped":
            deduped += 1
        else:
            skipped += 1
    return {"events_created": created, "events_skipped": skipped, "events_deduped": deduped}


# ────────────────────────────── 触达 ──────────────────────────────

def _ensure_session(case: dict, db_path: str | Path | None) -> str:
    """目标会话存在则复用；缺失/失效则新建一个 agent 模式会话（/chat 可见）。"""
    sid = str(case.get("session_id") or "").strip()
    if sid and store.get_session(sid) is not None:
        return sid
    title = f"主动服务 · {draft.EVENT_TITLES.get(str(case.get('event_type')), '通知')}"
    session = store.create_session(title, "agent")
    models.update_case(case["id"], {"session_id": session["id"]}, db_path=db_path)
    return str(session["id"])


def deliver_case(
    case: dict,
    text: str,
    *,
    now: float | None = None,
    db_path: str | Path | None = None,
) -> dict:
    """把文案作为 assistant 消息写入会话，并记账。"""
    ts = rules.now_ts() if now is None else now
    sid = _ensure_session(case, db_path)
    session = store.get_session(sid) or {"messages": []}
    messages = list(session.get("messages") or [])
    content = f"【主动播报】\n\n{text}"
    messages.append(
        {
            "id": f"proactive-{case['id']}",
            "role": "assistant",
            "content": content,
            # RAG 模式会话按 parts 渲染；Agent 模式按 content 渲染——两种都带上，前端不用改
            "parts": [{"type": "text", "text": content}],
        }
    )
    store.put_messages(sid, messages)
    models.log_contact(case["id"], CHANNEL, "sent", now=ts, db_path=db_path)
    return models.update_case(
        case["id"],
        {"state": "sent", "last_sent_at": ts, "session_id": sid},
        now=ts,
        db_path=db_path,
    ) or case


# ────────────────────────────── Case 状态机 ──────────────────────────────

def _suppress(case: dict, reason: str, now: float, db_path: str | Path | None) -> dict:
    logger.info("case %s 抑制：%s", case.get("id"), reason)
    return models.update_case(
        case["id"], {"state": "suppressed", "reason": reason}, now=now, db_path=db_path
    ) or case


def _defer(case: dict, next_ts: float, now: float, db_path: str | Path | None) -> dict:
    attempts = int(case.get("attempts") or 0) + 1
    return models.update_case(
        case["id"],
        {"next_run_at": next_ts, "attempts": attempts},
        now=now,
        db_path=db_path,
    ) or case


def _process_case(
    case: dict,
    now: float,
    db_path: str | Path | None,
    use_llm: bool,
) -> str:
    """处理单个到点 case，返回结果标签（供 tick 汇总）。"""
    user_hint = str(case.get("user_hint") or "")

    if models.is_opted_out(user_hint, db_path=db_path):
        _suppress(case, "用户已退订（opt-out），不再主动触达", now, db_path)
        return "suppressed_optout"

    if rules.in_quiet_hours(now):
        _defer(case, rules.next_allowed_ts(now), now, db_path)
        return "deferred_quiet"

    last = models.last_sent_at_for_user(user_hint, db_path=db_path)
    if last is not None and now - last < rules.FREQ_WINDOW_SECONDS:
        _suppress(case, "频控：该用户 24 小时内已触达 1 次", now, db_path)
        return "suppressed_frequency"

    if int(case.get("attempts") or 0) >= MAX_TICK_ATTEMPTS:
        _suppress(case, "重试次数超限", now, db_path)
        return "suppressed_attempts"

    text = str(case.get("draft_text") or "").strip()
    if not text:
        text = draft.generate_sync(case, use_llm=use_llm)
        case = models.update_case(
            case["id"],
            {"draft_text": text, "attempts": int(case.get("attempts") or 0) + 1},
            now=now,
            db_path=db_path,
        ) or case

    if str(case.get("risk")) == rules.RISK_HIGH:
        models.update_case(case["id"], {"state": "pending_approval"}, now=now, db_path=db_path)
        return "pending_approval"

    deliver_case(case, text, now=now, db_path=db_path)
    return "sent"


def process_cases(
    *,
    now: float | None = None,
    db_path: str | Path | None = None,
    use_llm: bool = True,
) -> dict:
    ts = rules.now_ts() if now is None else now
    summary: dict[str, int] = {}
    for case in models.list_due_cases(ts, CASE_LIMIT, db_path=db_path):
        outcome = _process_case(case, ts, db_path, use_llm)
        summary[outcome] = summary.get(outcome, 0) + 1
    return summary


def approve_case(
    case_id: int,
    *,
    now: float | None = None,
    db_path: str | Path | None = None,
    use_llm: bool = False,
) -> dict:
    """人工审批通过：把已草拟文案写入会话。非 pending_approval 状态拒绝。"""
    ts = rules.now_ts() if now is None else now
    case = models.get_case(case_id, db_path=db_path)
    if case is None:
        raise KeyError(f"case {case_id} 不存在")
    if case.get("state") != "pending_approval":
        raise ValueError(f"case {case_id} 当前状态为 {case.get('state')}，只有 pending_approval 可审批")

    if rules.in_quiet_hours(ts):
        models.update_case(
            case["id"],
            {"next_run_at": rules.next_allowed_ts(ts)},
            now=ts,
            db_path=db_path,
        )
        raise ValueError("当前处于静默时段（22:00-08:00），已顺延到 08:00 后触达")

    text = str(case.get("draft_text") or "").strip() or draft.generate_sync(case, use_llm=use_llm)
    if not str(case.get("draft_text") or "").strip():
        models.update_case(case["id"], {"draft_text": text}, now=ts, db_path=db_path)
    return deliver_case(case, text, now=ts, db_path=db_path)


def suppress_case(
    case_id: int,
    reason: str = "人工抑制",
    *,
    now: float | None = None,
    db_path: str | Path | None = None,
) -> dict:
    ts = rules.now_ts() if now is None else now
    case = models.get_case(case_id, db_path=db_path)
    if case is None:
        raise KeyError(f"case {case_id} 不存在")
    if case.get("state") == "sent":
        raise ValueError(f"case {case_id} 已触达，无法抑制")
    return _suppress(case, reason, ts, db_path)


# ────────────────────────────── 入口 ──────────────────────────────

def tick(
    *,
    now: float | None = None,
    db_path: str | Path | None = None,
    use_llm: bool = True,
) -> dict:
    ts = rules.now_ts() if now is None else now
    events = process_events(now=ts, db_path=db_path)
    cases = process_cases(now=ts, db_path=db_path, use_llm=use_llm)
    return {"ts": ts, "quiet_hours": rules.in_quiet_hours(ts), **events, "cases": cases}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="主动服务 worker（事件→规则→case→草拟→触达）")
    parser.add_argument("--loop", action="store_true", help="常驻轮询（默认只跑一次 tick）")
    parser.add_argument("--interval", type=float, default=30.0, help="常驻轮询间隔秒数")
    parser.add_argument("--no-llm", action="store_true", help="跳过 LLM，直接使用模板文案")
    parser.add_argument("--db", default=None, help="proactive 库路径（默认 data/proactive.db）")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db_path = Path(args.db) if args.db else None

    if not args.loop:
        print(json.dumps(tick(db_path=db_path, use_llm=not args.no_llm), ensure_ascii=False))
        return 0

    logger.info("worker 启动：interval=%.0fs llm=%s", args.interval, not args.no_llm)
    try:
        while True:
            try:
                print(json.dumps(tick(db_path=db_path, use_llm=not args.no_llm), ensure_ascii=False), flush=True)
            except Exception as exc:  # noqa: BLE001 — 常驻进程单轮失败不退出
                logger.exception("tick 失败: %s", exc)
            time.sleep(max(1.0, args.interval))
    except KeyboardInterrupt:
        logger.info("worker 退出")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
