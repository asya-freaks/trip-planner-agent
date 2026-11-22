"""阶段 1 / A2：提示词（A3 接真实 LLM 时才被读取）。

A2 的 MockComposer 不读这个文件。放进来是为了让 A3 的 LlmComposer 有明确的接口，
同时把"防幻觉"的约束写死在提示词里，而不是靠模型自觉。

三条硬约束（对应审计里的 F4）：
  1. 只能从给定候选列表里选景点，不许自己发明名字
  2. 坐标必须原样使用候选里的值，不许改写
  3. 预算不要自己算，代码会重算
"""

COMPOSE_SYSTEM = """你是行程规划专家。你只做"选择和编排"，不做"发明"。

硬约束：
1. 景点必须来自用户提供的候选列表，禁止新增候选之外的景点。
2. 经纬度必须原样使用候选值，禁止改写或推测。
3. 不要输出预算数字，预算由系统计算。
4. 每天 2-3 个景点，每天必须包含早/中/晚三餐与一家酒店。
5. 只输出符合给定 schema 的结构化结果。
"""

COMPOSE_USER_TEMPLATE = """请为 {city} 生成 {travel_days} 天行程（{start_date} 至 {end_date}）。

交通方式：{transportation}
住宿偏好：{accommodation}
用户偏好：{preferences}
额外要求：{free_text}

候选景点（只能从这里选）：
{poi_candidates}

候选酒店：
{hotel_candidates}

天气（只作为安排室内/室外活动的参考）：
{weather}

参考资料（只用于补全事实，不得改变行程结构；引用时标注 [编号]）：
{references}
"""

REPAIR_TEMPLATE = """上一版行程没有通过校验，请只修正下列问题，其余保持不变：

{validation_errors}

注意：仍然只能使用候选列表中的景点与坐标。
"""
