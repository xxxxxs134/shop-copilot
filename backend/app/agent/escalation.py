"""确定性转人工规则引擎（5 条规则）。

设计原则：企业级可审计、零 LLM 依赖、命中即写明规则名与理由。
规则：
  R1_EXPLICIT_HUMAN    客户显式要求转人工 / 找领导 / 投诉
  R2_ANGRY_REPEAT      客户愤怒且连续 >= 2 轮
  R3_REPEAT_INTENT     同一意图连续重复 >= 3 轮仍未解决
  R4_HIGH_VALUE_REFUND 退款意图且订单金额 > 500 元
  R5_CLARIFY_3X        连续第 3 次仍处于低置信 clarify 追问

运营可调参数集中在下方「可运营配置位」。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

# ── 可运营配置位：阈值 / 正则 / 词典（改这里即可调整升级策略）──
HIGH_VALUE_THRESHOLD = 500.0
ANGRY_ROUNDS = 2
REPEAT_INTENT_ROUNDS = 3
CLARIFY_ROUNDS = 3

EXPLICIT_HUMAN_RE = re.compile(
    r"(转人工|人工客服|人工服务|找人工|真人客服|要真人|接人工|找你们领导|找领导|"
    r"投诉你们|叫经理|找主管|客服主管|转接人工|human\s*agent)",
    re.I,
)
ANGRY_WORDS: tuple[str, ...] = (
    "垃圾", "骗子", "气死", "太差", "恶心", "滚", "智障", "废物", "坑人", "骗人",
    "什么破", "忍无可忍", "恼火", "曝光", "12315", "消协", "黑店",
)
REFUND_RE = re.compile(r"(退款|退货|退钱|退全款|仅退款|退货退款|返还)")
AMOUNT_RE = re.compile(
    r"(?:[¥￥]\s*(\d+(?:\.\d+)?))"
    r"|(?:(?:金额|实付|合计|总价|订单金额|订单额|支付)\D{0,4}(\d+(?:\.\d+)?))"
    r"|(?:(\d+(?:\.\d+)?)\s*(?:元|块))"
)
ORDER_ID_RE = re.compile(r"(?<![A-Za-z0-9])(SO\d+)(?![A-Za-z0-9])")

RULES: tuple[dict[str, Any], ...] = (
    {"rule_id": "R1_EXPLICIT_HUMAN", "rule_name": "显式要求人工", "priority": 1,
     "desc": "命中「转人工/人工客服/找领导/投诉你们」等显式表达"},
    {"rule_id": "R2_ANGRY_REPEAT", "rule_name": "愤怒且连续≥2轮", "priority": 2,
     "desc": f"当前轮愤怒且连同历史连续 {ANGRY_ROUNDS} 轮出现强烈负面情绪"},
    {"rule_id": "R3_REPEAT_INTENT", "rule_name": "同一意图重复≥3轮", "priority": 3,
     "desc": f"同一业务意图连续 {REPEAT_INTENT_ROUNDS} 轮未解决（clarify 除外）"},
    {"rule_id": "R4_HIGH_VALUE_REFUND", "rule_name": "高价值退款>500", "priority": 4,
     "desc": f"退款意图且订单金额 > {HIGH_VALUE_THRESHOLD:.0f} 元"},
    {"rule_id": "R5_CLARIFY_3X", "rule_name": "第3次低置信追问", "priority": 5,
     "desc": f"连续第 {CLARIFY_ROUNDS} 次仍为低置信 clarify 追问"},
)


@dataclass(frozen=True)
class RuleHit:
    """规则命中结果（可直接写入 SSE step_result / thought_chain）。"""

    rule_id: str
    rule_name: str
    reason: str
    priority: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ── 内部工具 ──
def _normalize_history(history: Any) -> list[tuple[str, str, dict[str, Any]]]:
    out: list[tuple[str, str, dict[str, Any]]] = []
    for item in history or []:
        if isinstance(item, str):
            out.append(("user", item, {}))
        elif isinstance(item, dict):
            role = str(item.get("role") or item.get("sender") or "user").lower()
            text = str(item.get("content") or item.get("text") or item.get("message") or "")
            out.append((role, text, item))
    return out


def _user_messages(history: Any) -> list[tuple[str, dict[str, Any]]]:
    return [(t, raw) for role, t, raw in _normalize_history(history) if role == "user"]


def _guess_intent(text: str, raw: dict[str, Any] | None = None) -> str:
    if raw:
        for key in ("intent", "router_intent", "route"):
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    t = (text or "").strip()
    if not t:
        return "unknown"
    if any(w in t for w in ("退款", "退货", "退钱", "售后", "拦截", "快递", "物流", "换货", "补发")):
        return "aftersales"
    if any(w in t for w in ("尺码", "面料", "材质", "颜色", "推荐", "库存", "优惠", "多少钱", "适合", "T恤")):
        return "presales"
    if any(w in t for w in ("订单", "查单")):
        return "order"
    if t in ("嗯", "哦", "啊", "呃", "？", "?", "在吗", "你好", "那个") or len(t) <= 2:
        return "clarify"
    return "unknown"


def _is_angry(text: str) -> bool:
    t = text or ""
    if any(w in t for w in ANGRY_WORDS):
        return True
    return t.count("!") + t.count("！") >= 2 and any(w in t for w in ("气", "烦", "退", "差", "为什么", "怎么"))


def _parse_amount(text: str) -> float:
    best = 0.0
    for m in AMOUNT_RE.finditer(text or ""):
        for g in m.groups():
            if g:
                try:
                    best = max(best, float(g))
                except ValueError:
                    continue
    return best


def _lookup_order_amount(order_id: str) -> float:
    """订单查询（可选数据源；失败/无订单静默返回 0，保证规则引擎纯确定性）。"""
    try:
        from .data_provider import get_provider

        orders = get_provider().get_orders(order_id=order_id) or []
        if not orders:
            return 0.0
        amount = orders[0].get("amount")
        if isinstance(amount, (int, float)):
            return float(amount)
        return _parse_amount(str(amount or ""))
    except Exception:
        return 0.0


def _hit(rule_id: str, reason: str) -> RuleHit:
    meta = next(r for r in RULES if r["rule_id"] == rule_id)
    return RuleHit(
        rule_id=rule_id,
        rule_name=str(meta["rule_name"]),
        reason=reason,
        priority=int(meta["priority"]),
    )


def check_escalation(
    text: str,
    history: Any = None,
    clarify_round: int = 0,
    router_intent: str | None = None,
    order_amount: float | None = None,
) -> RuleHit | None:
    """按优先级检查 5 条转人工规则；未命中返回 None。

    Args:
        text: 当前用户消息原文
        history: 历史消息，元素可为 str 或 {"role","content","intent"} dict
        clarify_round: graph 中累计的 clarify 次数（第 3 次传 3）
        router_intent: 本轮 router 意图（可选，用于规则⑤与历史意图识别）
        order_amount: 已知订单金额（可选；缺省按文本金额与订单号查询）
    """
    current = (text or "").strip()
    user_hist = _user_messages(history)
    hist_texts = [t for t, _ in user_hist]

    # ① 显式要求人工
    m = EXPLICIT_HUMAN_RE.search(current)
    if m:
        return _hit("R1_EXPLICIT_HUMAN", f"客户明确表达「{m.group(1)}」，需人工客服接管")

    # ② 愤怒且连续 >= 2 轮
    if _is_angry(current):
        angry_hist = 0
        for t in reversed(hist_texts):
            if _is_angry(t):
                angry_hist += 1
            else:
                break
        rounds = 1 + angry_hist
        if rounds >= ANGRY_ROUNDS:
            return _hit("R2_ANGRY_REPEAT", f"客户连续 {rounds} 轮出现强烈负面情绪，优先人工安抚")

    # ③ 同一意图重复 >= 3 轮（clarify 由规则⑤单独处理）
    cur_intent = (router_intent or _guess_intent(current)).strip().lower()
    if cur_intent not in ("", "unknown", "clarify"):
        same = 0
        for t, raw in reversed(user_hist):
            if _guess_intent(t, raw).strip().lower() == cur_intent:
                same += 1
            else:
                break
        rounds = 1 + same
        if rounds >= REPEAT_INTENT_ROUNDS:
            return _hit("R3_REPEAT_INTENT", f"意图「{cur_intent}」已连续 {rounds} 轮未解决，转人工跟进")

    # ④ 高价值退款 > 500
    refund_intent = cur_intent == "aftersales" or bool(REFUND_RE.search(current)) or any(
        REFUND_RE.search(t) for t in hist_texts[-2:]
    )
    if refund_intent and (REFUND_RE.search(current) or router_intent == "aftersales"):  # noqa: SIM102
        amount = max(float(order_amount or 0.0), _parse_amount(current))
        if amount <= 0:
            for t in reversed(hist_texts[-3:]):
                amount = max(amount, _parse_amount(t))
                if amount > 0:
                    break
        if amount <= 0:
            for oid in ORDER_ID_RE.findall(current):
                amount = max(amount, _lookup_order_amount(oid))
        if amount > HIGH_VALUE_THRESHOLD:
            return _hit("R4_HIGH_VALUE_REFUND", f"退款订单金额 ¥{amount:.2f} > ¥{HIGH_VALUE_THRESHOLD:.0f}，转人工挽留/审批")

    # ⑤ 第 3 次仍 clarify
    effective_round = int(clarify_round or 0)
    if router_intent and str(router_intent).strip().lower() == "clarify":
        if effective_round <= 0:
            hist_clarify = 0
            for t, raw in reversed(user_hist):
                if _guess_intent(t, raw).strip().lower() == "clarify":
                    hist_clarify += 1
                else:
                    break
            effective_round = 1 + hist_clarify
        if effective_round >= CLARIFY_ROUNDS:
            return _hit("R5_CLARIFY_3X", f"已连续 {effective_round} 次低置信追问仍未澄清需求，转人工确认")
    elif effective_round >= CLARIFY_ROUNDS:
        return _hit("R5_CLARIFY_3X", f"已连续 {effective_round} 次追问仍未澄清需求，转人工确认")

    return None


def all_rule_meta() -> list[dict[str, Any]]:
    """规则清单（只读），供前端/文档/审计展示。"""
    return [dict(r) for r in RULES]
