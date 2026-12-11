"""废帧匣。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from drumcan.routers.deps import open_operator
from drumcan.routers.schemas import RecoverIn
from drumcan.services.scrap_svc import get_scrap, list_scrap, recover_confirm

router = APIRouter(prefix="/api/scrap", tags=["scrap"])


@router.get("")
def listing(channel: str | None = None, ctx=Depends(open_operator)):
    return list_scrap(ctx["conn"], channel or None)


@router.get("/{scrap_id}")
def detail(scrap_id: int, ctx=Depends(open_operator)):
    item = get_scrap(ctx["conn"], scrap_id)
    if item is None:
        raise HTTPException(status_code=404, detail="废帧不存在")
    return {"ok": True, "row": item}


@router.post("/{scrap_id}/recover")
def recover(scrap_id: int, body: RecoverIn, ctx=Depends(open_operator)):
    """补齐确认：缺字段页不得晋升，齐套完整帧才走正常入册。"""
    result = recover_confirm(ctx["conn"], scrap_id, body.payload_hex, ctx["operator"]["display_name"])
    if not result.get("ok"):
        raise HTTPException(status_code=int(result.get("status") or 409), detail=result["message"])
    return result
