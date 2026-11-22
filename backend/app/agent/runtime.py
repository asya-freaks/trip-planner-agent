"""运行时装配：按 AGENT_BACKEND 选择工具箱，并管理 MCP 会话的生命周期。

三种模式：
  amap    （默认）真实高德 MCP + 真实 LLM
  fixture 离线夹具 + 真实 LLM      —— 契约回归/演示，网络再烂也能跑
  mock    假工具箱 + 假生成器       —— pytest 用，完全确定、不花钱

为什么要有这一层：
  图本身不该知道"工具从哪来"。装配逻辑集中在 runtime，路由只拿 graph。
"""

import asyncio
import os
from pathlib import Path

from langchain_openai import ChatOpenAI

from ..config import get_settings
from .amap_toolbox import AmapToolbox
from .fixture_toolbox import FixtureToolbox
from .graph import build_graph
from .llm_composer import LlmComposer
from .mcp_client import AmapMcpSession
from .rag.index import KnowledgeIndex
from .rag.loader import load_cards
from .rag.retriever import Retriever
from .tools import MockComposer, MockToolbox

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "spikes" / "fixtures" / "beijing.json"
KNOWLEDGE_PATH = Path(__file__).resolve().parents[2] / "data" / "knowledge" / "beijing.json"
RAG_CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache" / "rag"


class AgentRuntime:
    def __init__(self, mode: str | None = None) -> None:
        self.mode = (mode or os.getenv("AGENT_BACKEND", "amap")).lower()
        self._graph = None
        self._session: AmapMcpSession | None = None
        self._lock = asyncio.Lock()

    async def graph(self):
        """懒加载 + 双检锁：并发首请求只装配一次。"""

        if self._graph is not None:
            return self._graph
        async with self._lock:
            if self._graph is None:
                self._graph = await self._build()
            return self._graph

    @property
    def initialized(self) -> bool:
        """健康检查用：不触发装配（否则 /health 会顺手拉起 MCP 子进程）。"""

        return self._graph is not None

    async def _build(self):
        if self.mode == "mock":
            return build_graph(MockToolbox("happy"), MockComposer())

        if self.mode == "fixture":
            return build_graph(
                FixtureToolbox(FIXTURE_PATH), self._make_composer(), self._make_retriever()
            )

        settings = get_settings()
        self._session = AmapMcpSession(api_key=settings.amap_api_key)
        await self._session.start()
        return build_graph(
            AmapToolbox(self._session), self._make_composer(), self._make_retriever()
        )

    @staticmethod
    def _make_retriever() -> Retriever:
        """索引构建约 0.1s（有缓存时只加载），只在首次请求时做一次。"""

        cards = load_cards(KNOWLEDGE_PATH, verified_only=True)
        index = KnowledgeIndex.build(cards, cache_dir=RAG_CACHE_DIR)
        return Retriever(index)

    @staticmethod
    def _make_composer() -> LlmComposer:
        return LlmComposer(
            ChatOpenAI(
                model=os.getenv("LLM_MODEL_ID"),
                api_key=os.getenv("LLM_API_KEY"),
                base_url=os.getenv("LLM_BASE_URL"),
                temperature=0.3,
                timeout=120,
                max_retries=0,
            )
        )

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None
        self._graph = None


_runtime: AgentRuntime | None = None


def get_runtime() -> AgentRuntime:
    global _runtime
    if _runtime is None:
        _runtime = AgentRuntime()
    return _runtime


def reset_runtime() -> None:
    """测试用：丢掉单例，让环境变量重新生效。"""

    global _runtime
    _runtime = None


async def close_runtime() -> None:
    global _runtime
    if _runtime is not None:
        await _runtime.close()
        _runtime = None
