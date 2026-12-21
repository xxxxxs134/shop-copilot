"""转人工规则引擎自测：5 条规则逐条断言，无 LLM / 无网络依赖。

运行：python -m backend.app.agent.escalation_selftest
期望：5/5 命中，全部 PASS，退出码 0。
"""
from __future__ import annotations

import sys
from typing import Any

from .escalation import check_escalation

CASES: list[tuple[str, str, list[Any], dict[str, Any], str]] = [
    (
        "规则① 显式要求人工",
        "我要转人工客服",
        [],
        {},
        "R1_EXPLICIT_HUMAN",
    ),
    (
        "规则② 愤怒且连续≥2轮",
        "骗子！你们就是垃圾服务！",
        [{"role": "user", "content": "什么破东西，气死我了！"}, {"role": "assistant", "content": "抱歉给您带来不便"}],
        {},
        "R2_ANGRY_REPEAT",
    ),
    (
        "规则③ 同一意图重复≥3轮",
        "我要退款",
        [{"role": "user", "content": "帮我退款"}, {"role": "user", "content": "还是要退款"}],
        {},
        "R3_REPEAT_INTENT",
    ),
    (
        "规则④ 高价值退款 > 500",
        "我要退款，订单金额 699 元",
        [],
        {},
        "R4_HIGH_VALUE_REFUND",
    ),
    (
        "规则⑤ 第3次仍 clarify",
        "嗯……就那个吧",
        [{"role": "user", "content": "那个", "intent": "clarify"}, {"role": "user", "content": "嗯", "intent": "clarify"}],
        {"clarify_round": 3, "router_intent": "clarify"},
        "R5_CLARIFY_3X",
    ),
]


def run() -> int:
    passed = 0
    for name, text, history, kwargs, expected in CASES:
        hit = check_escalation(text, history, **kwargs)
        ok = hit is not None and hit.rule_id == expected
        passed += 1 if ok else 0
        got = f"{hit.rule_id}（{hit.rule_name}）— {hit.reason}" if hit else "未命中"
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: 期望 {expected}，实际 {got}")
    print(f"{passed}/{len(CASES)} 命中")
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(run())
