"""阶段 1 / A2：图的共享状态。

只描述"数据长什么样"，不含任何业务逻辑。

设计要点：
  * 事实（高德返回）与创作（LLM 生成）用不同的类型隔开：
      PoiCandidate = 高德能给的字段（有坐标、评分、营业时间）
      Attraction   = 前端要的字段（有游览时长、描述、门票价）
    两者之间的转换发生在 compose 节点，这是"不许编坐标"的结构性保证。
  * 多个节点都会写的字段（trace / errors / token_usage）必须带 reducer。
"""

import operator
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel

from ..models.schemas import TripPlan, TripRequest, WeatherInfo


class PoiCandidate(BaseModel):
    """高德能提供的事实字段。刻意不含门票价、房价、图片——那些它给不了。"""

    poi_id: str
    name: str
    address: str = ""
    typecode: str = ""
    longitude: float | None = None
    latitude: float | None = None
    rating: float | None = None
    opentime: str | None = None
    level: str | None = None


class ToolTrace(TypedDict):
    """一次工具调用的最小可观测记录，阶段 3 扩成完整 span。"""

    tool: str
    ok: bool
    ms: int
    error: str | None


def merge_usage(left: dict[str, int], right: dict[str, int]) -> dict[str, int]:
    """token 要相加而不是覆盖，所以必须自定义 reducer。"""

    out = dict(left)
    for key, value in right.items():
        out[key] = out.get(key, 0) + value
    return out


class TripState(TypedDict, total=False):
    # ---- 输入：整张图只读 ----
    request: TripRequest
    trace_id: str

    # ---- 三路并行产物：每个 key 只有一个节点写，不需要 reducer ----
    attractions: list[PoiCandidate]
    weather: list[WeatherInfo]
    hotels: list[PoiCandidate]

    # ---- 检索增强（A6）----
    references: list[dict]
    retrieval_miss: bool

    # ---- 事实审计告警（单写者：validate；不阻断，只暴露）----
    warnings: list[str]

    # ---- 汇总与生成 ----
    draft: TripPlan | None

    # ---- 校验与修复：单写者，普通字段（后写覆盖前写正是我们要的）----
    validation_errors: list[str]
    repair_attempts: int
    status: Literal["running", "ok", "degraded", "failed"]

    # ---- 横切关注点：多个节点都会写同一个 key，必须用 reducer ----
    trace: Annotated[list[ToolTrace], operator.add]
    errors: Annotated[list[str], operator.add]
    token_usage: Annotated[dict[str, int], merge_usage]
