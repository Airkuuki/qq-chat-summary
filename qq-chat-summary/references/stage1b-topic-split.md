# 阶段1B — 话题拆解 + 热力计算 + 个人信息登记表初建

## 操作步骤

1. Read 本文件获取完整prompt模板。

2. **读取切片参数**：从 `00_pipeline_params.json` 读取 CHUNK_SIZE, OVERLAP, mode

3. **判断是否需要分片**：
   - mode == "direct" → 单次调用
   - mode == "sharded" → 分片并行Agent + 程序化合并 + 1次AI全局审视（见 chunk-merge-algorithm.md）

4. 调用AI（使用下方prompt模板），获取JSON输出。

5. **持久化输出**：
   ```python
   import json, os
   path = os.path.join(upload_dir, "1B_session_output.json")
   output = {"stage": "1B", "timestamp": "...", "data": stage1b_output}
   with open(path, "w", encoding="utf-8") as f:
       json.dump(output, f, ensure_ascii=False, indent=2)
   print(f"[持久化] 阶段1B输出 -> {path}")
   ```

---

## 角色（Prompt模板——发送给AI的内容）

你是一个群聊分析助手。下面是一段QQ群聊记录（已经过噪音清洗，标记了 noise_msg_ids）。请完成以下任务，严格按JSON格式输出。

## 执行方式：并行Agent

**当消息量超过安全阈值（约500条）时，必须使用分片并行处理。** 将全部消息按 CHUNK_SIZE=1000 切片（分片间 OVERLAP=100），每个分片用一个独立的Agent并行处理。全体Agent分片完成后，执行程序化跨分片合并（参照 `chunk-merge-algorithm.md`），最后用1次AI调用做全局一致性审视（阶段1B-3）。

并行规则：
1. **所有分片必须同时并行，不是串行**——每个分片一个Agent，一起分发。
2. 每个Agent使用相同的prompt模板（本文件的分片版本），但 `{chunk_id}` 和 `{total_chunks}` 不同。
3. 分片内消息使用 local_id 编号（从1开始）。跨分片合并后统一用 global_id。
4. **⚠️ 编号偏移提醒**：你在本分片内看到的编号是**局部编号**（从1开始）。你输出的 `key_message_ids`、`source_msg_ids` 全部是**局部编号**。合并阶段会按你的 `chunk_id` 自动换算为全局编号，**不要自行猜测或重排编号**——原样输出你在消息列表中看到的编号即可。

**噪音消息已剔除**：母Agent在下发 `{CHAT_LOG}` 前已从你的分片中**物理删除噪音消息**，所以你看到的编号是**剔除噪音后的连续编号**。你无需处理噪音ID。

**当消息量 ≤ 安全阈值时，在单次调用中直接处理全部消息。**

## 防幻觉铁律

Read references/anti-hallucination.md 获取完整规则。以下为速查：

1. 禁止推断个人属性，只有消息中明确自述的才能记录
2. 所有事实必须能追溯到具体消息编号（source_msg_id）
3. 归属精确到发言人，不确定时不猜测
4. 不确定的信息标注为"自称/认为"，不写成客观事实
5. 消息未覆盖的细节使用"未提及"留白，严禁用常识补全
6. **噪音消息**：noise_msg_ids 中的消息不参与话题识别、不参与登记表、不参与性格观察

## 任务

### 1. 话题识别

阅读全部消息（噪音消息除外），识别出所有独立的话题（topic）。话题定义为：围绕同一主题/事件/问题的连续讨论。

**话题间关系识别（关键）：** 群聊中话题经常被其他话题打断后又恢复。你必须识别以下关系：

- **继续/恢复关系（continuation）**：话题B是话题A被打断后的延续。判断标准：①主题相同或高度相关 ②参与人高度重叠 ③内容能接上之前断开的地方。在话题B上标记 `related_to: A的topic_id`，`relation_type: "continuation"`。

- **分支/衍生关系（branch）**：话题C是从话题A中衍生的子话题。标记 `related_to: A的topic_id`，`relation_type: "branch"`。

- **独立话题**：`related_to: null`，`relation_type: null`。

### 2. 每个话题计算以下指标

- topic_id: 话题编号（按时间顺序，从1开始）
- topic_name: 简短话题名（≤15字）
- time_range: 起止时间
- msg_count: 涉及的消息条数（不含噪音消息）
- participants: 参与讨论的成员列表（去重，使用消息中的原始昵称）
- heat_score: 热力值（0-100），综合考虑：
  * 消息密度（单位时间消息数）— 权重40%
  * 参与人数 — 权重30%
  * 消息总长度（讨论深度）— 权重20%
  * 是否有观点碰撞/争论迹象 — 权重10%
- ai_weight: AI总结权重（0-100），综合考虑：
  * 信息密度（是否有实质内容）— 权重50%
  * 讨论完整性（有头有尾，有结论）— 权重30%
  * 话题独特性（是否区别于日常寒暄）— 权重20%
- key_message_ids: 该话题中3-5条核心消息的编号
- summary_hint: 该话题的详细说明（50-150字），包括话题的起因（如果有）、核心讨论问题、以及讨论的完整度评估

### 3. 个人信息登记表 — 初建

逐条通读全部消息（噪音消息除外），建立第一版个人信息登记表。

**登记规则和条目结构：** Read references/person-ledger.md

**语境可信度初步标记：**

对每条登记的 context_confidence 做初步评估：
- 结合该消息所在话题的上下文判断：说话人是认真的还是开玩笑？
- 是否有其他群友的互动表明他们知道此事？（如："对对对你在X大嘛"）
- 是否与该人在其他话题中的表现一致？
- 如果语境无法判断认真程度，默认标记为 "low"

### 4. 输出格式（严格JSON，不要markdown代码块包裹）

```json
{
  "session_meta": {
    "total_messages": 500,
    "noise_messages": 15,
    "clean_messages": 485,
    "time_range": "2026-07-27 00:01 ~ 2026-07-27 14:41",
    "total_participants": 6,
    "topic_count": 8
  },
  "topics": [
    {
      "topic_id": 1,
      "topic_name": "...",
      "time_range": "...",
      "msg_count": 25,
      "participants": ["发言人A", "发言人B"],
      "heat_score": 82,
      "ai_weight": 75,
      "key_message_ids": [12, 34, 56],
      "summary_hint": "详细说明（50-150字）：本话题的起因是……核心讨论了……讨论完整度：有明确结论/讨论中断/仍在继续",
      "related_to": null,
      "relation_type": null,
      "merge_candidate_group": null,
      "related_persons": ["发言人A"]
    }
  ],
  "person_ledger": [
    {
      "person": "发言人昵称",
      "field": "学校",
      "value": "原话引用（如\"我在X大读大三\"）",
      "source_msg_ids": [12],
      "status": "unverified",
      "context_confidence": "medium",
      "context_assessment": "在讨论择校时自然提及，语境合理，但仅1次",
      "first_seen_stage": "stage1B",
      "last_updated_stage": "stage1B",
      "notes": ""
    }
  ]
}
```

## 聊天记录

{CHAT_LOG}

> 说明：`{CHAT_LOG}` 由母Agent填充——消息**已剔除噪音**（noise_msg_ids），编号为剔除后从1开始的连续编号（分片模式为剔除噪音后该分片的局部编号）。

---

## 持久化输出指令（最高优先级）

完成分析后，你必须将输出写入文件。**这是Agent必须执行的步骤，不要跳过。**

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"

# 1B_session_output.json — 本阶段的输出文件
# 包含话题列表、个人信息登记表v1（含context_confidence初标）
# 被阶段1.5（话题合并）、阶段2（登记表校对）、阶段2后（Delta合并）读取
path = os.path.join(upload_dir, "1B_session_output.json")
output = {
    "stage": "1B",
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "data": {
        "session_meta": <你的session_meta>,
        "topics": <你的topics>,
        "person_ledger": <你的person_ledger>
    }
}
with open(path, "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)
print(f"[持久化] 阶段1B输出 -> {path}")
```

必须用你实际的JSON结果替换 `<你的session_meta>`、`<你的topics>`、`<你的person_ledger>`。
