# spikes/ —— 框架行为与外部依赖验证（阶段 1）

这些脚本不是产品代码，是"动手验证"的证据。每个脚本都能独立运行，输出就是结论。

```powershell
cd backend
.venv\Scripts\python.exe spikes\02_parallel_join.py
```

| 脚本 | 验证什么 | 已验证的结论 |
|---|---|---|
| `01_llm_structured.py` | 模型是否支持结构化输出 | `deepseek-chat`：`json_object` 可用但不保证字段；`json_schema` **不可用**（400）；`function_calling` **可用** |
| `02_parallel_join.py` | 并行 fan-out、隐式 join、reducer | 三路 sleep 1.0/0.6/0.3 → 1.03s（串行 1.90s）；trace 5 条齐全 |
| `03_same_key_no_reducer.py` | 反证：无 reducer 的并发写 | `InvalidUpdateError: At key 'errors'`（故意失败，报错即通过） |
| `04_helloagents_compat.py` | 旧框架与新 SDK 共存 | openai 3.56.0 下 hello-agents 0.2.9 正常（provider=deepseek） |
| `05_amap_mcp_probe.py` | 高德 MCP 原始返回 | 16 个工具；`text_search` **不含坐标**；`detail` 才有 `"lng,lat"`；天气仅 4 天 |
| `06_graph_paths.py` | 三条图路径 | happy→ok / repair→ok / degraded |
| `07_mcp_session.py` | 会话层 13 项检查 | 启动、握手、超时、业务错误不杀会话、坏命令失败 |
| `08_amap_toolbox.py` | 真实数据端到端 | 8 个候选坐标齐全、无子点位；天气 3/3；酒店质量差（见下） |
| `09_concurrency_probe.py` | 服务端并发能力 | 6 次 detail：串行 3.29s vs 并发 3.57s，加速比 **0.92x** → 服务端串行 |
| `10_latency_profile.py` | 延迟分布 | `text_search` p50 **0.68s**、`detail` 0.56s；但曾观测到 4–8s 的长尾 |

## 关键结论（写进设计里的）

1. **`text_search` 不返回坐标**，必须 `maps_search_detail` 补全；detail 返回 `location: "lng,lat"` 字符串。
2. **服务端串行处理请求**，所以补充 K 个 POI 的耗时是 `K × 0.55s` 线性增长，客户端并发无收益。
3. **延迟有长尾**：稳态 0.7s/次，但会偶发 4–8s。所以"平均耗时"不能用来做优化决策，要靠超时、降级与流式反馈。
4. **高德不提供门票价 / 房价 / 图片**：价格只能标"估算"，不能宣传"真实价格"。
5. **`text_search` 按点位返回**（"故宫博物院-午门""检票处"），必须在工具层过滤。

## 已知遗留

- 酒店用 `keywords=酒店` 搜出来的是连锁快捷酒店，且离景点远。正确做法是 `maps_around_search`（以景点坐标为中心），但会打破"三路并行"（酒店要等景点坐标），留待 A4。
- `MockComposer` 里的 `distance="距市中心约2公里"` 是编的；真实 composer 必须用坐标算，或留空。
