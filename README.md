# 智能旅行规划 Agent（LangGraph）

把原来的「HelloAgents 四段串行 prompt 流水线」重构为 **LangGraph 状态图**，保留 FastAPI + Vue3 的业务外壳，并补齐真实工具调用、RAG、流式输出与工程护栏。

> 设计取舍、实测数字、踩坑记录见 [`docs/interview-playbook.md`](docs/interview-playbook.md) 与 [`backend/spikes/README.md`](backend/spikes/README.md)。

---

## 架构

```
POST /api/trip/plan/stream
        │
        ▼
   FastAPI 路由 ── 建 trace_id / 预算（ContextVar）──▶ SSE 事件流
        │
        ▼
   LangGraph 状态图
        │
        ├─ intake（日期归一化）
        │
        ├─▶ search_pois ──▶ retrieve（RAG，依赖景点名）
        ├─▶ fetch_weather
        └─▶ search_hotels          （三路并行，retrieve 串在景点之后）
                 │
                 ▼  多起点 join
             compose（function calling 生成 TripPlan）
                 │
                 ▼
             validate（规则 + 引用 + 周一闭馆冲突）
                 │
        ┌────────┼─────────┐
        ▼        ▼         ▼
       END     repair    degraded
              （1 次）
```

---

## 技术栈

| 层 | 选型 |
|---|---|
| Web | FastAPI 0.164 + uvicorn |
| Agent 编排 | LangGraph 1.2.23（StateGraph / 条件边 / fan-out） |
| 模型 | DeepSeek（OpenAI 兼容），function calling 结构化输出 |
| 工具 | 自研 MCP stdio 客户端（高德 MCP Server，16 个工具） |
| RAG | fastembed + bge-small-zh-v1.5（512 维，本地 ONNX）+ numpy 全量余弦 |
| 校验 | Pydantic 2 + 自写规则/审计层 |
| 可观测 | 自研 span Tracer + JSONL + SSE 事件 |
| 前端 | Vue 3 + TypeScript + Vite（未改） |

---

## 目录结构

```
backend/
├── app/
│   ├── agent/              # 新 Agent 层（核心）
│   │   ├── state.py        # TripState / PoiCandidate / reducer
│   │   ├── rules.py        # 纯规则：校验、修复、引用与冲突审计
│   │   ├── nodes.py        # 8 个节点 + 路由函数
│   │   ├── graph.py        # 建图（并行 / 多起点 join / 条件边）
│   │   ├── runtime.py      # 装配：amap | fixture | mock 三种后端
│   │   ├── mcp_client.py   # MCP stdio 会话（握手/超时/探活/重建）
│   │   ├── amap_toolbox.py # 高德工具箱（过滤/补全）
│   │   ├── llm_composer.py # function calling + 事实回填
│   │   ├── guards.py       # 三道闸（动作/成本）
│   │   ├── trace.py        # span 树 + JSONL + SSE 事件
│   │   └── rag/            # loader / chunker / index / retriever
│   ├── api/routes/         # trip（plan/stream/trace）、poi、map
│   ├── models/schemas.py   # 对外契约（TripPlan / TripRequest）
│   └── services/           # 旧的地图/图片服务（仍被 /api/map、/api/poi 使用）
├── tests/                  # 36 个测试
├── spikes/                 # 29 个验证脚本 + 夹具
├── data/knowledge/         # 50 条北京知识卡（verified）
├── requirements.txt        # 运行时（含旧服务的 hello-agents）
├── requirements.agent.txt  # Agent 栈（与 hello-agents 的 openai 约束冲突，暂分开放）
└── requirements.rag.txt    # fastembed
docs/                       # 面试 playbook / 速查表
```

---

## 快速开始

```powershell
cd backend

# 1. 环境（Python 3.12，避开 3.14 生态滞后）
uv venv --python 3.12
.\.venv\Scripts\Activate.ps1

# 2. 依赖（分三份：运行时 / Agent / RAG）
uv pip install -r requirements.txt
uv pip install -r requirements.agent.txt
uv pip install -r requirements.rag.txt

# 3. 配置
copy .env.example .env      # 填 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL_ID / AMAP_API_KEY

# 4. 国内下载 embedding 模型需要镜像
$env:HF_ENDPOINT = "https://hf-mirror.com"

# 5. 高德 MCP 服务：预装一次，避免每次 uvx 解析依赖（25s → ~1s）
uv tool install --with "pydantic<2.12" amap-mcp-server

# 6. 启动
uvicorn app.api.main:app --port 8000
```

`AGENT_BACKEND` 可切换实现：

| 值 | 工具箱 | 生成器 | 用途 |
|---|---|---|---|
| `amap`（默认） | 真实高德 MCP | 真实 LLM | 正常使用 |
| `fixture` | 离线夹具 | 真实 LLM | 网络不稳 / 演示 |
| `mock` | 假数据 | 假生成器 | pytest |

---

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/trip/plan` | 一次性生成（契约：`TripPlanResponse`） |
| POST | `/api/trip/plan/stream` | SSE：`span_start / span_end / final / error` |
| GET | `/api/trip/trace/{trace_id}` | 查询一次请求的 span 树 |
| GET | `/api/trip/health` | 健康检查（不触发 MCP 启动） |
| GET | `/api/poi/photo` | 景点图片（前端唯一使用的旧接口） |
| GET/POST | `/api/map/*`、`/api/poi/*` | 旧的地图/POI 接口（保留） |

---

## 测试

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
# 36 passed
```

覆盖：规则校验 8、契约 3、图拓扑 4、事实审计 7、闸门 7、Trace 4、SSE 3。

---

## 关键设计（都有实测支撑）

1. **事实与创作分层**：`PoiCandidate`（工具给的事实）→ `Attraction`（模型创作），坐标由代码回填，模型改不动。
2. **RAG 用景点名做 query**：泛化 query 召回 0 条，"故宫博物院 预约 开放时间" 0.756；所以 `retrieve` 串在 `search_pois` 之后。
3. **阈值 0.62 来自 30 条评测集**：正样本最低 0.621、负样本最高 0.609；hit@4 20/20、误放 0/10。
4. **三道闸**：`recursion_limit=20`、工具签名去重 + 20 次上限、90s / 30k token 预算。
5. **修复只给一次**：一次 repair 约 +8.3s / +4.5k token，是例外路径；再失败就降级，不伪造。

---

## 已知限制

- 门票价、房价高德不提供，只有模型估算；全为 0 时隐藏预算卡片。
- 酒店用 `keywords=酒店` 搜索，质量一般（应改为以景点为中心的周边搜索）。
- 评测集 30 条，只够方向性验证，不够下结论。
- 无多轮记忆（每次请求独立）。
- 前端尚未接入 SSE（仅后端 + curl 验证）。
- 单 MCP 会话，QPS 有上限。
