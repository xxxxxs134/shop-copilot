# -*- coding: utf-8 -*-
"""主动服务 HTTP 接口（/v1/proactive/*）。

不改 main.py：主会话挂载
    from .api.routes_proactive import proactive_router
    app.include_router(proactive_router)

端点：
    POST /v1/proactive/events                  事件接入（幂等：同 dedupe_key 返回已有 case）
    GET  /v1/proactive/cases                   工单列表（含触达记录 contacts）
    POST /v1/proactive/cases/{id}/approve      高风险工单审批通过 → 写入会话
    POST /v1/proactive/cases/{id}/suppress     人工抑制

可选鉴权：环境变量 PROACTIVE_TOKEN 非空时要求请求头 X-Proactive-Token 一致；
缺省（本地演示）放行。
"""

from __future__ import annotations

import hmac
import json
import os
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ..errors import Problem, ProblemException, input_error, not_found
from ..proactive import models, rules, worker

proactive_router = APIRouter(prefix="/v1/proactive", tags=["proactive"])


class EventBody(BaseModel):
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    dedupe_key: str | None = None  # 可选显式去重键；缺省由 rules.dedupe_key 推导


class SuppressBody(BaseModel):
    reason: str = "人工抑制"


def _check_token(request: Request) -> None:
    expected = os.getenv("PROACTIVE_TOKEN", "").strip()
    if not expected:
        return
    got = request.headers.get("X-Proactive-Token", "")
    if not hmac.compare_digest(got, expected):
        raise ProblemException(
            Problem(
                title="未授权",
                status=401,
                detail="X-Proactive-Token 校验失败",
                code="UNAUTHORIZED",
                retryable=False,
            )
        )


def _enrich(case: dict | None, *, with_contacts: bool = True) -> dict | None:
    """把 payload_json 解析为 payload，并按需附带 contact_log。"""
    if case is None:
        return None
    out = dict(case)
    try:
        out["payload"] = json.loads(out.pop("payload_json", None) or "{}")
    except (TypeError, ValueError):
        out["payload"] = {}
    if with_contacts:
        out["contacts"] = models.list_contacts(int(out["id"]))
    return out


@proactive_router.post("/events", summary="主动服务事件接入（幂等）")
async def post_event(body: EventBody, request: Request) -> dict:
    _check_token(request)
    event_type = body.event_type.strip()
    if event_type not in rules.KNOWN_EVENT_TYPES:
        raise input_error(
            f"event_type 必须是 {', '.join(rules.KNOWN_EVENT_TYPES)} 之一"
        )
    payload = dict(body.payload)
    if body.dedupe_key:
        payload["dedupe_key"] = body.dedupe_key.strip()

    result = worker.ingest_event(event_type, payload)
    return {
        "event_id": result.get("event_id"),
        "deduped": bool(result.get("deduped")),
        "risk": result.get("risk"),
        "skip_reason": result.get("skip_reason"),
        "case": _enrich(result.get("case")),
    }


@proactive_router.get("/cases", summary="主动服务工单列表")
async def list_cases(state: str | None = None, limit: int = 50) -> list[dict]:
    cases = models.list_cases(state=state, limit=max(1, min(limit, 200)))
    return [_enrich(c) for c in cases]  # type: ignore[misc]


@proactive_router.post("/cases/{case_id}/approve", summary="审批通过并触达")
async def approve_case(case_id: int) -> dict:
    try:
        case = worker.approve_case(case_id)
    except KeyError:
        raise not_found("主动服务工单不存在")
    except ValueError as exc:
        raise input_error(str(exc))
    return {"ok": True, "case": _enrich(case)}


@proactive_router.post("/cases/{case_id}/suppress", summary="人工抑制工单")
async def suppress_case(case_id: int, body: SuppressBody | None = None) -> dict:
    reason = (body.reason if body else None) or "人工抑制"
    try:
        case = worker.suppress_case(case_id, reason)
    except KeyError:
        raise not_found("主动服务工单不存在")
    except ValueError as exc:
        raise input_error(str(exc))
    return {"ok": True, "case": _enrich(case)}
