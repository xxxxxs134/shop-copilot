"""多 Agent 客服编排（LangGraph StateGraph）。

对齐参考项目：
- RTY798/ai-customer-service-agent：StateGraph + 纯函数 agent 节点 + 思考链(thought_chain) + escalation 工单
- LoongSuite 电商客服：intent_router → presales|aftersales|clarify → response_review

图结构（售前/售后分流 + 真 handoff + 投诉升级 + 终审反思 + 思考链留痕）：
    START → router → 条件边: clarify | presales | aftersales | escalation
                    clarify → END（追问）
                    presales → 条件边: aftersales（真 handoff）| review
                    aftersales → review
                    escalation → review（生成工单后汇入终审）
                    review → 条件边: presales/aftersales（终审反思 1 轮）| END

- 售前/售后工具集完全隔离（不同 Agent 不同能力）
- thought_chain：每个节点留痕 {agent,status,input,output,detail}，供前端过程可视化 + 审计；
  新增字段（handoff/reflection_round）只增不删
- handoff：router→specialist、presales→aftersales 均写入真实状态与 thought_chain
- review：引用硬校验（缺 [n] 强制补写/反思/降级）+ 金额/单号证据一致性硬校验
- SSE：节点与工具执行过程实时发 step/step_result，终稿按 LLM token 发 delta

注：当前环境 langgraph==0.2.8，尚无 langgraph.types.Command；
真 handoff 用「节点更新 handoff 状态 + 条件边」实现，效果等价于 Command(goto, update)。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator, Callable, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from . import escalation as escalation_mod
from . import guard
from . import router as router_mod
from . import tickets as tickets_mod
from .llm import chat, chat_json, stream_text
from .tools import REGISTRY, save_sale as save_sale_mod

logger = logging.getLogger("shop-copilot.agent.graph")

# 持久化检查点：跨重启保留多轮记忆（data/checkpoints.db，不入库）
_CHECKPOINT_DB = Path(__file__).resolve().parents[3] / "data" / "checkpoints.db"

MAX_STEPS = 5
# 单条工具结果进上下文的字符上限：中文 1 字 ≈ 1-2 token，4000 字 ≈ 4-8k token，
# 足够覆盖订单详情/商品列表；真实大库（如全量订单）超限截断，防撑爆上下文。
TOOL_RESULT_MAX_CHARS = 4000

# 每轮运行的事件发射器（SSE 队列回调）；节点内直接 _emit，不阻塞图执行
_EMITTER: ContextVar[Callable[[dict], None] | None] = ContextVar(
    "shop_copilot_agent_emitter", default=None
)

# 售后强信号（售前节点误接时触发 presales→aftersales 真 handoff）
_ORDER_HINT_RE = re.compile(r"(?<![A-Za-z0-9])SO\d+(?![A-Za-z0-9])")
_AFTERSALES_STRONG = (
    "退款", "退货", "换货", "改地址", "收货地址", "拦截物流", "拦截", "售后单",
    "售后", "到哪", "运单", "签收", "拒收", "补发", "少件", "破损",
)
_AFTERSALES_HINTS = _AFTERSALES_STRONG + ("订单", "物流", "快递", "退款被拒")

# 挽单引擎确定性触发：明确退款/退货动作 + 订单号时先生成方案卡（政策/被拒诊断等问句不触发）
_SAVE_SALE_TRIGGER_RE = re.compile(r"(我要|我想|想|帮我|申请|办理|直接).{0,4}(退款|退货|退钱|退全款|退换货)")
_SAVE_SALE_NOT_OFFER_RE = re.compile(r"(被拒|为什么|为何|政策|规则|多久|几天|到账|怎么退|如何退|流程|能不能退|可以退吗|怎么申请)")
# 本轮 save_sale 工具结果跟踪（ContextVar 隔离并发请求；每轮 _invoke_graph 初始化）
_SAVE_SALE_TRACKER: ContextVar[list[dict] | None] = ContextVar(
    "shop_copilot_save_sale_tracker", default=None
)


# ── 状态 ──────────────────────────────────────────────

class AgentState(TypedDict):
    # 输入：历史 + 最新 user 消息（纯 dict，节点只读，不在此图内追加）
    messages: list[dict]
    intent: str            # presales / aftersales / escalation / clarify
    confidence: float
    router_sentiment: dict | None  # 情绪 {label,score,cues}（前端 chip/共情 banner 用）
    draft: str             # specialist 草稿
    evidence: list[dict]   # 工具证据（传给终审，防幻觉）
    kb_hits: list[dict]    # 知识库命中（供 [n] 引用溯源）
    escalation_ticket: dict | None   # 投诉工单
    thought_chain: list[dict]  # 思考链（节点显式累积，不用 reducer——Checkpointer 跨轮不串）
    final: str             # 终审回复（前端取这个）
    handoff: dict | None   # 真实交接状态 {from,to,reason}
    reflection_round: int  # 终审反思轮次（最多 1 轮）
    review_feedback: str   # 终审缺陷反馈（反思重跑 specialist 用）
    review_pending: bool   # 终审要求回退 specialist
    citation_rewrite_done: bool  # 本轮是否已做强制补引用重写
    guard_note: str        # 输入 guard 留痕
    clarify_count: int     # 连续低置信/澄清轮次（跨轮持久，第 3 次规则⑤升级）
    save_sale: dict | None  # 本轮挽单方案卡（done 事件透传）
    save_sale_confirmed: bool  # 确定性挽单接受短路标记（router → END）
    transfer_ticket: dict | None  # 本轮落库的转人工工单（done 事件透传）


# ── 事件发射（SSE）─────────────────────────────────────

def _emit(event: dict) -> None:
    emit = _EMITTER.get()
    if emit is None:
        return
    try:
        emit(event)
    except Exception:  # noqa: BLE001 — 事件通道失败不能打断 Agent 主流程
        logger.exception("SSE 事件发送失败: type=%s", event.get("type"))


def _step(agent: str, detail: str) -> None:
    """step 事件：节点进入 / 工具调用前（兼容字段 tool/args 一并保留）。"""
    _emit({
        "type": "step",
        "agent": agent,
        "detail": detail,
        "tool": agent,
        "args": {"detail": detail},
    })


def _step_result(tool: str, summary: str, status: str) -> None:
    _emit({"type": "step_result", "tool": tool, "summary": summary, "status": status})


def _delta_event(content: str) -> dict:
    return {"type": "delta", "content": content, "text": content}


def _emit_final_deltas(text: str, chunks: list[str] | None = None) -> str:
    """输出 guard 后发 delta：LLM 原始 token 未改写则逐 token 发，否则整段发。"""
    guarded = guard.mask_phone(text)
    if not guarded:
        return guarded
    if chunks and "".join(chunks) == guarded:
        for piece in chunks:
            if piece:
                _emit(_delta_event(piece))
    else:
        _emit(_delta_event(guarded))
    return guarded


# ── 思考链 / 摘要工具 ──────────────────────────────────

def _thought(agent: str, input_: str, output: str, detail: str = "") -> dict:
    """统一思考链条目（对齐 RTY798 thought_chain）。"""
    return {"agent": agent, "status": "completed", "input": input_, "output": output, "detail": detail}


def _handoff_thought(from_: str, to: str, input_: str, reason: str) -> dict:
    """真实 handoff 留痕：顶层 from/to/reason + 嵌套 handoff，前端与审计均可读。"""
    return {
        "agent": "handoff",
        "status": "completed",
        "input": input_,
        "output": f"{from_} → {to}",
        "detail": f"handoff {from_} → {to}：{reason}",
        "from": from_,
        "to": to,
        "reason": reason,
        "handoff": {"from": from_, "to": to, "reason": reason},
    }


def _brief_result(result: str) -> str:
    """工具返回压缩成一行关键字段，供「Agent 处理过程」展示，避免整段 JSON。"""
    try:
        data = json.loads(result)
    except (json.JSONDecodeError, TypeError):
        return result[:80]
    if isinstance(data, dict):
        if "order_id" in data:
            picked = [f"{k}={data[k]}" for k in ("order_id", "status", "carrier", "tracking_no", "amount") if data.get(k) not in (None, "")]
            if picked:
                return ", ".join(picked)[:120]
        orders = data.get("orders")
        if isinstance(orders, list) and orders and isinstance(orders[0], dict):
            first = orders[0]
            picked = [f"{k}={first[k]}" for k in ("order_id", "status", "carrier", "tracking_no", "amount") if first.get(k) not in (None, "")]
            if picked:
                return ", ".join(picked)[:120]
        items = data.get("items")
        if isinstance(items, list) and items and isinstance(items[0], dict):
            first = items[0]
            picked = [f"{k}={first[k]}" for k in ("name", "price", "stock", "sku_id") if first.get(k) not in (None, "")]
            if picked:
                return ", ".join(picked)[:120]
        keys = ("status", "amount", "paid_amount", "after_amount", "needs_confirm", "error", "message")
        picked = [f"{k}={data[k]}" for k in keys if data.get(k) not in (None, "")]
        if picked:
            return ", ".join(picked)[:120]
    return result[:80]


def _tool_trace(evidence: list[dict]) -> str:
    """把本轮工具调用压成「工具(入参) → 关键返回」，让专家步骤能自证干了什么。"""
    if not evidence:
        return "未调用工具"
    parts: list[str] = []
    for item in evidence:
        name = item.get("tool", "")
        args = item.get("args") or {}
        args_text = ", ".join(f"{k}={v}" for k, v in args.items() if v not in (None, ""))
        brief = _brief_result(str(item.get("result", "")))
        parts.append(f"{name}({args_text})" + (f" → {brief}" if brief else ""))
    return "；".join(parts)[:300]


def _merge_kb_hits(old: list[dict], new: list[dict]) -> list[dict]:
    merged = list(old)
    seen = {(h.get("title", ""), h.get("text", "")) for h in merged}
    for hit in new:
        key = (hit.get("title", ""), hit.get("text", ""))
        if key not in seen:
            merged.append(hit)
            seen.add(key)
    return merged


def _tool_failed(result: str) -> bool:
    try:
        data = json.loads(result)
    except (json.JSONDecodeError, TypeError):
        return False
    if not isinstance(data, dict):
        return False
    return bool(data.get("error")) or data.get("ok") is False


# ── 工具子集（售前/售后隔离）──────────────────────────

def _tools(*names: str) -> list[Any]:
    return [REGISTRY[n] for n in names if n in REGISTRY]

PRESALES_TOOLS = _tools("product_lookup", "kb_search")
# refund_flow 只做退款资格预检（validate），不提供 execute：
# 平台订单页已支持客户自助申请退款，客服 Agent 不替客户越权动钱。
AFTERSALES_TOOLS = _tools(
    "order_lookup", "refund_flow", "modify_address",
    "intercept_logistics", "return_exchange", "kb_search", "save_sale",
)

PRESALES_SYSTEM = """你是电商店铺的售前客服，接待的是准备下单的客户。
职责：介绍商品、回答价格/规格/库存/发货时间、根据客户需求推荐合适商品。
- 先用工具查商品/库存/知识库，再回答，不要凭空编造商品信息
- 需要客户提供更多条件（预算、用途、具体款式）时直接追问，此时无需调用工具
- 推荐时给出 1-3 个选项，并说明推荐理由（贴合客户说的需求）
- 用简洁、亲切的中文，不要暴露任何内部技术细节"""

AFTERSALES_SYSTEM = """你是电商店铺的售后客服，接待的是已下单或有售后问题的客户。
职责：查订单/物流、解答售后政策、诊断退款或退货受阻、安抚情绪。
- 先用工具查订单/售后单/知识库，再回答，涉及具体数字要准确
- 客户没给订单号时直接追问（此时无需调用工具），拿到订单号后再查
- 客户情绪激动时先安抚一句，再给解决方案
- 客户提出退款/退货时：先查订单确认单号与状态，再调用 save_sale(action="create", order_id=...) 生成 2-4 个挽单方案（换尺码/换款/延期/优惠券补偿）并请客户选择，不要直接引导退款；客户明确拒绝挽单（方案已 rejected）后才继续原退款/自助申请或受阻诊断流程
- 退款/退货不在对话内直接执行：正常退款引导客户去订单页自助申请；客户说退款被拒、超时、金额争议或商家不处理时，先查订单与售后单状态，再查售后政策，说明可能原因、证据清单和申诉/升级路径
- 不要承诺“我帮你退款”或“已退款”，只能陈述申请状态、规则依据和下一步动作
- 改地址/拦截物流/退换货是两段式：客户提出后必须先调用对应工具 action="validate" 拿到校验结果/令牌（不得只口头询问确认），再复述预览并请客户确认；客户回复确认后，在同一轮先重新 action="validate" 取新令牌，再立即 action="execute" 执行并复述回执
- 用简洁、温和的中文，不要暴露任何内部技术细节"""

ESCALATION_PROMPT = """你是电商客服的投诉升级处理专员。客户的问题需要转接人工客服处理。
请分析客户的投诉，生成结构化工单信息。
只输出 JSON：{"ticket_summary": "问题简述（20字内）", "issue_category": "问题类别", "detail": "问题详细描述", "urgency": "high/medium/low", "suggested_action": "建议处理方式"}"""

REVIEW_SYSTEM = """你是客服回复的终审员。根据客服草稿和工具查到的证据，生成最终回复。
规则：
1. 只保留有工具证据支持的信息，草稿里没有证据支撑的猜测一律删除
2. 如果提供了知识库证据（[1][2]...），回答中涉及这些内容时用 [n] 角标标注来源，客户可点开核对
3. 语气统一为亲切、专业的中文客服口吻
4. 草稿中的金额/单号/库存/物流数字必须与工具证据一致；若草稿自相矛盾，以工具证据为准并改正
5. 直接输出最终回复，不要任何前缀或解释"""


# ── 路由 / handoff 判定 ────────────────────────────────

def _user_text_of(state: AgentState) -> str:
    messages = state.get("messages") or []
    if not messages:
        return ""
    content = messages[-1].get("content", "")
    return content if isinstance(content, str) else ""


def _router_handoff_reason(intent: str, user_text: str, confidence: float) -> str:
    if intent == "aftersales":
        order = _ORDER_HINT_RE.search(user_text)
        has_request = any(k in user_text for k in _AFTERSALES_HINTS)
        if order and has_request:
            return f"客户提供订单号 {order.group(0)} 并发起售后诉求"
        if order:
            return f"客户提供订单号 {order.group(0)}"
        if has_request:
            return "识别到售后诉求"
        return f"意图路由判定为售后（置信度 {confidence:.2f}）"
    if intent == "presales":
        return f"意图路由判定为售前（置信度 {confidence:.2f}）"
    if intent == "escalation":
        return "识别到投诉/升级诉求"
    return ""


def _presales_handoff_reason(user_text: str) -> str:
    """售前节点兜底：消息里明显带订单号/售后强诉求 → 真 handoff 给售后。"""
    order = _ORDER_HINT_RE.search(user_text)
    if order:
        return f"用户消息包含订单号 {order.group(0)}，需要售后专家核查"
    for keyword in _AFTERSALES_STRONG:
        if keyword in user_text:
            return f"识别到售后诉求关键词「{keyword}」，需要售后专家处理"
    return ""


def _history_for_rules(state: AgentState) -> list[dict]:
    """规则引擎用的历史（不含本轮最新 user 消息）。"""
    msgs = state.get("messages") or []
    return msgs[:-1] if msgs else []


def _clarify_question(user_text: str) -> str:
    """确定性澄清追问：缺订单号问单号（按诉求细化），缺意图问三选一。"""
    text = user_text or ""
    order = _ORDER_HINT_RE.search(text)
    if order:
        return (
            f"关于订单 {order.group(0)}，请问您是想查订单/物流、申请退款，还是修改收货地址？"
            "可以再具体说一下，我来帮您处理。"
        )
    if re.search(r"(退款|退货|退钱|退全款|仅退款)", text):
        return "请问您是想为哪一笔订单申请退款呢？麻烦提供一下订单号（如 SO 开头），我帮您查询退款资格和进度。"
    if re.search(r"(物流|快递|到哪|发货|运单|签收)", text):
        return "请问您想查询哪一笔订单的物流呢？麻烦提供一下订单号（如 SO 开头），我帮您查最新物流进度。"
    if re.search(r"(地址|收货|改址|修改收货|搬家)", text):
        return "请问您要修改哪一笔订单的收货地址呢？麻烦提供一下订单号，我先帮您确认是否还能修改。"
    if re.search(r"(换货|换尺码|换款|退换)", text):
        return "请问您想为哪一笔订单办理退换货呢？麻烦提供一下订单号，我帮您核对售后状态和换货选项。"
    if re.search(r"(订单|查单|单号)", text):
        return "请问您要查询哪一笔订单呢？麻烦提供一下订单号（如 SO 开头），我帮您查订单状态和物流。"
    return "请问您是想查订单、退款，还是修改收货地址？可以再具体说一下，或直接提供订单号，我帮您处理。"


def _save_sale_trigger(user_text: str) -> tuple[bool, str | None]:
    text = user_text or ""
    if not _SAVE_SALE_TRIGGER_RE.search(text) or _SAVE_SALE_NOT_OFFER_RE.search(text):
        return False, None
    m = _ORDER_HINT_RE.search(text)
    return True, (m.group(0) if m else None)


def _save_sale_note(pre: dict) -> str:
    offers = [o for o in (pre.get("offers") or []) if o.get("status") == "pending"]
    lines = [
        f"- {o.get('title', '')}（offer_id={o.get('offer_id', '')}）：{o.get('reason', '')}"
        for o in offers
    ]
    return (
        f"\n\n【Save-the-Sale 挽单引擎已在系统侧生成方案】订单 {pre.get('order_id', '')} 的待选方案：\n"
        + "\n".join(lines)
        + "\n请在回复中先安抚并说明可以换尺码/换款/延期/优惠券补偿，引导客户直接点击下方方案卡或回复「换XL / 选这个」；"
        "不要直接执行退款，也不要声称已退款。"
    )


# ── 节点 ──────────────────────────────────────────────

async def intent_router(state: AgentState) -> dict:
    """意图路由：挽单回复短路 + 低置信澄清 + 规则升级；同一次调用产出情绪（前端 chip 单一真相源）。"""
    _step("router", "进入意图路由，识别意图与情绪")
    user_text = _user_text_of(state)
    sid = save_sale_mod.CURRENT_SESSION_ID.get()
    base_reset: dict[str, Any] = {
        # 每轮重置轮次内状态：否则 Checkpointer 会把上一轮工单/证据/挽单卡带进本轮
        "escalation_ticket": None,
        "draft": "",
        "evidence": [],
        "kb_hits": [],
        "handoff": None,
        "reflection_round": 0,
        "review_feedback": "",
        "review_pending": False,
        "citation_rewrite_done": False,
        "guard_note": "",
        "final": "",
        "save_sale": None,
        "save_sale_confirmed": False,
        "transfer_ticket": None,
    }

    # ① LLM 前确定性挽单回复识别：接受 → 短路确认（不跑 LLM）；拒绝 → 置 rejected 后转售后继续退款
    decision = save_sale_mod.detect_reply(user_text, session_id=sid)
    if decision and decision.get("action") == "accept":
        res = await asyncio.to_thread(
            save_sale_mod.accept_offer,
            offer_id=decision["offer"]["offer_id"],
            session_id=sid,
        )
        if res.get("ok"):
            message = res.get("message") or save_sale_mod.accept_message(res.get("offer") or {})
            final = _emit_final_deltas(message)
            _step("router", "识别到挽单方案接受回复，Save-the-Sale 短路确认（不执行退款）")
            _step("aftersales", "Save-the-Sale 挽单确认：已为您登记换货")
            card = await asyncio.to_thread(
                save_sale_mod.latest_card, session_id=sid, order_id=res.get("order_id"),
            )
            chain = [
                _thought("router", user_text, "aftersales", "Save-the-Sale 接受回复 · 确定性短路确认"),
                _thought(
                    "aftersales", user_text, "已登记换货",
                    f"挽单方案 {res.get('offer_id')}「{res.get('title', '')}」已接受；不调用退款工具",
                ),
            ]
            return {
                **base_reset,
                "intent": "aftersales",
                "confidence": 1.0,
                "router_sentiment": None,
                "clarify_count": 0,
                "save_sale": card,
                "save_sale_confirmed": True,
                "final": final,
                "thought_chain": chain,
            }
    if decision and decision.get("action") == "reject":
        order_id = decision.get("order_id") or None
        await asyncio.to_thread(save_sale_mod.reject_pending, session_id=sid, order_id=order_id)
        card = await asyncio.to_thread(save_sale_mod.latest_card, session_id=sid, order_id=order_id)
        _step("router", "识别到客户拒绝挽单方案，标记 rejected 后继续原退款链路")
        chain = [
            _thought("router", user_text, "aftersales", "Save-the-Sale 拒绝回复 · 确定性转售后继续退款链路"),
        ]
        return {
            **base_reset,
            "intent": "aftersales",
            "confidence": 1.0,
            "router_sentiment": None,
            "clarify_count": 0,
            "save_sale": card,
            "handoff": {"from": "router", "to": "aftersales", "reason": "客户拒绝挽单方案，继续原退款链路"},
            "thought_chain": chain,
        }

    raw_intent, confidence, sentiment = await router_mod.classify(state["messages"])
    prev_clarify = int(state.get("clarify_count") or 0)
    low = raw_intent != "escalation" and (
        raw_intent == "clarify" or confidence < router_mod.LOW_CONFIDENCE_THRESHOLD
    )
    clarify_count = (prev_clarify + 1) if low else 0
    current_intent = "clarify" if low else raw_intent

    hit = escalation_mod.check_escalation(
        user_text,
        _history_for_rules(state),
        clarify_round=clarify_count if low else 0,
        router_intent="clarify" if low else raw_intent,
    )
    detail = f"置信度 {confidence:.2f}"
    if sentiment:
        detail += f" · 情绪{sentiment['label']}"
    guard_note = state.get("guard_note") or ""
    if guard_note:
        detail += f" · {guard_note}"
    if low:
        detail += " · 低置信度/澄清→clarify"
    chain: list[dict] = [_thought("router", user_text, current_intent, detail)]
    handoff: dict | None = None
    reason = ""
    if hit:
        chain[0]["output"] = "escalation"
        chain[0]["detail"] = f"{detail} · 转人工规则命中 {hit.rule_id}"
        chain.append({
            "agent": "escalation_check",
            "status": "completed",
            "input": user_text,
            "output": f"{hit.rule_id} 命中 · {hit.rule_name}",
            "detail": hit.reason,
            "rule_id": hit.rule_id,
            "rule_name": hit.rule_name,
            "reason": hit.reason,
        })
        current_intent = "escalation"
        clarify_count = 0
        reason = f"转人工规则 {hit.rule_id} 命中：{hit.reason}"
    else:
        reason = _router_handoff_reason(current_intent, user_text, confidence)
    if reason:
        handoff = {"from": "router", "to": current_intent, "reason": reason}
        chain.append(_handoff_thought("router", current_intent, user_text, reason))

    return {
        **base_reset,
        "intent": current_intent,
        "confidence": confidence,
        "router_sentiment": sentiment,
        "clarify_count": clarify_count,
        "handoff": handoff,
        "thought_chain": chain,
    }


async def clarify_node(state: AgentState) -> dict:
    """意图不明/低置信 → 确定性追问（缺订单号问单号，缺意图问三选一）；不调用 LLM。"""
    user_text = _user_text_of(state)
    question = _clarify_question(user_text)
    _step("clarify", question)
    final = _emit_final_deltas(question)
    round_no = int(state.get("clarify_count") or 0)
    detail = f"第 {round_no} 次追问澄清（确定性规则）" if round_no else "意图不明，追问澄清"
    return {
        "final": final,
        "thought_chain": [*state.get("thought_chain", []), _thought("clarify", user_text, final, detail)],
    }


async def _run_react(
    messages: list[dict],
    tools: list[Any],
    system: str,
    *,
    agent: str,
    feedback: str = "",
) -> tuple[str, list[dict], list[dict]]:
    """ReAct 循环：返回 (最终文本, 工具证据, 知识库命中)。kb_search 结果单独收集供 [n] 引用。"""
    if feedback:
        system = (
            f"{system}\n\n【终审反馈 · 第 1 轮反思】上一轮终审发现以下缺陷：{feedback}\n"
            "请针对反馈重新核查（必要时重新调用工具/知识库），再给出修正后的回答。"
        )
    msgs = [{"role": "system", "content": system}, *messages]
    evidence: list[dict] = []
    kb_hits: list[dict] = []
    for _ in range(MAX_STEPS):
        msg = await chat(msgs, tools=tools, temperature=0.3)
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return (msg.get("content") or "").strip(), evidence, kb_hits
        msgs.append({"role": "assistant", "content": msg.get("content"), "tool_calls": tool_calls})
        for tc in tool_calls:
            fn = tc.get("function", {})
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            args_brief = json.dumps(args, ensure_ascii=False)[:120]
            _step(agent, f"调用工具 {name}（{args_brief}）")
            status = "ok"
            if name in REGISTRY:
                # 同步工具（含 retrieve/embedding）放线程池，避免阻塞事件循环
                try:
                    result = await asyncio.to_thread(REGISTRY[name].call, args)
                except Exception as exc:  # noqa: BLE001 — 工具异常转为可读错误，不拖垮整轮
                    logger.exception("工具执行异常: %s", name)
                    result = json.dumps({"error": f"工具执行异常: {exc}"}, ensure_ascii=False)
                    status = "error"
                # 收集知识库命中（供终审 [n] 引用 + 前端 CitationCard）
                if name == "kb_search" and status == "ok":
                    try:
                        parsed = json.loads(result)
                        for item in parsed.get("items", []):
                            kb_hits.append({
                                "title": item.get("title", ""),
                                "category": item.get("category", ""),
                                "text": item.get("text", ""),
                            })
                    except (json.JSONDecodeError, TypeError):
                        pass
            else:
                result = json.dumps({"error": f"未知工具: {name}"}, ensure_ascii=False)
                status = "error"
            if status == "ok" and _tool_failed(result):
                status = "error"
            _step_result(name, _brief_result(result), status)
            if name == "save_sale" and status == "ok":
                try:
                    parsed_ss = json.loads(result)
                    tracker = _SAVE_SALE_TRACKER.get()
                    if tracker is not None and isinstance(parsed_ss, dict):
                        tracker.append(parsed_ss)
                except (json.JSONDecodeError, TypeError):
                    pass
            # 证据上限：save_sale 含 4 个方案、product_lookup 含多商品价格需完整保留供终审核对；
            # 其余工具 600 字足够；终审证据与终稿数字校验共用此字段，截断会造成误报无据数字
            evidence_limit = TOOL_RESULT_MAX_CHARS if name in ("save_sale", "product_lookup") else 600
            evidence.append({"tool": name, "args": args, "result": result[:evidence_limit]})
            # token 预算：超限截断并标注，防真实大库撑爆上下文
            content = (
                result
                if len(result) <= TOOL_RESULT_MAX_CHARS
                else result[:TOOL_RESULT_MAX_CHARS] + "\n…(结果过长已截断，需要可按条件精查)"
            )
            msgs.append({"role": "tool", "tool_call_id": tc.get("id", ""), "content": content})
    return "", evidence, kb_hits


def _specialist_result(
    state: AgentState,
    agent: str,
    text: str,
    new_evidence: list[dict],
    new_kb: list[dict],
    *,
    detail: str,
    is_reflection: bool,
) -> dict:
    """售前/售后共用收口：反思时合并前轮证据/知识库，写思考链与轮次。"""
    old_evidence = state.get("evidence", []) if is_reflection else []
    old_kb = state.get("kb_hits", []) if is_reflection else []
    evidence = [*old_evidence, *new_evidence]
    kb_hits = _merge_kb_hits(old_kb, new_kb)
    draft = text or (state.get("draft", "") if is_reflection else "")
    trace = _tool_trace(evidence if is_reflection else new_evidence)
    if new_evidence:
        detail = f"{detail} · 调用 {len(new_evidence)} 次工具：{', '.join(e['tool'] for e in new_evidence)}"
    chain_entry = _thought(agent, _user_text_of(state), trace, detail)
    chain_entry["reflection_round"] = state.get("reflection_round", 0)
    return {
        "draft": draft,
        "evidence": evidence,
        "kb_hits": kb_hits,
        "review_pending": False,
        "review_feedback": "",
        "thought_chain": [*state.get("thought_chain", []), chain_entry],
    }


async def presales_node(state: AgentState) -> dict:
    user_text = _user_text_of(state)
    feedback = state.get("review_feedback") or ""
    round_no = state.get("reflection_round", 0)
    if not feedback:
        reason = _presales_handoff_reason(user_text)
        if reason:
            _step("presales", f"识别到售后需求，handoff → aftersales：{reason}")
            handoff = {"from": "presales", "to": "aftersales", "reason": reason}
            return {
                "handoff": handoff,
                "review_pending": False,
                "review_feedback": "",
                "thought_chain": [
                    *state.get("thought_chain", []),
                    _handoff_thought("presales", "aftersales", user_text, reason),
                ],
            }
    detail = "进入售前专家" if not feedback else f"终审反思第 {round_no} 轮：带缺陷反馈重跑售前专家"
    _step("presales", detail)
    text, new_evidence, new_kb = await _run_react(
        state["messages"], PRESALES_TOOLS, PRESALES_SYSTEM,
        agent="presales", feedback=feedback,
    )
    return _specialist_result(
        state, "presales", text, new_evidence, new_kb,
        detail=detail, is_reflection=bool(feedback),
    )


async def aftersales_node(state: AgentState) -> dict:
    feedback = state.get("review_feedback") or ""
    round_no = state.get("reflection_round", 0)
    handoff = state.get("handoff") or {}
    detail = "进入售后专家" if not feedback else f"终审反思第 {round_no} 轮：带缺陷反馈重跑售后专家"
    if handoff.get("to") == "aftersales" and handoff.get("from") != "router":
        detail += f" · 接手 {handoff.get('from')}→aftersales handoff"
    user_text = _user_text_of(state)
    sid = save_sale_mod.CURRENT_SESSION_ID.get()
    system_prompt = AFTERSALES_SYSTEM
    pre_result: dict | None = None

    # 确定性挽单：明确退款/退货诉求 + 订单号 → 先生成方案卡（不依赖 LLM 是否想起调工具）
    trigger, order_id = _save_sale_trigger(user_text)
    existing_card = state.get("save_sale") or {}
    if trigger and order_id and existing_card.get("status") != "rejected":
        pre = await asyncio.to_thread(
            save_sale_mod.create_offers, order_id, sid, "客户提出退款/退货",
        )
        pending = [o for o in (pre.get("offers") or []) if o.get("status") == "pending"]
        if pre.get("ok") and pending and not pre.get("rejected_before") and not pre.get("already_accepted"):
            pre_result = pre
            detail += f" · Save-the-Sale 生成 {len(pending)} 个挽单方案"
            system_prompt = AFTERSALES_SYSTEM + _save_sale_note(pre)
            tracker = _SAVE_SALE_TRACKER.get()
            if tracker is not None:
                tracker.append(pre)
    _step("aftersales", detail)
    if pre_result is not None:
        pending_count = len([o for o in (pre_result.get("offers") or []) if o.get("status") == "pending"])
        _step_result(
            "save_sale",
            f"order_id={pre_result.get('order_id', '')}, offers={pending_count}, status=pending",
            "ok",
        )
    text, new_evidence, new_kb = await _run_react(
        state["messages"], AFTERSALES_TOOLS, system_prompt,
        agent="aftersales", feedback=feedback,
    )
    if pre_result is not None and not any(e.get("tool") == "save_sale" for e in new_evidence):
        new_evidence.insert(0, {
            "tool": "save_sale",
            "args": {"action": "create", "order_id": pre_result.get("order_id", "")},
            "result": json.dumps(pre_result, ensure_ascii=False)[:2000],
        })
    result = _specialist_result(
        state, "aftersales", text, new_evidence, new_kb,
        detail=detail, is_reflection=bool(feedback),
    )
    tracker = _SAVE_SALE_TRACKER.get() or []
    if tracker:
        card_order = next((t.get("order_id") for t in reversed(tracker) if t.get("order_id")), None)
        card = await asyncio.to_thread(
            save_sale_mod.latest_card, session_id=sid, order_id=card_order,
        )
        if card is not None:
            result["save_sale"] = card
    if state.get("intent") == "presales":
        # presales→aftersales 真交接后，本轮最终意图归售后（router 信息保留原始分类）
        result["intent"] = "aftersales"
    return result


async def escalation_node(state: AgentState) -> dict:
    """投诉 → 生成结构化工单 → 持久化 transfer_tickets（坐席工作台队列）。"""
    _step("escalation", "进入投诉升级专家，生成结构化工单")
    parsed = await chat_json(
        [{"role": "system", "content": ESCALATION_PROMPT}, *state["messages"]],
        temperature=0.2,
    )
    ticket_id = f"TK-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    ticket = {
        "ticket_id": ticket_id,
        "timestamp": datetime.now().isoformat(),
        "ticket_summary": parsed.get("ticket_summary", "客户投诉"),
        "issue_category": parsed.get("issue_category", "投诉"),
        "detail": parsed.get("detail", ""),
        "urgency": parsed.get("urgency", "medium"),
        "suggested_action": parsed.get("suggested_action", ""),
    }

    # 规则命中信息在 router 的 escalation_check thought 里；无则视为模型判定
    rule_id, rule_name, rule_reason = "MODEL_ESCALATION", "模型判定升级", ""
    for step in state.get("thought_chain") or []:
        if isinstance(step, dict) and step.get("agent") == "escalation_check":
            rule_id = str(step.get("rule_id") or rule_id)
            rule_name = str(step.get("rule_name") or rule_name)
            rule_reason = str(step.get("reason") or "")
            break

    try:
        res = await asyncio.to_thread(
            tickets_mod.create_ticket,
            ticket_id,
            session_id=tickets_mod.CURRENT_SESSION_ID.get(),
            rule_id=rule_id,
            rule_name=rule_name,
            reason=rule_reason or str(ticket.get("detail") or "")[:200],
            category=str(ticket.get("issue_category") or "投诉")[:40],
            urgency=str(ticket.get("urgency") or "medium")[:16],
            summary=str(ticket.get("ticket_summary") or "")[:500],
        )
        if res.get("ok") and res.get("ticket"):
            persisted = res["ticket"]
            ticket["state"] = persisted.get("state")
            ticket["session_id"] = persisted.get("session_id")
            ticket["rule_id"] = persisted.get("rule_id", rule_id)
            if res.get("reused"):
                ticket["ticket_id"] = persisted.get("ticket_id", ticket_id)
    except Exception:  # noqa: BLE001 — 落库失败不阻断对话，工单仍在 done 里展示
        logger.exception("转人工工单落库失败 ticket_id=%s", ticket_id)
        ticket["state"] = "pending"
        ticket["persist_error"] = True

    return {
        "escalation_ticket": ticket,
        "transfer_ticket": ticket,
        "thought_chain": [*state.get("thought_chain", []), _thought(
            "escalation",
            _user_text_of(state),
            f"已生成工单 {ticket['ticket_id']}",
            f"类别:{ticket['issue_category']} 紧急度:{ticket['urgency']}"
            + (f" · 规则:{rule_id}" if rule_id != "MODEL_ESCALATION" else ""),
        )],
    }


async def review_node(state: AgentState) -> dict:
    """终审：证据一致性硬校验 + 引用强制 + 1 轮反思回退 + LLM token 流式输出。

    硬保证（不靠 LLM 自觉）：
    - 无工具证据 + 无知识库命中 → 追问放行或强制拒答（不走反思）
    - 有知识库命中但终稿缺 [n] → 强制补引用重写 1 次；仍缺则反思 1 轮；再缺则降级
    - 终稿出现证据外的金额/订单号 → 反思 1 轮；仍有则确定性剔除/改写
    - 输出手机号统一脱敏
    """
    chain = list(state.get("thought_chain", []))
    round_no = state.get("reflection_round", 0)
    user_text = _user_text_of(state)
    _step("review", "进入终审校验" + (f"（反思第 {round_no} 轮）" if round_no else ""))

    ticket = state.get("escalation_ticket")
    if ticket:
        msgs = [
            {"role": "system", "content": "你是客服终审员。客户问题已升级为工单并转交人工客服。用温和、专业的语气告知客户已受理，并给出工单号。直接输出回复，不要前缀。"},
            {"role": "user", "content": f"工单号:{ticket['ticket_id']} 问题类别:{ticket['issue_category']} 紧急度:{ticket['urgency']} 客户原话:{user_text}"},
        ]
        final, chunks = await stream_text(msgs, temperature=0.2)
        if not final:
            final = "您的问题已受理，我们会尽快处理。"
            chunks = None
        final = _emit_final_deltas(final, chunks)
        return {
            "final": final,
            "review_pending": False,
            "thought_chain": [*chain, _thought("review", "", "", "工单已受理 · 已转人工")],
        }

    evidence = state.get("evidence", [])
    kb_hits = state.get("kb_hits", [])

    # 硬校验①：没调工具时，只放行「追问式」回复（缺订单号就问，不许编事实）
    if not evidence and not kb_hits:
        draft = (state.get("draft") or "").strip()
        _ASK_MARKERS = ("？", "?", "请提供", "请问", "麻烦", "需要您", "请告诉", "方便", "请先")
        is_clarify = bool(draft) and any(k in draft for k in _ASK_MARKERS)
        if is_clarify:
            # 追问不含事实断言，无需终审过滤，直接采用
            final = _emit_final_deltas(draft)
            return {
                "final": final,
                "review_pending": False,
                "thought_chain": [*chain, _thought("review", "", "", "追问放行（无工具）")],
            }
        # 无证据又不是追问 → 它在凭模型知识编造，强制拒答
        final = "抱歉，这个问题我暂时没有查到确切信息，建议您联系人工客服进一步确认。"
        final = _emit_final_deltas(final)
        return {
            "final": final,
            "review_pending": False,
            "thought_chain": [*chain, _thought("review", "", "", "拒答（无证据）")],
        }

    draft = state.get("draft", "")
    evidence_block = "\n".join(
        f"- [{e['tool']}] {e['result']}" for e in evidence
    ) or "（无工具证据）"
    kb_block = ""
    if kb_hits:
        lines = []
        for i, h in enumerate(kb_hits, 1):
            lines.append(f"[{i}] {h.get('title','')}（{h.get('category','')}）：{h.get('text','')}")
        kb_block = "\n\n知识库证据（回答时用 [n] 角标引用）：\n" + "\n".join(lines)

    review_msgs = [
        {"role": "system", "content": REVIEW_SYSTEM},
        {"role": "user", "content": f"客服草稿：\n{draft}\n\n工具证据：\n{evidence_block}{kb_block}"},
    ]
    final, chunks = await stream_text(review_msgs, temperature=0.2)
    if not final:
        final = draft or "抱歉，我暂时无法回答，请稍后再试。"
        chunks = None

    # 硬校验②：有知识库命中但终稿缺 [n] → 一次强制补引用重写
    citation_rewrite_done = bool(state.get("citation_rewrite_done"))
    if kb_hits and not guard.has_citation(final) and not citation_rewrite_done:
        logger.warning("终审缺 [n] 引用，触发强制补引用重写（kb_hits=%d）", len(kb_hits))
        rewrite_msgs = [
            {
                "role": "system",
                "content": (
                    f"{REVIEW_SYSTEM}\n"
                    "6. 上一版答案缺少 [n] 角标引用。回答中涉及知识库内容必须在相关句末补上 [n]，"
                    "且只能引用给定知识库编号，不得编造来源。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"客服草稿：\n{draft}\n\n工具证据：\n{evidence_block}{kb_block}\n\n"
                    f"上一版答案（缺少 [n] 引用）：\n{final}\n\n请重写最终回复，补全 [n] 角标。"
                ),
            },
        ]
        rewritten, rewrite_chunks = await stream_text(rewrite_msgs, temperature=0.2)
        citation_rewrite_done = True
        if rewritten:
            final, chunks = rewritten, rewrite_chunks
        else:
            chunks = None

    citation_missing = bool(kb_hits) and not guard.has_citation(final)
    issues = guard.detect_unsupported_refs(final, evidence, kb_hits, user_text)
    intent = state.get("intent", "")

    # 硬校验③：缺陷（缺引用/无据金额单号）且未反思过 → 带缺陷反馈回退 specialist 重跑 1 轮
    if (citation_missing or issues) and round_no < 1 and intent in ("presales", "aftersales"):
        feedback_parts: list[str] = []
        if citation_missing:
            feedback_parts.append(
                f"提供了 {len(kb_hits)} 条知识库证据但答案缺少 [n] 引用角标，请重新检索知识库并在相关句末标注 [n]"
            )
        if issues:
            desc = "、".join(
                ("订单号 " + item["value"]) if item["kind"] == "order" else ("金额 " + item["value"])
                for item in issues[:5]
            )
            feedback_parts.append(
                f"终稿出现证据中不存在的金额/订单号：{desc}，请基于工具证据重新核对，不得保留无据数字"
            )
        feedback = "；".join(feedback_parts)
        next_round = round_no + 1
        _step("review", f"终审未通过，触发反思第 {next_round} 轮：{feedback}")
        logger.warning("终审未通过，触发反思第 %d 轮: %s", next_round, feedback)
        reflect_entry = _thought("review", "", "", f"反思第 {next_round} 轮回退 specialist：{feedback}")
        reflect_entry["status"] = "reflection"
        reflect_entry["reflection_round"] = next_round
        return {
            "final": "",
            "review_pending": True,
            "reflection_round": next_round,
            "review_feedback": feedback,
            "citation_rewrite_done": citation_rewrite_done,
            "thought_chain": [*chain, reflect_entry],
        }

    # 反思耗尽/不适用：确定性收口（降级 / 剔除改写）+ 输出 guard
    degrade_note = ""
    if citation_missing:
        logger.warning("终审缺 [n] 引用且无法继续重写（round=%d），降级为核对提示", round_no)
        final = "基于已有信息，我暂时无法提供带引用来源的确切结论，建议核对订单详情或联系人工客服进一步确认。"
        chunks = None
        degrade_note = "缺引用降级"
    if issues:
        final, fixed = guard.sanitize_unsupported_refs(final, evidence, kb_hits, user_text)
        chunks = None
        if fixed:
            logger.warning("终审剔除/改写无据金额或订单号 %d 处", len(fixed))
            degrade_note = f"{degrade_note} 无据数字已改写".strip()

    final = _emit_final_deltas(final, chunks)
    verdict = f"通过 · 证据 {len(evidence)} 条 · 引用 {len(kb_hits)} 条"
    if round_no:
        verdict += f" · 反思 {round_no} 轮"
    if degrade_note:
        verdict += f" · {degrade_note}"
    entry = _thought("review", "", "", verdict)
    entry["reflection_round"] = round_no
    return {
        "final": final,
        "review_pending": False,
        "thought_chain": [*chain, entry],
    }


# ── 路由条件 ─────────────────────────────────────────

def _route(state: AgentState) -> str:
    if state.get("save_sale_confirmed"):
        return END
    return state.get("intent", "clarify")


def _presales_route(state: AgentState) -> str:
    handoff = state.get("handoff") or {}
    if handoff.get("from") == "presales" and handoff.get("to") == "aftersales":
        return "aftersales"
    return "review"


def _review_route(state: AgentState) -> str:
    if state.get("review_pending") and state.get("reflection_round", 0) <= 1:
        intent = state.get("intent", "")
        if intent in ("presales", "aftersales"):
            return intent
    return END


# ── 构建 ─────────────────────────────────────────────

class _AsyncSqliteCheckpointer(SqliteSaver):
    """SqliteSaver 的异步适配层。

    官方 SqliteSaver 的 async 方法直接 NotImplementedError（要求改用 AsyncSqliteSaver），
    而 AsyncSqliteSaver 构造需要运行中的事件循环、无法在模块级同步创建。
    这里把 async 方法经 asyncio.to_thread 代理到同步实现——既能落盘，又不阻塞事件循环。
    """

    async def aget(self, *args, **kwargs):
        return await asyncio.to_thread(super().get, *args, **kwargs)

    async def aget_tuple(self, *args, **kwargs):
        return await asyncio.to_thread(super().get_tuple, *args, **kwargs)

    async def alist(self, *args, **kwargs):
        return await asyncio.to_thread(super().list, *args, **kwargs)

    async def aput(self, *args, **kwargs):
        return await asyncio.to_thread(super().put, *args, **kwargs)

    async def aput_writes(self, *args, **kwargs):
        return await asyncio.to_thread(super().put_writes, *args, **kwargs)


def build_graph():
    builder = StateGraph(AgentState)
    builder.add_node("router", intent_router)
    builder.add_node("clarify", clarify_node)
    builder.add_node("presales", presales_node)
    builder.add_node("aftersales", aftersales_node)
    builder.add_node("escalation", escalation_node)
    builder.add_node("review", review_node)

    builder.add_edge(START, "router")
    builder.add_conditional_edges("router", _route, {
        "clarify": "clarify",
        "presales": "presales",
        "aftersales": "aftersales",
        "escalation": "escalation",
        END: END,
    })
    # 售前 → 售后真 handoff 边（条件边：handoff 状态为 presales→aftersales 时走这条）
    builder.add_conditional_edges("presales", _presales_route, {
        "aftersales": "aftersales",
        "review": "review",
    })
    builder.add_edge("aftersales", "review")
    builder.add_edge("escalation", "review")
    builder.add_edge("clarify", END)
    # 终审反思回退（最多 1 轮）：review → specialist → review
    builder.add_conditional_edges("review", _review_route, {
        "presales": "presales",
        "aftersales": "aftersales",
        END: END,
    })
    # SqliteSaver 持久化：状态落盘，重启不丢（async 方法经 _AsyncSqliteCheckpointer 适配）
    _CHECKPOINT_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_CHECKPOINT_DB), check_same_thread=False)
    return builder.compile(checkpointer=_AsyncSqliteCheckpointer(conn))


_graph = build_graph()


# ── 对外入口 ─────────────────────────────────────────

def _prepare_input(history: list[Any], user_text: str) -> tuple[list[Any], str, str]:
    """输入 guard：清洗历史与当前消息；返回 (history, clean_user_text, guard_note)。"""
    clean_history, _ = guard.sanitize_history(history)
    res = guard.sanitize_input(user_text)
    if res["injection"]:
        note = "已剥离疑似提示词注入指令"
        if res["blocked"]:
            return clean_history, "", note
        return clean_history, res["cleaned"], note
    return clean_history, user_text, ""


def _blocked_result(user_text: str) -> dict:
    chain = [
        _thought("router", user_text, "", "输入安全 guard 拦截 · 疑似提示词注入"),
        _thought("review", "", "", "拒答（输入注入）"),
    ]
    return {
        "final": guard.BLOCKED_REPLY,
        "thought_chain": chain,
        "kb_hits": [],
        "router": {"intent": "clarify", "confidence": 0.0, "sentiment": None},
        "save_sale": None,
        "transfer_ticket": None,
    }


async def _invoke_graph(
    history: list[Any],
    user_text: str,
    thread_id: str,
    guard_note: str = "",
) -> dict:
    """跑图并返回统一结果；history 为空时从 Checkpointer 取同 thread 历史（跨轮上下文）。"""
    config = {"configurable": {"thread_id": thread_id}}
    prior: list[dict] = []
    if not history:
        try:
            # langgraph 0.2.8 的 aget_state 在无 checkpoint 时会解引用 None；
            # 先确认存在已保存检查点，再读取上一轮 messages。
            saved = await _graph.checkpointer.aget_tuple(config) if _graph.checkpointer else None
            if saved is not None:
                snapshot = await _graph.aget_state(config)
                values = snapshot.values if snapshot else {}
                prior = list((values or {}).get("messages") or [])
        except Exception:  # noqa: BLE001 — Checkpoint 读取失败降级为无历史，不阻断对话
            logger.exception("读取 Checkpointer 历史失败，按无历史继续")
    messages = (
        [*history, {"role": "user", "content": user_text}]
        if history
        else [*prior, {"role": "user", "content": user_text}]
    )
    initial: dict[str, Any] = {"messages": messages}
    if guard_note:
        initial["guard_note"] = guard_note
    session_token = save_sale_mod.CURRENT_SESSION_ID.set(thread_id)
    ticket_session_token = tickets_mod.CURRENT_SESSION_ID.set(thread_id)
    tracker: list[dict] = []
    tracker_token = _SAVE_SALE_TRACKER.set(tracker)
    try:
        result = await _graph.ainvoke(initial, config=config)
        save_sale_card = result.get("save_sale")
        if save_sale_card is None and tracker:
            card_order = next(
                (t.get("order_id") for t in reversed(tracker) if t.get("order_id")), None
            )
            save_sale_card = await asyncio.to_thread(
                save_sale_mod.latest_card, session_id=thread_id, order_id=card_order,
            )
        return {
            "final": result.get("final", ""),
            "thought_chain": result.get("thought_chain", []),
            "kb_hits": result.get("kb_hits", []),
            "router": {
                "intent": result.get("intent", ""),
                "confidence": result.get("confidence", 0.0),
                "sentiment": result.get("router_sentiment"),
            },
            "reflection_round": result.get("reflection_round", 0),
            "save_sale": save_sale_card,
            "transfer_ticket": result.get("transfer_ticket"),
        }
    finally:
        save_sale_mod.CURRENT_SESSION_ID.reset(session_token)
        tickets_mod.CURRENT_SESSION_ID.reset(ticket_session_token)
        _SAVE_SALE_TRACKER.reset(tracker_token)


def _done_event(result: dict) -> dict:
    thought_chain = result.get("thought_chain", [])
    return {
        "type": "done",
        "citations": [],
        "thought_chain": thought_chain,
        "thoughtChain": thought_chain,
        "kb_hits": result.get("kb_hits", []),
        "router": result.get("router", {}),
        "final": result.get("final", ""),
        "save_sale": result.get("save_sale"),
        "transfer_ticket": result.get("transfer_ticket"),
    }


async def run_customer_agent(history: list[dict], user_text: str, thread_id: str = "default") -> dict:
    """对外入口（非流式）：跑图，返回 {final, thought_chain, kb_hits, router}。

    thread_id 用于 Checkpointer 多轮状态持久化（记忆系统基础）。
    router 携带意图+情绪，前端 chip 与实际路由同源，杜绝标签打架。
    """
    clean_history, clean_text, note = _prepare_input(history, user_text)
    if not clean_text:
        return _blocked_result(user_text)
    return await _invoke_graph(clean_history, clean_text, thread_id, note)


async def run_customer_agent_stream(
    history: list[dict],
    user_text: str,
    thread_id: str = "default",
) -> AsyncIterator[dict]:
    """流式入口：实时 yield step/step_result/delta/done 事件（供 main.py SSE 透传）。

    图节点内 _emit 写入 asyncio.Queue，本生成器同时消费队列与等待图任务完成，
    因此工具/节点进度在响应过程中即可到达前端。
    """
    clean_history, clean_text, note = _prepare_input(history, user_text)
    if not clean_text:
        result = _blocked_result(user_text)
        yield {
            "type": "step",
            "agent": "router",
            "detail": "输入安全 guard 拦截：疑似提示词注入",
            "tool": "router",
            "args": {"detail": "输入安全 guard 拦截"},
        }
        yield {
            "type": "step",
            "agent": "review",
            "detail": "拒答（输入注入）",
            "tool": "review",
            "args": {"detail": "拒答（输入注入）"},
        }
        final = guard.mask_phone(result["final"])
        result["final"] = final
        yield _delta_event(final)
        yield _done_event(result)
        return

    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    def _put(event: dict) -> None:
        queue.put_nowait(event)

    async def _runner() -> dict:
        try:
            return await _invoke_graph(clean_history, clean_text, thread_id, note)
        finally:
            queue.put_nowait(None)

    token = _EMITTER.set(_put)
    task = asyncio.create_task(_runner())
    try:
        while True:
            event = await queue.get()
            if event is None:
                break
            yield event
        result = await task
    finally:
        _EMITTER.reset(token)
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    yield _done_event(result)
