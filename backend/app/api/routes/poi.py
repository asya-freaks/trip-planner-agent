"""POI 图片接口。

这是旧 `/api/poi` 路由里唯一还在被前端使用的接口（Result.vue 的景点配图）。
当前仅保留景点图片接口 `GET /api/poi/photo`，由前端 Result.vue 调用。
"""

from fastapi import APIRouter, HTTPException

from ...services.unsplash_service import get_unsplash_service

router = APIRouter(prefix="/poi", tags=["POI"])


@router.get("/photo", summary="获取景点图片", description="根据景点名称从 Unsplash 获取图片")
async def get_attraction_photo(name: str):
    try:
        service = get_unsplash_service()
        photo_url = service.get_photo_url(f"{name} China landmark") or service.get_photo_url(name)
        return {
            "success": True,
            "message": "获取图片成功",
            "data": {"name": name, "photo_url": photo_url},
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"获取景点图片失败：{exc}") from exc
