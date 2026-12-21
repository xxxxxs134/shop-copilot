# -*- coding: utf-8 -*-
"""Agent 草拟通知文案 —— 规则决定是否打扰，这里只决定说什么。

契约：
- `generate(case)` 永不抛穿调用方：LLM 缺失 / 超时 / 报错一律降级模板文案。
- LLM 调用硬超时 `DRAFT_TIMEOUT_SECONDS`（远低于 30s 上限），不阻塞 worker。
- `template_draft(case)` 是纯函数，自测与离线演示直接用。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Awaitable, Callable

from dotenv import load_dotenv

# 独立进程（python -m backend.app.proactive.worker）也要读到 backend/.env 的密钥；
# agent.llm 在 import 时读取环境变量，所以必须先 load_dotenv 再 import。
load_dotenv(Path(__file__).resolve().parents[2] / ".env")

from ..agent import llm  # noqa: E402  (顺序依赖上面的 load_dotenv)

logger = logging.getLogger("shop-copilot.proactive.draft")

DRAFT_TIMEOUT_SECONDS = 20.0
MAX_DRAFT_CHARS = 220

EVENT_TITLES = {
    "logistics_delay": "物流延迟",
    "refund_failed": "退款失败",
}

_NEXT_STEP_HINTS = (
    ("账户", "核对收款账户信息后重新提交退款"),
    ("银行卡", "核对收款账户信息后重新提交退款"),
    ("卡号", "核对收款账户信息后重新提交退款"),
    ("超时", "重新发起退款申请（原申请已超时关闭）"),
    ("过期", "重新发起退款申请（原申请已超时关闭）"),
    ("库存", "确认商品退回入库后重新发起退款"),
    ("风控", "联系人工客服完成身份核验后继续退款"),
)


def _payload(case: dict) -> dict:
    raw = case.get("payload_json")
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _format_eta(value: Any) -> str:
    from .rules import format_ts, parse_ts

    return format_ts(parse_ts(value))


def next_step_for(reason: str) -> str:
    """按失败原因给可执行的下一步（模板与 LLM 提示共用）。"""
    for keyword, step in _NEXT_STEP_HINTS:
        if keyword in reason:
            return step
    return "如需继续处理，直接回复「继续处理」，我帮您转人工核实"


def _logistics_template(payload: dict) -> str:
    order_id = str(payload.get("order_id") or "您的订单")
    return (
        f"📦 物流延迟提醒：{order_id} 的预计送达时间调整为 {_format_eta(payload.get('new_eta'))}"
        f"（原定 {_format_eta(payload.get('original_eta'))}），我们已为您优先安排转运。\n"
        "如需修改收货地址或拦截包裹，直接回复「改地址」或「拦截」，我马上为您处理。"
    )


def _refund_template(payload: dict) -> str:
    order_id = str(payload.get("order_id") or "您的订单")
    amount = payload.get("amount")
    amount_text = f"（¥{amount}）" if amount not in (None, "") else ""
    reason = str(payload.get("reason") or "支付渠道返回失败").strip()
    return (
        f"💳 退款进度提醒：{order_id} 的退款{amount_text}暂未成功，原因是：{reason}。\n"
        f"下一步建议：{next_step_for(reason)}。"
    )


def template_draft(case: dict) -> str:
    """离线降级文案（纯函数，无网络、无随机）。"""
    event_type = str(case.get("event_type") or "")
    payload = _payload(case)
    if event_type == "logistics_delay":
        return _logistics_template(payload)
    if event_type == "refund_failed":
        return _refund_template(payload)
    summary = str(case.get("reason") or "").strip() or "您有一项订单进度更新"
    return f"🔔 服务提醒：{summary}。如需帮助，直接在本对话回复，我马上为您处理。"


def _prompt(case: dict) -> list[dict]:
    event_type = str(case.get("event_type") or "")
    payload = _payload(case)
    facts = {
        "场景": EVENT_TITLES.get(event_type, event_type),
        "订单号": payload.get("order_id"),
        "原预计送达": _format_eta(payload.get("original_eta")) if event_type == "logistics_delay" else None,
        "新预计送达": _format_eta(payload.get("new_eta")) if event_type == "logistics_delay" else None,
        "退款金额": payload.get("amount") if event_type == "refund_failed" else None,
        "失败原因": payload.get("reason") if event_type == "refund_failed" else None,
        "建议下一步": next_step_for(str(payload.get("reason") or "")) if event_type == "refund_failed" else None,
        "可用自助入口": {
            "logistics_delay": "回复「改地址」修改收货地址 / 回复「拦截」拦截包裹",
            "refund_failed": "回复「继续处理」重新提交或转人工核实",
        }.get(event_type),
    }
    facts = {k: v for k, v in facts.items() if v not in (None, "")}
    return [
        {
            "role": "system",
            "content": (
                "你是电商平台的客服运营助手，负责写一条主动服务通知。"
                "要求：中文，80-140 字；先给结论（发生了什么）再给下一步（用户能做什么）；"
                "只使用给定事实，不得编造金额、时间、政策；不要用 Markdown 标题；"
                "不要提「系统检测到」「根据数据」这类内部口吻；语气克制、体贴。"
            ),
        },
        {
            "role": "user",
            "content": "请根据以下事实写通知：\n"
            + json.dumps(facts, ensure_ascii=False, indent=2),
        },
    ]


async def _llm_text(messages: list[dict]) -> str:
    return await llm.chat_text(messages, temperature=0.3)


async def generate(
    case: dict,
    *,
    use_llm: bool = True,
    llm_fn: Callable[[list[dict]], Awaitable[str]] | None = None,
) -> str:
    """生成通知文案；任何失败都返回模板文案，绝不抛异常。"""
    fallback = template_draft(case)
    if not use_llm:
        return fallback
    caller = llm_fn or _llm_text
    try:
        text = await asyncio.wait_for(caller(_prompt(case)), timeout=DRAFT_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.warning("草拟超时（%.0fs），降级模板文案", DRAFT_TIMEOUT_SECONDS)
        return fallback
    except Exception as exc:  # noqa: BLE001 — 草拟失败必须降级，不能让 worker 挂掉
        logger.warning("草拟失败，降级模板文案: %s", exc)
        return fallback
    text = (text or "").strip()
    if not text:
        return fallback
    if len(text) > MAX_DRAFT_CHARS:
        text = text[:MAX_DRAFT_CHARS].rstrip() + "…"
    return text


def generate_sync(case: dict, *, use_llm: bool = True) -> str:
    """同步入口（worker / CLI 用）；已存在事件循环时直接走模板，避免嵌套。"""
    if not use_llm:
        return template_draft(case)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(generate(case, use_llm=True))
    logger.warning("检测到运行中的事件循环，草拟降级模板文案")
    return template_draft(case)


def llm_configured() -> bool:
    return bool(os.getenv("DEEPSEEK_API_KEY", "").strip())
