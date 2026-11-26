from fastapi import APIRouter, HTTPException

router = APIRouter()


@router.get("", summary="旧申请快讯列表已下线")
async def list_retired_updates() -> None:
    raise HTTPException(status_code=410, detail="申请快讯已下线，请访问地区周报")


@router.get("/{update_id}", summary="旧申请快讯详情已下线")
async def get_retired_update(update_id: int) -> None:
    raise HTTPException(status_code=410, detail="申请快讯已下线，请访问地区周报")
