# -*- coding: utf-8 -*-
"""主动服务自测 —— `python -m backend.app.proactive.selftest`。

覆盖 11 条断言（全部离线，不调 LLM、不发外部渠道、不动 data/ 生产库）：
    规则命中 / 规则不打扰 / 高风险判定 / 静默时段 / 幂等 / 静默延后 /
    退订 / 频控 / 低风险自动触达 / 高风险审批后触达 / 草拟降级模板
每个用例用独立临时库（proactive.db + 临时 app.db），跑完即删。
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from .. import store
from . import draft, models, rules, worker

DAY = 86400
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=rules.SHANGHAI_TZ).timestamp()
NIGHT = datetime(2026, 12, 18, 23, 30, tzinfo=rules.SHANGHAI_TZ).timestamp()

_passed = 0
_failed = 0


@contextlib.contextmanager
def sandbox():
    """临时 proactive 库 + 临时会话库（不动 data/*.db）。"""
    tmp = Path(tempfile.mkdtemp(prefix="proactive-selftest-"))
    db = tmp / "proactive.db"
    models.init_db(db)
    old_store_path = store.DB_PATH
    store.DB_PATH = tmp / "app.db"
    try:
        yield db
    finally:
        store.DB_PATH = old_store_path
        shutil.rmtree(tmp, ignore_errors=True)


def check(name: str, fn) -> None:
    global _passed, _failed
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 — 自测需要一条条报错，不中断
        _failed += 1
        print(f"FAIL {name}: {exc}")
    else:
        _passed += 1
        print(f"PASS {name}")


def logistics_payload(**overrides) -> dict:
    payload = {
        "order_id": "SO20261027001",
        "user_hint": "u-logistics",
        "original_eta": "2026-12-19T18:00:00+08:00",
        "new_eta": "2026-12-21T18:00:00+08:00",  # 延迟 48h > 24h 阈值
        "tracking_no": "SF1234567890",
    }
    payload.update(overrides)
    return payload


def refund_payload(**overrides) -> dict:
    payload = {
        "order_id": "SO20261027009",
        "refund_id": "RF20261218001",
        "user_hint": "u-refund",
        "amount": 199,
        "reason": "收款银行卡已注销，渠道退回失败",
    }
    payload.update(overrides)
    return payload


# ────────────────────────────── 用例 ──────────────────────────────

def test_rule_logistics_hit() -> None:
    decision = rules.evaluate("logistics_delay", logistics_payload())
    assert decision.hit is True, "延迟 48h 应命中规则"
    assert decision.risk == rules.RISK_LOW, "物流延迟应为低风险"
    assert decision.dedupe_key.startswith("logistics_delay:SO20261027001:"), decision.dedupe_key
    assert "48 小时" in decision.summary, decision.summary


def test_rule_logistics_below_threshold() -> None:
    decision = rules.evaluate(
        "logistics_delay",
        logistics_payload(original_eta="2026-12-19T18:00:00+08:00", new_eta="2026-12-20T06:00:00+08:00"),
    )
    assert decision.hit is False, "延迟 12h 不应打扰用户"
    assert decision.skip_reason and "24h" in decision.skip_reason, decision.skip_reason


def test_rule_refund_high_risk() -> None:
    decision = rules.evaluate("refund_failed", refund_payload())
    assert decision.hit is True
    assert decision.risk == rules.RISK_HIGH, "退款失败涉及资金，必须高风险待审批"
    assert decision.dedupe_key == "refund_failed:RF20261218001"


def test_quiet_hours_window() -> None:
    assert rules.in_quiet_hours(NIGHT) is True, "23:30 应处于静默时段"
    assert rules.in_quiet_hours(NOW) is False, "10:00 不应静默"
    allowed = rules.to_shanghai(rules.next_allowed_ts(NIGHT))
    assert allowed == datetime(2026, 12, 19, 8, 0, tzinfo=rules.SHANGHAI_TZ), allowed


def test_dedupe_idempotent() -> None:
    with sandbox() as db:
        first = worker.ingest_event("logistics_delay", logistics_payload(), now=NOW, db_path=db)
        second = worker.ingest_event("logistics_delay", logistics_payload(), now=NOW + 60, db_path=db)
        assert first["deduped"] is False
        assert second["deduped"] is True, "同 dedupe_key 应幂等"
        assert first["case"]["id"] == second["case"]["id"]
        assert len(models.list_cases(db_path=db)) == 1, "重复事件不得建第二单"


def test_quiet_hours_defers_delivery() -> None:
    with sandbox() as db:
        worker.ingest_event("logistics_delay", logistics_payload(), now=NIGHT, db_path=db)
        result = worker.tick(now=NIGHT, db_path=db, use_llm=False)
        case = models.list_cases(db_path=db)[0]
        assert case["state"] == "drafting", case["state"]
        assert case["next_run_at"] > NIGHT, "静默时段应顺延到 08:00 后"
        assert models.list_contacts(case["id"], db_path=db) == [], "静默时段不得触达"
        assert result["quiet_hours"] is True


def test_opt_out_suppresses() -> None:
    with sandbox() as db:
        models.set_consent("u-logistics", True, now=NOW, db_path=db)
        worker.ingest_event("logistics_delay", logistics_payload(), now=NOW, db_path=db)
        worker.tick(now=NOW, db_path=db, use_llm=False)
        case = models.list_cases(db_path=db)[0]
        assert case["state"] == "suppressed", case["state"]
        assert "退订" in str(case["reason"]), case["reason"]
        assert models.list_contacts(case["id"], db_path=db) == []


def test_frequency_cap() -> None:
    with sandbox() as db:
        first = worker.ingest_event("logistics_delay", logistics_payload(), now=NOW, db_path=db)
        worker.tick(now=NOW, db_path=db, use_llm=False)
        assert models.get_case(first["case"]["id"], db_path=db)["state"] == "sent"

        second = worker.ingest_event(
            "logistics_delay",
            logistics_payload(order_id="SO20261027002"),
            now=NOW + 3600,
            db_path=db,
        )
        worker.tick(now=NOW + 3600, db_path=db, use_llm=False)
        capped = models.get_case(second["case"]["id"], db_path=db)
        assert capped["state"] == "suppressed", capped["state"]
        assert "频控" in str(capped["reason"]), capped["reason"]


def test_low_risk_auto_delivery() -> None:
    with sandbox() as db:
        worker.ingest_event("logistics_delay", logistics_payload(), now=NOW, db_path=db)
        worker.tick(now=NOW, db_path=db, use_llm=False)
        case = models.list_cases(db_path=db)[0]
        assert case["state"] == "sent", case["state"]
        contacts = models.list_contacts(case["id"], db_path=db)
        assert len(contacts) == 1 and contacts[0]["status"] == "sent"
        session = store.get_session(case["session_id"])
        assert session is not None, "应写入（或新建）会话"
        last = session["messages"][-1]
        assert last["role"] == "assistant"
        assert "【主动播报】" in last["content"], last["content"][:40]
        assert "改地址" in last["content"] or "拦截" in last["content"]


def test_high_risk_needs_approval_then_delivers() -> None:
    with sandbox() as db:
        worker.ingest_event("refund_failed", refund_payload(), now=NOW, db_path=db)
        worker.tick(now=NOW, db_path=db, use_llm=False)
        case = models.list_cases(db_path=db)[0]
        assert case["state"] == "pending_approval", case["state"]
        assert case["draft_text"], "待审批单必须已备好草稿"
        assert models.list_contacts(case["id"], db_path=db) == [], "未审批不得触达"

        approved = worker.approve_case(case["id"], now=NOW + 60, db_path=db)
        assert approved["state"] == "sent", approved["state"]
        session = store.get_session(approved["session_id"])
        assert session is not None
        content = session["messages"][-1]["content"]
        assert "【主动播报】" in content and "退款" in content, content[:60]


def test_draft_fallback_on_llm_failure() -> None:
    case = {"event_type": "logistics_delay", "payload_json": logistics_payload()}

    async def boom(_messages):
        raise RuntimeError("LLM 不可用")

    text = asyncio.run(draft.generate(case, llm_fn=boom))
    assert text == draft.template_draft(case), "LLM 失败必须降级为模板文案"
    assert "SO20261027001" in text and len(text) > 20


CHECKS = (
    ("规则命中：物流延迟 48h", test_rule_logistics_hit),
    ("规则不打扰：延迟 12h", test_rule_logistics_below_threshold),
    ("规则判定：退款失败=高风险", test_rule_refund_high_risk),
    ("静默时段 22:00-08:00", test_quiet_hours_window),
    ("幂等：同 dedupe_key 只建一单", test_dedupe_idempotent),
    ("静默时段延后不触达", test_quiet_hours_defers_delivery),
    ("退订 opt-out 抑制", test_opt_out_suppresses),
    ("频控：同用户 24h 内 1 次", test_frequency_cap),
    ("低风险自动写入会话", test_low_risk_auto_delivery),
    ("高风险待审批 → approve 触达", test_high_risk_needs_approval_then_delivers),
    ("草拟降级模板", test_draft_fallback_on_llm_failure),
)


def main() -> int:
    for name, fn in CHECKS:
        check(name, fn)
    total = len(CHECKS)
    print(f"\nPASS {_passed}/{total}")
    if _failed:
        print(f"RESULT FAIL {_failed} failed exit=1")
        return 1
    print("RESULT PASS exit=0")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
