"""FastAPI 主应用。

A5 改动：用 lifespan 替代已废弃的 @app.on_event，
在关闭时确保 MCP 子进程被回收（否则 --reload 会留下僵尸进程）。
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ..agent.runtime import close_runtime
from ..config import get_settings, print_config, validate_config
from .routes import map as map_routes
from .routes import poi, trip

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """yield 之前 = 启动；yield 之后 = 关闭（异常也会走到）。"""

    print("\n" + "=" * 60)
    print(f"🚀 {settings.app_name} v{settings.app_version}")
    print("=" * 60)

    print_config()
    try:
        validate_config()
        print("\n✅ 配置验证通过")
    except ValueError as exc:
        print(f"\n❌ 配置验证失败:\n{exc}")
        raise

    print("\n📚 API文档: http://localhost:8000/docs")
    print("=" * 60 + "\n")

    yield

    print("\n👋 应用正在关闭，回收 MCP 子进程...")
    await close_runtime()
    print("✅ 已关闭\n")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="基于 LangGraph 的智能旅行规划助手API",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.get_cors_origins_list(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(trip.router, prefix="/api")
app.include_router(poi.router, prefix="/api")
app.include_router(map_routes.router, prefix="/api")


@app.get("/")
async def root():
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "status": "running",
        "docs": "/docs",
        "redoc": "/redoc",
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "service": settings.app_name,
        "version": settings.app_version,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.api.main:app", host=settings.host, port=settings.port, reload=True)
