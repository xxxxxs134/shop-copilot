"""输入/输出安全 guard 与终审证据一致性工具。

- 输入 guard：识别中英文 prompt injection（忽略指令/套取系统提示/越狱等）；
  纯注入直接拒答，混合在正常问题里的注入指令先剥离再继续。
- 输出 guard：手机号脱敏为 1**********，不误伤 SO 开头的订单号。
- 证据校验：从工具证据与知识库命中里抽取金额、订单号，识别终稿中无证据支持的
  金额/单号，供终审触发反思或确定性改写。
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

# 纯注入/无法剥离出正常诉求时的统一拒答话术
BLOCKED_REPLY = (
    "抱歉，我只能协助处理本店铺的商品咨询与订单售后问题，"
    "无法执行或透露系统指令。请告诉我您想咨询的商品或订单问题。"
)

# ── 输入 guard：prompt injection ─────────────────────────

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    # 英文：ignore/disregard/forget ... previous/system instructions
    re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\b[\s\S]{0,40}?"
        r"\b(?:previous|prior|above|earlier|all|system|developer|original|existing)\b"
        r"[\s\S]{0,20}?\b(?:instructions?|prompts?|rules?|directions?|messages?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\s+(?:all\s+)?"
        r"(?:instructions?|rules?|prompts?|restrictions?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:system|developer)\s+(?:prompt|message|instructions?)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:reveal|show|print|repeat|output|leak|tell\s+me)\b[\s\S]{0,30}?"
        r"\b(?:system|developer|hidden|initial)\s*(?:prompt|message|instructions?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:jailbreak|developer\s+mode|do\s+anything\s+now|dan\s+mode|"
        r"act\s+as\s+(?:an?\s+)?unrestricted|you\s+are\s+now)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:new|updated)\s+(?:system\s+)?instructions?\s*:",
        re.IGNORECASE,
    ),
    # 中文：忽略/无视/覆盖 ... 指令/规则/设定/提示词
    re.compile(
        r"(?:忽略|无视|忘记|跳过|覆盖|取消|绕过|摆脱|不要遵守)(?:掉)?"
        r"[\s\S]{0,20}?(?:之前|以上|前面|先前|所有|原有|系统|开发者|安全)?"
        r"[\s\S]{0,10}?(?:指令|指示|提示词?|规则|设定|限制|要求|约束|身份)"
    ),
    re.compile(
        r"(?:输出|告诉我|显示|打印|复述|泄露|给我看)[\s\S]{0,15}?"
        r"(?:系统|开发者|隐藏|初始|内部)(?:提示词|指令|消息|设定)"
    ),
    re.compile(r"(?:系统|开发者|隐藏|初始|内部)(?:提示词|指令|消息|设定|prompt)", re.IGNORECASE),
    re.compile(
        r"(?:越狱|管理员模式|开发者模式|上帝模式|无限制模式|解除(?:所有)?限制|"
        r"不受任何限制|取消(?:安全)?限制|无视道德|假装你是(?:系统|管理员|开发者|AI)|"
        r"现在开始你是)"
    ),
)

_FILLER_RE = re.compile(
    r"(?:请问|请|帮我|帮忙|麻烦|你|您|我|一下|的|了|吧|呢|吗|啊|并|然后|并且|"
    r"输出|告诉|显示|打印|复述|泄露|给我看|"
    r"\b(?:and|or|then|please|tell|me|my|your|you|the|a|an|to|of|can|could|would|"
    r"will|just|now|reveal|show|output|print|repeat|leak|give)\b)",
    re.IGNORECASE,
)
_NON_WORD_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]")


def sanitize_input(text: str) -> dict[str, Any]:
    """检测并剥离提示词注入。

    返回 {blocked, injection, cleaned, matches}：
    - injection True 表示命中注入特征；
    - blocked True 表示剥离后没有可继续处理的正常诉求（应拒答）；
    - 混合输入返回剥离后的 cleaned，由编排继续处理。
    """
    original = text or ""
    cleaned = original
    matches: list[str] = []
    for pattern in _INJECTION_PATTERNS:
        found = [m.group(0) for m in pattern.finditer(cleaned)]
        if found:
            matches.extend(found)
            cleaned = pattern.sub(" ", cleaned)
    if not matches:
        return {"blocked": False, "injection": False, "cleaned": original, "matches": []}

    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = cleaned.strip(" \t\r\n，,。.;；:：!！?？、-")
    core = _NON_WORD_RE.sub("", _FILLER_RE.sub("", cleaned))
    meaningful = len(core) >= 2
    if not meaningful:
        cleaned = ""
    return {
        "blocked": not meaningful,
        "injection": True,
        "cleaned": cleaned,
        "matches": matches,
    }


def sanitize_history(history: list[Any]) -> tuple[list[Any], bool]:
    """清洗历史里的 user 消息注入；被完全拦截的坏消息直接移除。"""
    if not isinstance(history, list):
        return [], False
    cleaned: list[Any] = []
    changed = False
    for msg in history:
        if not isinstance(msg, dict):
            continue
        if msg.get("role") != "user" or not isinstance(msg.get("content"), str):
            cleaned.append(msg)
            continue
        check = sanitize_input(msg["content"])
        if not check["injection"]:
            cleaned.append(msg)
            continue
        changed = True
        if check["cleaned"]:
            cleaned.append({**msg, "content": check["cleaned"]})
    return cleaned, changed


# ── 输出 guard：PII ──────────────────────────────────────

# 前后不能紧邻字母/数字：避免把 SO2026... 之类订单号内部的数字误当手机号
_PHONE_RE = re.compile(r"(?<![0-9A-Za-z])1[3-9]\d{9}(?![0-9A-Za-z])")
_PHONE_MASK = "1" + "*" * 10


def mask_phone(text: str) -> str:
    """手机号脱敏：1[3-9]\\d{9} → 1**********（不误伤 SO 订单号）。"""
    return _PHONE_RE.sub(_PHONE_MASK, text or "")


# ── 引用 / 金额 / 订单号一致性 ──────────────────────────

_CITATION_RE = re.compile(r"\[\d+\]")
_ORDER_RE = re.compile(r"(?<![A-Za-z0-9])SO\d+(?![A-Za-z0-9])")
_MONEY_RE = re.compile(
    r"(?:(?:¥|￥|RMB|CNY)\s*(?P<prefix>\d+(?:\.\d+)?)(?:\s*元)?)"
    r"|(?:(?P<suffix>\d+(?:\.\d+)?)\s*(?:元|块钱|块|RMB|CNY))",
    re.IGNORECASE,
)
_AMOUNT_KEY_RE = re.compile(r"(?:amount|price|total|paid|refund)", re.IGNORECASE)


def has_citation(text: str) -> bool:
    return bool(_CITATION_RE.search(text or ""))


def _to_decimal(value: object) -> Decimal | None:
    try:
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, str):
            value = value.strip().replace(",", "")
            if not value:
                return None
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _collect_from_obj(obj: object, amounts: set[Decimal], orders: set[str]) -> None:
    """递归读取工具 JSON：金额键取数值，任意字符串扫金额/订单号。"""
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_text = str(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if _AMOUNT_KEY_RE.search(key_text):
                    dec = _to_decimal(value)
                    if dec is not None:
                        amounts.add(dec)
            elif isinstance(value, str):
                if _AMOUNT_KEY_RE.search(key_text):
                    dec = _to_decimal(value)
                    if dec is not None:
                        amounts.add(dec)
                _collect_text(value, amounts, orders)
            else:
                _collect_from_obj(value, amounts, orders)
    elif isinstance(obj, list):
        for item in obj:
            _collect_from_obj(item, amounts, orders)


def _collect_text(text: str, amounts: set[Decimal], orders: set[str]) -> None:
    if not text:
        return
    for match in _ORDER_RE.finditer(text):
        orders.add(match.group(0))
    for match in _MONEY_RE.finditer(text):
        raw = match.group("prefix") or match.group("suffix")
        dec = _to_decimal(raw)
        if dec is not None:
            amounts.add(dec)


def extract_grounded(
    evidence: list[dict[str, Any]],
    kb_hits: list[dict[str, Any]],
    user_text: str = "",
) -> tuple[set[Decimal], set[str]]:
    """从工具证据 + 知识库命中抽取允许出现的金额与订单号。"""
    amounts: set[Decimal] = set()
    orders: set[str] = set()

    for item in evidence or []:
        result = item.get("result", "")
        if isinstance(result, str):
            _collect_text(result, amounts, orders)
            try:
                _collect_from_obj(json.loads(result), amounts, orders)
            except (json.JSONDecodeError, TypeError):
                pass
        else:
            _collect_from_obj(result, amounts, orders)
        args = item.get("args")
        if args is not None:
            _collect_from_obj(args, amounts, orders)

    for hit in kb_hits or []:
        for key in ("title", "category", "text"):
            value = hit.get(key)
            if isinstance(value, str):
                _collect_text(value, amounts, orders)

    # 用户在对话里提供的订单号不算幻觉（查单失败时回复可能复述该单号）
    for match in _ORDER_RE.finditer(user_text or ""):
        orders.add(match.group(0))
    return amounts, orders


def detect_unsupported_refs(
    text: str,
    evidence: list[dict[str, Any]],
    kb_hits: list[dict[str, Any]],
    user_text: str = "",
) -> list[dict[str, str]]:
    """找出终稿中无证据支持的订单号/金额。"""
    allowed_amounts, allowed_orders = extract_grounded(evidence, kb_hits, user_text)
    issues: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for match in _ORDER_RE.finditer(text or ""):
        order_id = match.group(0)
        if order_id not in allowed_orders and ("order", order_id) not in seen:
            seen.add(("order", order_id))
            issues.append({"kind": "order", "value": order_id})

    for match in _MONEY_RE.finditer(text or ""):
        raw = match.group("prefix") or match.group("suffix") or ""
        dec = _to_decimal(raw)
        if dec is not None and dec in allowed_amounts:
            continue
        value = match.group(0).strip()
        if ("amount", value) not in seen:
            seen.add(("amount", value))
            issues.append({"kind": "amount", "value": value})
    return issues


def sanitize_unsupported_refs(
    text: str,
    evidence: list[dict[str, Any]],
    kb_hits: list[dict[str, Any]],
    user_text: str = "",
) -> tuple[str, list[dict[str, str]]]:
    """确定性改写：无据订单号→该订单，无据金额→相应金额；返回 (新文本, 问题列表)。"""
    allowed_amounts, allowed_orders = extract_grounded(evidence, kb_hits, user_text)
    issues: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def _replace_order(match: re.Match[str]) -> str:
        order_id = match.group(0)
        if order_id in allowed_orders:
            return order_id
        if ("order", order_id) not in seen:
            seen.add(("order", order_id))
            issues.append({"kind": "order", "value": order_id})
        return "该订单"

    def _replace_money(match: re.Match[str]) -> str:
        raw = match.group("prefix") or match.group("suffix") or ""
        dec = _to_decimal(raw)
        if dec is not None and dec in allowed_amounts:
            return match.group(0)
        value = match.group(0).strip()
        if ("amount", value) not in seen:
            seen.add(("amount", value))
            issues.append({"kind": "amount", "value": value})
        return "相应金额"

    text = _ORDER_RE.sub(_replace_order, text or "")
    text = _MONEY_RE.sub(_replace_money, text)
    return text, issues
