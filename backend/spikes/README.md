# spikes/ —— 框架行为验证脚本（阶段 1 / A2）

这些脚本不是产品代码，是"动手验证框架语义"的证据。每个脚本都能独立运行，输出就是结论。

```powershell
cd backend
.venv\Scripts\python.exe spikes\02_parallel_join.py
```

| 脚本 | 验证什么 | 已验证的结论 |
|---|---|---|
| `01_llm_structured.py` | 模型是否支持结构化输出 | `deepseek-chat`：`json_object` 可用但不保证字段；`json_schema` **不可用**（400）；`function_calling` **可用**，直接返回 Pydantic 对象 |
| `02_parallel_join.py` | 并行 fan-out、隐式 join、reducer 追加 | 三路 sleep 1.0/0.6/0.3 → 总耗时 1.03s（串行 1.90s）；join 在 +1.02s；trace 5 条齐全 |
| `03_same_key_no_reducer.py` | 反证：无 reducer 的并发写 | `InvalidUpdateError: At key 'errors': Can receive only one value per step` |
| `04_helloagents_compat.py` | 旧框架与新 SDK 能否共存 | openai 3.56.0 下 hello-agents 0.2.9 的 LLM 调用正常（provider=deepseek） |

环境：Python 3.12.15 / langgraph 1.2.23 / langchain-core 1.8.4 / langchain-openai 1.8.5 / openai 3.56.0

注意：`03` 是**故意失败**的脚本，报错即通过。
