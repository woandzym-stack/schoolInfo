from fastapi import APIRouter, HTTPException

router = APIRouter()


async def _retired() -> None:
    raise HTTPException(status_code=410, detail="申请快讯管理已下线，请使用地区周报工作台")


@router.get("/updates", summary="旧快讯管理列表已下线")
async def retired_update_list() -> None:
    await _retired()


@router.post("/updates", summary="旧快讯新建已下线")
async def retired_update_create() -> None:
    await _retired()


@router.get("/updates/{update_id}", summary="旧快讯管理详情已下线")
async def retired_update_detail(update_id: int) -> None:
    await _retired()


@router.put("/updates/{update_id}", summary="旧快讯保存已下线")
async def retired_update_save(update_id: int) -> None:
    await _retired()


@router.post("/updates/{update_id}/publish", summary="旧快讯发布已下线")
async def retired_update_publish(update_id: int) -> None:
    await _retired()


@router.post("/updates/{update_id}/delete", summary="旧快讯删除已下线")
async def retired_update_delete(update_id: int) -> None:
    await _retired()


@router.post("/updates/{update_id}/restore", summary="旧快讯恢复已下线")
async def retired_update_restore(update_id: int) -> None:
    await _retired()


@router.get("/admission-changes", summary="旧候选列表已下线")
async def retired_candidates() -> None:
    await _retired()


@router.post("/admission-changes/{change_id}/ignore", summary="旧候选忽略已下线")
async def retired_candidate_ignore(change_id: int) -> None:
    await _retired()


@router.post("/admission-changes/{change_id}/restore", summary="旧候选恢复已下线")
async def retired_candidate_restore(change_id: int) -> None:
    await _retired()


@router.get("/school-districts", summary="旧快讯地区筛选项已下线")
async def retired_school_districts() -> None:
    await _retired()
