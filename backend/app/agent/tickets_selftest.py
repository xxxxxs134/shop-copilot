# -*- coding: utf-8 -*-
"""转人工工单自测：落库 / 幂等 / 领取 / 结单 / 过滤。"""
from __future__ import annotations

import sys
import uuid

from . import tickets as T


def run() -> int:
    sid = f"selftest-{uuid.uuid4().hex[:8]}"
    tid = f"TK-SELFTEST-{uuid.uuid4().hex[:6]}"
    failures: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        mark = "PASS" if cond else "FAIL"
        print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
        if not cond:
            failures.append(name)

    # 1. 创建
    res = T.create_ticket(
        tid, session_id=sid, rule_id="R4_HIGH_VALUE_REFUND",
        rule_name="高价值退款>500", reason="退款金额 699 > 500",
        category="退款", urgency="high", summary="客户要求退 699 元订单",
    )
    check("创建工单", res.get("ok") and res.get("created"), str(res.get("violations")))
    ticket = res.get("ticket") or {}
    check("state=pending", ticket.get("state") == "pending", ticket.get("state"))
    check("rule_id 落库", ticket.get("rule_id") == "R4_HIGH_VALUE_REFUND")

    # 2. 同 ticket_id 幂等
    res2 = T.create_ticket(tid, session_id=sid, rule_id="R4_HIGH_VALUE_REFUND")
    check("同 ID 幂等复用", res2.get("ok") and res2.get("reused") and not res2.get("created"))

    # 3. 查询过滤
    listed = T.list_tickets(state="pending", session_id=sid)
    check("按 session+state 过滤命中", any(t["ticket_id"] == tid for t in listed),
          f"n={len(listed)}")
    listed_all = T.list_tickets(session_id=sid)
    check("session 全量", len(listed_all) >= 1)

    # 4. 领取
    c = T.claim_ticket(tid, agent="selftest")
    check("领取 pending→claimed", c.get("ok") and (c.get("ticket") or {}).get("state") == "claimed",
          str(c.get("violations")))
    c2 = T.claim_ticket(tid, agent="另一坐席")
    check("重复领取被拒", not c2.get("ok"), str(c2.get("violations")))

    # 5. 结单必须备注
    r0 = T.resolve_ticket(tid, note="  ")
    check("空备注结单被拒", not r0.get("ok"), str(r0.get("violations")))
    r = T.resolve_ticket(tid, note="已联系客户改期发货，客户接受")
    check("结单 claimed→resolved", r.get("ok") and (r.get("ticket") or {}).get("state") == "resolved",
          str(r.get("violations")))
    t = (r.get("ticket") or {})
    check("resolved_at 非空", bool(t.get("resolved_at")))
    r2 = T.resolve_ticket(tid, note="重复")
    check("重复结单被拒", not r2.get("ok"))

    # 6. 结单后不可领取
    c3 = T.claim_ticket(tid)
    check("resolved 不可领取", not c3.get("ok"))

    # 7. stats 含本单
    st = T.stats()
    check("stats.total ≥ 1", st.get("total", 0) >= 1, str(st))
    check("stats.resolve_rate 字段", "resolve_rate" in st)

    # 8. 不存在的工单
    miss = T.claim_ticket("TK-NOPE-000")
    check("不存在工单明确报错", not miss.get("ok"))

    print()
    if failures:
        print(f"RESULT FAIL ({len(failures)}): {', '.join(failures)}")
        return 1
    print("RESULT PASS")
    return 0


if __name__ == "__main__":
    sys.exit(run())
