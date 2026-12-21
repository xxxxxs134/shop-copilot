"""挽单方案 HTTP 端点（无状态、轻量）。

挂载方式（由集成方在 main.py 中添加，本任务不改 main.py）：
    from .api.routes_save_sale import router as save_sale_router
    app.include_router(save_sale_router)

端点：
- GET  /v1/save-sale/offers?session_id=&order_id=&status=
- POST /v1/save-sale/offers/{offer_id}/accept
- POST /v1/save-sale/offers/{offer_id}/reject
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from ..agent.tools import save_sale as save_sale_store

logger = logging.getLogger("shop-copilot.api.save_sale")

router = APIRouter(tags=["save-sale"])


@router.get("/v1/save-sale/offers")
def list_save_sale_offers(
    session_id: str | None = None,
    order_id: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """查询挽单方案（可按会话/订单/状态过滤）。"""
    try:
        return save_sale_store.list_offers(
            session_id=session_id, order_id=order_id, status=status,
        )
    except Exception as exc:  # noqa: BLE001 — 端点错误转为 500，不泄漏堆栈细节
        logger.exception("查询挽单方案失败: session_id=%s order_id=%s", session_id, order_id)
        raise HTTPException(status_code=500, detail="查询挽单方案失败") from exc


@router.post("/v1/save-sale/offers/{offer_id}/accept")
def accept_save_sale_offer(offer_id: str) -> dict[str, Any]:
    """接受挽单方案：置 accepted 并确认换货/延期/补偿登记，不执行退款。"""
    res = save_sale_store.accept_offer(offer_id=offer_id)
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail="; ".join(res.get("violations") or ["未找到挽单方案"]))
    return res


@router.post("/v1/save-sale/offers/{offer_id}/reject")
def reject_save_sale_offer(offer_id: str) -> dict[str, Any]:
    """拒绝单个挽单方案：置 rejected，后续可继续原退款链路。"""
    res = save_sale_store.reject_offer(offer_id)
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail="; ".join(res.get("violations") or ["未找到挽单方案"]))
    return res
