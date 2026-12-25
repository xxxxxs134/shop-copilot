# -*- coding: utf-8 -*-
"""转人工工单 HTTP 接口（/v1/tickets/*）— 坐席工作台后端。

主会话挂载：
    from .api.routes_tickets import tickets_router
    app.include_router(tickets_router)

端点：
    GET  /v1/tickets?state=&session_id=&limit=   队列列表（pending 优先排序）
    GET  /v1/tickets/stats                       队列统计（看板可复用）
    GET  /v1/tickets/{ticket_id}                 单据详情
    POST /v1/tickets/{ticket_id}/claim           领取（pending → claimed）
    POST /v1/tickets/{ticket_id}/resolve         结单（必须带 note）
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..agent import tickets as tickets_mod

logger = logging.getLogger("shop-copilot.api.tickets")

tickets_router = APIRouter(prefix="/v1/tickets", tags=["tickets"])


class ResolveBody(BaseModel):
    note: str = Field(min_length=1, max_length=500, description="处理备注（必填）")


class ClaimBody(BaseModel):
    agent: str = Field(default="坐席A", max_length=40)


def _fail(res: dict[str, Any]) -> HTTPException:
    msg = "; ".join(res.get("violations") or ["操作失败"])
    # 不存在 → 404；状态冲突 → 409；参数 → 400
    if "不存在" in msg:
        return HTTPException(status_code=404, detail=msg)
    if "已" in msg or "变化" in msg:
        return HTTPException(status_code=409, detail=msg)
    return HTTPException(status_code=400, detail=msg)


@tickets_router.get("", summary="工单队列列表")
def list_tickets(
    state: str | None = Query(None, description="pending|claimed|resolved"),
    session_id: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
) -> list[dict[str, Any]]:
    try:
        return tickets_mod.list_tickets(state=state, session_id=session_id, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("查询工单失败 state=%s", state)
        raise HTTPException(status_code=500, detail="查询工单失败") from exc


@tickets_router.get("/stats", summary="工单队列统计")
def ticket_stats() -> dict[str, Any]:
    try:
        return tickets_mod.stats()
    except Exception as exc:  # noqa: BLE001
        logger.exception("工单统计失败")
        raise HTTPException(status_code=500, detail="工单统计失败") from exc


@tickets_router.get("/{ticket_id}", summary="工单详情")
def get_ticket(ticket_id: str) -> dict[str, Any]:
    row = tickets_mod.get_ticket(ticket_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"工单不存在: {ticket_id}")
    return row


@tickets_router.post("/{ticket_id}/claim", summary="领取工单")
def claim_ticket(ticket_id: str, body: ClaimBody | None = None) -> dict[str, Any]:
    agent = (body.agent if body else "坐席A") or "坐席A"
    res = tickets_mod.claim_ticket(ticket_id, agent=agent)
    if not res.get("ok"):
        raise _fail(res)
    return res


@tickets_router.post("/{ticket_id}/resolve", summary="结单（必须备注）")
def resolve_ticket(ticket_id: str, body: ResolveBody) -> dict[str, Any]:
    res = tickets_mod.resolve_ticket(ticket_id, note=body.note)
    if not res.get("ok"):
        raise _fail(res)
    return res
