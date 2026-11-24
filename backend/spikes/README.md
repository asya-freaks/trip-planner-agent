# spikes/ —— 框架行为与外部依赖验证（阶段 1）

这些脚本不是产品代码，是"动手验证"的证据。每个脚本都能独立运行，输出就是结论。

```powershell
cd backend
.venv\Scripts\python.exe spikes\02_parallel_join.py
```

| 脚本 | 验证什么 | 已验证的结论 |
|---|---|---|
| `01_llm_structured.py` | 结构化输出能力 | `json_object` 可用但不保证字段；`json_schema` **不支持**（400）；`function_calling` 可用 |
| `02_parallel_join.py` | 并行与 join | 三路 1.0/0.6/0.3s → 1.03s（串行 1.90s）；reducer 生效 |
| `03_same_key_no_reducer.py` | 无 reducer 的并发写 | `InvalidUpdateError`（故意失败，报错即通过） |
| `04_helloagents_compat.py` | 旧框架与新 SDK | openai 3.56.0 下 hello-agents 0.2.9 正常 |
| `05_amap_mcp_probe.py` | 高德 MCP 原始返回 | 16 工具；`text_search` 不含坐标；`detail` 才有 `"lng,lat"`；天气仅 4 天 |
| `06_graph_paths.py` | 三条图路径 | happy→ok / repair→ok / degraded |
| `07_mcp_session.py` | 会话层 13 项检查 | 启动、握手、超时、业务错误不杀会话、坏命令失败 |
| `08_amap_toolbox.py` | 真实数据端到端 | 8 候选坐标齐全、无子点位；酒店质量差 |
| `09_concurrency_probe.py` | 服务端并发能力 | 串行 3.29s vs 并发 3.57s，加速比 **0.92x** → 串行 |
| `10_latency_profile.py` | 延迟分布 | `text_search` p50 0.68s、`detail` 0.56s（网络正常时） |
| `11_function_calling.py` | function calling 全流程 | 模型返回 tool_calls；`0,0` 坐标会被照抄；**强制 tool_choice** 会填出空壳对象 |
| `12_no_tool_call.py` | 不调工具的真相 | `bind_tools` 0 tool_calls，但 `with_structured_output` 仍返回对象（因为强制 tool_choice） |
| `13_llm_composer.py` | 真实端到端（需网络） | 高德降级时会在 15s 超时失败（预期行为） |
| `14_composer_fixture.py` | 离线夹具 + 真实 LLM | 1 天 7.3s/3757 tok；3 天 12.0s/5072 tok；validate 均通过 |
| `15_graph_repair_llm.py` | 接图 + repair 用 LLM | 3 天：compose 10.9s → validate 3 条日期错 → repair 8.3s → ok；两次调用合计 9624 tok |

## 关键结论（写进设计里的）

1. **`text_search` 不返回坐标**，必须 `detail` 补全；detail 返回 `location: "lng,lat"` 字符串。
2. **MCP 服务端串行处理**，补充 K 个 POI 的耗时是 `K × 0.55s` 线性增长，客户端并发无收益。
3. **延迟有长尾**：稳态 0.7s/次，偶发 4–8s；2026-11-21 实测外部接口退化到 **43s/次**（60 倍），
   说明"D 秒级超时 + 降级"不是过度设计，而是必需品。
4. **高德不提供门票价 / 房价 / 图片**，价格只能是"估算"，且模型给的值不稳定（同 prompt 40 vs 0）。
5. **`text_search` 按点位返回**，必须在工具层过滤。
6. **`uvx` 每次启动 25s**（重新解析 24 个包），`uv tool install` 装成可执行文件后 ~1s。
   已改为"优先用装好的 exe，找不到才退回 uvx"。

## 已知遗留

- **会话关闭时的 asyncgen 警告**：超时/异常后 `aclose()` 偶尔报
  "an error occurred during closing of asynchronous generator stdio_client"（MCP SDK + anyio 的已知问题），
  不影响功能，A4 接 FastAPI 时一并处理。
- **酒店**用 `keywords=酒店` 搜出的是连锁快捷酒店且离景点远，正确做法是 `maps_around_search`（会打破三路并行）。
- **价格估算不稳定**：`ticket_price` / `hotel.estimated_cost` 有时全 0，导致预算无意义。
- `MockComposer` 的 `distance` 是编的；`LlmComposer` 已改为 haversine 计算。
- **repair 会重写行程**：要求"只改日期"，模型仍可能整段重排（景点分布变了）。提示词不是契约，
  所以 repair 之后必须再跑一次 `validate`——这也是"修复闭环"存在的意义。
- **包装器必须透传接口**：`FaultyComposer` 忘了透传 `last_usage`，导致 token 静默变 0。
  鸭子类型没有编译期检查，接图时要显式核对"工具箱/生成器"暴露的属性。

## RAG spike（`17`/`18`）结论

1. **DeepSeek 端点不支持 `/embeddings`**：4 个常见 model 名全部 404。
2. **HuggingFace 直连超时，`hf-mirror.com` 可用（1.5s）**：需设 `HF_ENDPOINT=https://hf-mirror.com`。
3. **fastembed + `BAAI/bge-small-zh-v1.5` 可用**：512 维；冷启动 38.8s（含下载 34s），
   **热启动 0.16s**；查询编码 3.7ms；50 条数据"编码 + 打分" 12.6ms。
4. **检索分数不高**：query "故宫周一开门吗" 的最佳匹配余弦只有 **0.642**，第二名 0.533。
   所以阈值必须标定，不能拍脑袋写 0.8。
5. **依赖副作用**：fastembed 把 `huggingface-hub` 降到 1.33.0、`loguru` 降到 0.7.3；
   11 个测试 + hello-agents 导入均通过。这是"加一个依赖会悄悄改动别的依赖"的活例子。

## 阈值标定（`20_threshold_calibration.py`）

用 50 条真实卡片 + 12 条 query（9 正 / 3 负）实测：

| 指标 | 数值 |
|---|---|
| 正样本 top1 | min 0.637 / max 0.740 / mean 0.691 |
| 负样本 top1 | min 0.444 / max 0.554 / mean 0.507 |
| 间隔 | +0.083 |
| 建议阈值 | **0.60**（0.55 会误放 1 条负样本） |

两个反直觉的发现（写进设计）：

- **极性无法区分**：query "故宫周一开放吗" 命中 bj-001 的分数是 **0.714**，比正样本
  "故宫周一开门吗"（0.692）还高。相似度只衡量"语义接近"，不衡量"答案正确"——必须让模型读原文。
- **评测集的"唯一正确答案"是伪假设**：query "去八达岭怎么走最方便" 命中 bj-017（877 路），
  而我标注的期望是 bj-018（京张高铁）。两条都算对，错的是评测标注。应改用 hit@k + 可接受集合。

## RAG 检索（`21`–`24`）

| 脚本 | 验证什么 | 结论 |
|---|---|---|
| `21_rag_demo.py` | 检索 + 评测 | **hit@4 = 9/9**，负样本误放 **0/3**（阈值 0.60） |
| `22_query_tuning.py` | query 写法对比 | 泛化 query（"北京 预约 开放时间 交通 避坑"）**0 条过阈值**；"北京旅行注意事项" 仅 0.64 |
| `23_poi_query.py` | 景点名 query | "故宫博物院 预约 开放时间" **0.756**、"北京地铁 票价" **0.753**、"中国国家博物馆 预约" **0.741** |
| `24_rag_graph.py` | 图集成（离线） | references 4 条；compose 1 次、validate 1 次 |

**关键结论**：向量检索要求 **query 和 chunk 一样具体**。泛化的"北京注意事项"召不回
"故宫周一闭馆"，所以 `retrieve` 必须依赖 `search_pois` 的候选景点名。

**踩到的坑（很重要）**：LangGraph 的多入边节点**不是自动 join**。compose 的三个上游分别在
第 1、2 个 super-step 完成时，会被触发**两次**（模型调用翻倍）。修法是显式多起点边：

```python
graph.add_edge(["fetch_weather", "search_hotels", "retrieve"], "compose")
```

回归测试：`tests/test_graph_topology.py`（断言 compose/validate 各只执行一次）。

## RAG 注入与事实审计（`25`/`26`）

| case | references | prompt tok | total tok | 引用标注 | 无依据的具体断言 |
|---|---|---|---|---|---|
| 北京 + 真实资料 | 4 | 2656 | 4210 | 4 个全部有效 | 0 |
| 北京 + 强制空 | 0 | 2356 | 3821 | 无 | **0**（模型自己写"本次无检索资料，不作具体说明"） |
| 上海（库无覆盖） | 0 | 2333 | 3666 | 无 | **0** |

参考资料的 prompt 成本约 **+300 token（+10%）**。本次采样（n=1）没有出现幻觉，
但**提示词不是契约**，所以补了代码层审计：

| 函数 | 强度 | 规则 |
|---|---|---|
| `audit_citations` | **阻断**（进 `validation_errors`，触发 repair） | 正文里的 `[bj-xxx]` 必须在本次 references 中 |
| `audit_grounding` | **告警**（进 `warnings`，不阻断） | 闭馆日 / 开放时刻 / 门票价 / 提前 N 天，必须能在资料原文找到对应 token |

已知局限：token 级匹配不等于语义蕴含；正则只覆盖四类高频断言；
"建议提前预约"这类泛化建议故意不拦（否则会误伤）。

## 阶段 3：三道闸 + Trace（`28`）

| 闸 | 实现位置 | 实测 |
|---|---|---|
| 深度 | `recursion_limit` | A→B→A 在 3 步抛 `GraphRecursionError` |
| 动作 | `GuardedToolbox`（签名去重 + 总数上限） | 第二次同参数调用抛 `ToolCallRejected` |
| 成本 | `Budget`（deadline/token，ContextVar 按请求隔离） | 超时抛 `BudgetExceeded` |

Trace：`trace_id` + span 树，JSONL 追加写到 `.cache/traces/`。
实测 span 树：`request → node → tool.*`，parent 链正确。

三个坑（都写进代码注释了）：

1. **先构造协程再检查预算** → 被拒绝的调用留下未 await 的协程（`RuntimeWarning`）。
   改为传 factory，通过闸之后才创建协程。
2. **span 栈放在 Tracer 实例上**会被并行节点踩乱 → 改为 `ContextVar[tuple]` 栈，
   每个 Task 一份副本。
3. **`time.sleep(0.005)` 在 Windows 上不可靠**（时钟粒度约 15.6ms），
   sleep 可能变 0ms，导致"deadline 测试"假通过/假失败 → 改为直接改 `started_at`。

## 阶段 3：SSE（`29`）

`POST /api/trip/plan/stream` → `EventSourceResponse`，事件类型 `span_start / span_end / final / error`。
实现要点：图在独立 task 里跑，Tracer 把 span 事件投进 `asyncio.Queue`，SSE 生成器消费队列；
客户端断开 → 取消 task + flush trace + 重置 ContextVar。

实测事件流（mock 模式）：

```
[0.05s] span_start intake / fetch_weather / search_pois / search_hotels   ← 三路同时开始
[0.10s] span_end   tool.fetch_weather 52ms / search_pois 52ms / search_hotels 52ms
[0.16s] final      status=ok days=3
```

三路工具在同一时刻开始、同一时刻结束 —— **时间戳直接证明了并行**。

三个小坑：

1. `sse-starlette` 用 `\r\n` 分行，测试里按 `\n\n` 切事件会解析失败。
2. `/trace/..%2Fetc%2Fpasswd` 会被 Starlette 规范化成 404，到不了 handler（仍然是被拒绝）。
3. Trace 的 `total_ms` 不能用 `max(span.ms)`：并行 span 会重叠，要用 `最晚结束 - 最早开始`。

## Bug 修复：repair 的校验不全（`30`）

**问题**：`validate` 节点算全套（结构 + 引用 + 周一冲突），但 `repair` 里只调了 `validate_plan`。
于是只有"引用错误"或"故宫排周一"时，`remaining` 为空 → 不调模型 → 机械修复也改不动 →
下一轮同样错 → 直接降级，模型全程不知道自己错在哪。

**修复**：把校验收成唯一入口 `rules.collect_validation(plan, request, references)`，
`validate` 和 `repair` 都调它；新增 `tests/test_repair_pipeline.py` 两条回归。

**验证**（`spikes/30_repair_closure.py`）：

```
status: ok
compose/repair 调用次数: 2
第 2 次 feedback: ['故宫博物院 被安排在周一（2026-11-23），但资料显示周一闭馆']
最终行程: 2026-11-22 故宫博物院 / 2026-11-23 天安门广场
```







