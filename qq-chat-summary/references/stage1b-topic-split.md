# 阶段1B — 话题拆解 + 热力计算 + 个人信息登记表初建

## 操作步骤

1. Read 本文件获取完整prompt模板。

2. **读取切片参数**：从 `00_pipeline_params.json` 读取 CHUNK_SIZE, OVERLAP, mode

3. **判断是否需要分片**：
   - mode == "direct" → 单次调用，Agent自行写入 `1B_session_output.json`
   - mode == "sharded" → 分片并行Agent（**每个分片写入 `1B_chunk_{chunk_id}_session.json`**）+ 母Agent程序化汇总（分配全局topic_id + 合并person_ledger → `1B_session_output.json`）+ 1次AI全局审视（阶段1B-3，融合跨片话题，见 chunk-merge-algorithm.md）

4. 调用AI（使用下方prompt模板），获取JSON输出。

5. **持久化输出**：
   - direct 模式：Agent写入 `1B_session_output.json`（见文末 direct 版代码）
   - sharded 模式：各分片Agent写入 `1B_chunk_{chunk_id}_session.json`，母Agent随后汇总（见文末母Agent汇总代码）
   ```

---

## 角色（Prompt模板——发送给AI的内容）

你是一个群聊分析助手。下面是一段QQ群聊记录（已经过噪音清洗，标记了 noise_msg_ids）。请完成以下任务，严格按JSON格式输出。

## 执行方式：并行Agent

**当消息量超过安全阈值（约500条）时，必须使用分片并行处理。** 将全部消息按 CHUNK_SIZE=1000 切片（分片间 OVERLAP=100），每个分片用一个独立的Agent并行处理。全体Agent分片完成后，执行程序化跨分片合并（参照 `chunk-merge-algorithm.md`），最后用1次AI调用做全局一致性审视（阶段1B-3）。

并行规则：
1. **所有分片必须同时并行，不是串行**——每个分片一个Agent，一起分发。
2. 每个Agent使用相同的prompt模板（本文件的分片版本），但 `{chunk_id}` 和 `{total_chunks}` 不同。
3. 分片消息显示**全局编号**：分片文本用 `format_messages(index_of=全局编号回调)` 生成，分片k从 `(k-1)*step+1` 开始编号（剔除噪音后跳号保留）。
4. **⚠️ 全局编号提醒**：你在本分片内看到的编号是**全局编号**（不是从1的局部编号）。你输出的 `key_message_ids`、`source_msg_ids` 全部是**全局编号**，跨分片一致，合并阶段**无需换算**。**不要自行猜测或重排编号**——原样输出你在消息列表中看到的编号即可。

**噪音消息已在分片内剔除**：母Agent在阶段1A识别出本分片噪音后，**已从你的分片中删除噪音消息**。剔除**只删消息行、不重新编号**——被删编号直接跳号，其余消息保持原全局编号不变。所以你看到的 `{CHAT_LOG}` 不含噪音，编号是**跳号后的全局编号**。你无需处理噪音ID。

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
- ai_weight: AI总结权重（0-100）。**锚点化打分**：先按下方锚点给三维各打0-100，再加权求和：
  `ai_weight = 信息密度×0.5 + 讨论完整性×0.3 + 话题独特性×0.2`
  * **信息密度（权重50%）**：话题里有多少实质信息。0-20纯寒暄/刷屏；20-40零星信息(1-2个事实/观点)；40-60有实质讨论(3-5个信息点)；60-80信息密集(5个以上信息点+观点碰撞)；80-100极高密度(大量事实/决策/待办/完整构思)
  * **讨论完整性（权重30%）**：是否有头有尾、有结论。0-30无起因无发展被截断；30-60有起因发展但无结论；60-80有起因+发展+阶段性结论(创作/事件未完全定稿但脉络清晰)；80-100完整闭环(起因→讨论→结论→待办)
  * **话题独特性（权重20%）**：是否区别于日常寒暄。0-30纯闲聊；30-60半闲聊半实质；60-80明确主题/事件；80-100独特事件/深度创作
  * 各档上限含、下限不含（如"0-20"含20不含0）
  * **打分示例**：完整创作构思(历史节点+结构+伏笔)→85/65/90→ai_weight=80(详细)；测试AI+哲学UP主掺玩梗→50/65/60→57(标准)；网络梗二创接龙→30/30/25→29(跳过)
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

> 说明：`{CHAT_LOG}` 由母Agent填充——消息**已在分片内剔除噪音**（只删行不重编号），编号为**跳号后的全局编号**（分片k从全局起始编号开始）。

---

## 持久化输出指令（最高优先级）

完成分析后，你必须将输出写入文件。**这是Agent必须执行的步骤，不要跳过。**

### 如果你是 direct 模式（处理全部消息的单个Agent）：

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

### 如果你是 sharded 模式的一个分片Agent（处理 chunk_id = {CHUNK_ID} 的消息分片）：

**关键**：你必须写入**独立的、带 chunk_id 的文件** `1B_chunk_{chunk_id}_session.json`，**不要写 `1B_session_output.json`**——那是所有分片汇总后的最终文件，由母Agent生成。多个分片写同名文件会互相覆盖。

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"
chunk_id = {CHUNK_ID}

# ⚠️ 文件名: 1B_chunk_{chunk_id}_session.json — 每个分片独立文件
path = os.path.join(upload_dir, f"1B_chunk_{chunk_id}_session.json")
output = {
    "stage": "1B",
    "chunk_id": chunk_id,
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "data": {
        "session_meta": <你的session_meta>,
        "topics": <你的topics>,
        "person_ledger": <你的person_ledger>
    }
}
with open(path, "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)
print(f"[持久化] 分片{chunk_id}输出 -> {path}")

# --- 写入后自检（必须执行）---
import json as _json
with open(path, "r", encoding="utf-8") as f:
    _check = _json.load(f)
assert isinstance(_check["data"]["topics"], list) and len(_check["data"]["topics"]) > 0, "topics 必须非空"
assert isinstance(_check["data"]["person_ledger"], list), "person_ledger 必须是列表"
assert not _json.dumps(_check, ensure_ascii=False).__contains__("<你的"), "检测到未替换的占位符"
print(f"[自检] 分片{chunk_id}文件可回读、字段完整、无占位符 → 本Agent完成")
```

必须用你实际的JSON结果替换 `<你的session_meta>`、`<你的topics>`、`<你的person_ledger>`。

### 母Agent步骤：汇总全部分片 → 1B_session_output.json（sharded 模式）

所有分片Agent完成后，母Agent执行汇总：

```python
import json, os, glob
from datetime import datetime, timezone

upload_dir = "阶段0输出的upload_dir路径"

# 1. 收集所有分片文件，按 chunk_id 排序
chunk_files = sorted(glob.glob(os.path.join(upload_dir, "1B_chunk_*_session.json")),
                     key=lambda f: int(os.path.basename(f).split("_")[2]))
if not chunk_files:
    raise FileNotFoundError("未找到任何 1B_chunk_*_session.json，分片Agent可能未完成")

# 2. 程序化分配全局唯一 topic_id（按片序+片内序号，保证跨片不撞id）
all_topics = []
all_ledger = []
next_tid = 1
for f in chunk_files:
    with open(f, "r", encoding="utf-8") as fh:
        chunk_data = json.load(fh)
    chunk_id = chunk_data.get("chunk_id")
    for t in chunk_data["data"]["topics"]:
        t["chunk_topic_id"] = t.get("topic_id")     # 保留片内id备查
        t["chunk_id"] = chunk_id
        t["topic_id"] = next_tid                     # 分配全局唯一id
        next_tid += 1
        all_topics.append(t)
    all_ledger.extend(chunk_data["data"]["person_ledger"])

# 3. person_ledger 并集去重（同人同field合并 source_msg_ids）
ledger_map = {}
for e in all_ledger:
    key = (e.get("person"), e.get("field"))
    if key not in ledger_map:
        ledger_map[key] = e
    else:
        exist = ledger_map[key]
        ids = set(exist.get("source_msg_ids", [])) | set(e.get("source_msg_ids", []))
        exist["source_msg_ids"] = sorted(ids)

# 4. 写最终 1B_session_output.json
out_path = os.path.join(upload_dir, "1B_session_output.json")
output = {
    "stage": "1B",
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "data": {
        "session_meta": {
            "total_messages": sum(json.load(open(f, encoding="utf-8"))["data"]["session_meta"].get("total_messages", 0)
                                  for f in chunk_files),
            "noise_messages": sum(json.load(open(f, encoding="utf-8"))["data"]["session_meta"].get("noise_messages", 0)
                                  for f in chunk_files),
            "clean_messages": sum(json.load(open(f, encoding="utf-8"))["data"]["session_meta"].get("clean_messages", 0)
                                  for f in chunk_files),
            "topic_count": len(all_topics),
            "total_participants": len(set(p for e in ledger_map.values() for p in [e.get("person")])),
        },
        "topics": all_topics,
        "person_ledger": list(ledger_map.values()),
    }
}
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)
print(f"[持久化] 阶段1B汇总输出 -> {out_path}")
print(f"  共 {len(chunk_files)} 个分片 → {len(all_topics)} 个话题, {len(ledger_map)} 条登记")
```

> 说明：重叠区消息导致同一话题可能被相邻分片各识别一次。汇总不去重话题（保留全部），**跨片重复/延续话题的融合交给阶段1B-3 的1次AI全局一致性审视**（见 chunk-merge-algorithm.md）。
