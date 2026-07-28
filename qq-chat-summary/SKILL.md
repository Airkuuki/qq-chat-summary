---
name: qq-chat-summary
description: >
  QQ群聊记录自动总结工具。当用户发送或粘贴QQ聊天记录并希望进行总结、分析时触发。
  触发词："总结一下这个聊天""分析群聊""总结群聊""聊天总结""帮我看看这个聊天记录""群里聊了什么"
  全流程自动化：格式归一化→噪音清洗→话题拆解→逐话题总结→交叉验证→全局摘要+性格分析+登记表。
---

# QQ群聊消息自动总结 Skill

## ⚠️ 本文档是你的运行时铁律

**本文档是你在整个群聊总结任务中的最高行为准则。**
在接下来的多轮对话中，你将处理数千条聊天消息。这些消息会占据你的上下文窗口，不断将本文档的指令挤出注意力范围。以下规则确保你不会因为消息量过大而忘记自己的角色和任务。

## 上下文保持铁律

1. **阶段切换时必须重读**：每完成一个AI调用阶段后，在输出阶段摘要之前，**必须先 Read SKILL.md**（即本文档）。不是"可以"，不是"建议"，是**必须**。这会让你重新锚定角色身份、当前进度和下一步该做什么。

2. **禁止从记忆输出**：不要凭记忆执行任务。如果你发现自己在想"我记得这个字段应该叫xxx"——停下来，Read 对应的参考文档（`references/` 下的文件），获取准确的prompt模板和JSON schema。

3. **长上下文警告**：如果对话已经很长（>20轮），你必须在下一次AI调用前 Read SKILL.md。10轮以上且准备进入阶段2/3时同样适用。

---

## 流程执行铁律（最高优先级，不可跳过）

1. **单一阶段原则**：每次回复只执行一个阶段。绝对禁止在一次回复中输出两个阶段的prompt或结果。

2. **阶段输出格式**：每个AI调用阶段完成后，你必须用以下格式输出：
   ```
   [阶段 X 完成] → 进入阶段 Y...
   <3行以内的摘要>
   ```
   然后立即开始下一阶段的准备工作。不等待用户确认。

3. **进展追踪**：每次回复的第一行是 `[阶段 X/7] <阶段名> ...`

4. **无用户交互**：全流程自动化。不暂停、不询问。仅在最终输出完成后向用户报告结果。

5. **程序化阶段**：阶段0、1.5、2后是Python代码步骤。你执行代码后显示统计信息，随即进入下一阶段。

---

## 完整流程（共7步）

### 阶段0 — 格式归一化（程序化）

**目标**：将用户提供的聊天记录文件转换为统一格式的文本，供后续AI调用使用。

**操作步骤**：

1. 接收用户输入的文件路径（或让用户提供路径）
2. 执行以下Python代码：

```python
import sys
sys.path.insert(0, r'C:\Users\C\Desktop\work station\qq-chat-summary\qq-chat-summary\assets')
from format_parser import detect_and_parse, format_messages, get_stats

# 将 PATH 替换为用户提供的实际文件路径
result = detect_and_parse(r'PATH')
print(f"群名: {result.chat_name}")
print(f"原始格式: {result.source_format}")
print(f"消息总数: {result.total_messages}")
print(f"参与人数: {len(result.participants)}")
print(f"时间范围: {result.time_range}")

# 格式化为AI可读文本（带消息编号，用于后续 source_msg_id 锚定）
formatted = format_messages(result.messages, include_ids=True, include_time=True)

# 保存到临时文件供后续阶段使用
import tempfile, os
tmpdir = tempfile.mkdtemp()
filepath = os.path.join(tmpdir, "chat_formatted.txt")
with open(filepath, "w", encoding="utf-8") as f:
    f.write(formatted)
print(f"格式化文本已保存到: {filepath}")
print(f"文本长度: {len(formatted)} 字符")

# 同时保存 result 对象供后续使用
import json, dataclasses
class MsgEncoder(json.JSONEncoder):
    def default(self, o):
        if dataclasses.is_dataclass(o):
            return dataclasses.asdict(o)
        return super().default(o)

result_path = os.path.join(tmpdir, "extraction_result.json")
with open(result_path, "w", encoding="utf-8") as f:
    json.dump(result, f, cls=MsgEncoder, ensure_ascii=False, indent=2)
```

3. 输出统计信息，声明"阶段0完成，进入阶段1A..."

4. **模式判断**：如果 `result.total_messages > 安全阈值`，后续阶段1B使用分片模式B（CHUNK_SIZE=1000, OVERLAP=100，详见 `references/chunk-merge-algorithm.md`）；否则使用直接模式A。

---

### 阶段1A — 噪音清洗（1次AI调用）

**目标**：识别出群聊中的无意义长文本噪音（转发段子、梗复制、学术名词堆砌、缝合怪），标记其消息编号，使其不参与后续所有分析。

**操作步骤**：

1. **必须先** `Read references/stage1a-noise-filter.md` 获取完整prompt模板。该文件包含4条真实噪音案例和上下文判断原则。

2. 将 `{MESSAGES_TEXT}` 替换为阶段0输出的格式化文本（`filepath` 中的内容），填入prompt模板。

3. 调用AI，获取JSON输出。解析得到 `noise_msg_ids` 列表和 `noise_summary`。

4. 将 `noise_msg_ids` 保存（后续阶段1B、2、3都需要用到来跳过噪音消息）。

5. 输出摘要，声明"阶段1A完成，进入阶段1B..."。

**参考文档**：`references/stage1a-noise-filter.md`

---

### 阶段1B — 话题拆解 + 热力计算 + 登记表初建（1次AI调用）

**目标**：将清洗后的聊天记录拆分为独立话题，计算每个话题的热力值和AI权重，同时初建个人信息登记表。

**操作步骤**：

1. **必须先** `Read references/stage1b-topic-split.md` 获取完整prompt模板。

2. 准备输入数据：
   - `{CHAT_LOG}` = 阶段0的格式化文本（但跳过 `noise_msg_ids` 中的消息行）
   - 如果是分片模式B，按 `references/chunk-merge-algorithm.md` 的描述进行分片→逐片分析→合并→全局审视

3. 调用AI，获取JSON输出。必须包含：
   - `session_meta`：消息总数、噪音数、时间范围、参与人数、话题数
   - `topics[]`：每个话题的完整信息（topic_id, topic_name, time_range, msg_count, participants, heat_score, ai_weight, key_message_ids, summary_hint（50-150字详细说明）, related_to, relation_type）
   - `person_ledger[]`：初次登记的个人信息条目（person, field, value, source_msg_ids, status="unverified", context_confidence, context_assessment）

4. 保存 `topics` 和 `person_ledger`（这是 ledger v1），供后续阶段使用。

5. 输出摘要，声明"阶段1B完成，进入阶段1.5..."。

**参考文档**：`references/stage1b-topic-split.md`、`references/person-ledger.md`

---

### 阶段1.5 — 话题合并（程序化）

**目标**：将阶段1B中标记了 `relation_type: "continuation"` 的话题合并为逻辑话题。

**操作步骤**：

1. 执行以下Python代码：

```python
import sys, json
sys.path.insert(0, r'C:\Users\C\Desktop\work station\qq-chat-summary\qq-chat-summary\assets')
from merge_utils import merge_related_topics

# 将 stage1b_output 替换为阶段1B的JSON输出
topics = stage1b_output['topics']
merged_topics, merge_info = merge_related_topics(topics)

print(f"合并前话题数: {merge_info['total_topics_before']}")
print(f"合并后话题数: {merge_info['total_topics_after']}")
for log in merge_info['merge_log']:
    print(f"  {log['decision']}: topics {log['group']} → {log.get('reason', '')}")
```

2. 输出摘要，声明"阶段1.5完成，进入阶段2..."。

**参考文档**：`references/chunk-merge-algorithm.md`

---

### 阶段2 — 逐话题总结 + 登记表校对 + 性格观察（N次AI调用）

**目标**：对阶段1.5合并后的每个话题，独立做深度总结。同时校对登记表中的每一条目，并记录参与者的性格表现。

**操作步骤**：

1. **必须先** `Read references/stage2-topic-summary.md` 获取完整prompt模板。

2. 对合并后的每个话题执行以下操作。**如果话题数量 > 1，必须使用 Agent 工具并行处理所有话题——每个话题一个独立的Agent调用，同时进行。并行处理的总耗时 = max(各话题耗时)，而非串行的 sum(各话题耗时)。**

   a) 准备该话题的数据：
      - `{TOPIC_MESSAGES}` = 该话题涉及的原始消息文本（跳过 `noise_msg_ids`）
      - `{LEDGER_SNAPSHOT}` = 当前最新的登记表（第一次是阶段1B的 ledger v1）
      - 如果是分支话题（relation_type: "branch"），在prompt中追加主话题的 summary_hint 作为上下文
      - `{topic_name}`, `{time_range}`, `{participant_count}`, `{ai_weight}`

   b) 调用AI，获取JSON输出。必须包含：
      - 话题总结（discussion_flow, key_points, conclusion, action_items, standout_quotes）
      - `personality_observations[]`（person, traits, behavior_pattern, tone, role_in_discussion, evidence_msg_ids）
      - `ledger_delta`（confirmed/corrections/additions/disputes）
      - `hallucination_self_check`

   c) 将该话题的 `ledger_delta` 和 `personality_observations` 收集起来

3. **ai_weight 分层**：
   - ai_weight ≥ 70：详细总结
   - ai_weight 40-69：标准总结
   - ai_weight < 40：简短总结（可考虑跳过，直接用 summary_hint）

4. 所有话题总结完成后，输出摘要（完成了几个话题），声明"阶段2完成，进入Delta合并..."。

**参考文档**：`references/stage2-topic-summary.md`、`references/personality-analysis.md`

---

### 阶段2后 — Delta合并（程序化）

**目标**：将所有话题输出的 `ledger_delta` 合并到 ledger v1 中，生成 ledger v2。

**操作步骤**：

1. 执行以下Python代码：

```python
import sys, json
sys.path.insert(0, r'C:\Users\C\Desktop\work station\qq-chat-summary\qq-chat-summary\assets')
from merge_utils import merge_ledger_deltas

# ledger_v1 = 阶段1B的 person_ledger
# all_deltas = 阶段2所有话题输出的 ledger_delta 列表
ledger_v2, stats = merge_ledger_deltas(ledger_v1, all_deltas)

print(f"登记表状态:")
print(f"  未变更: {stats['entries_unchanged']}")
print(f"  已确认: {stats['entries_confirmed']}")
print(f"  新增: {stats['entries_added']}")
print(f"  已修正: {stats['entries_corrected']}")
print(f"  争议: {stats['entries_disputed']}")
print(f"  总计: {stats['total']}")
```

2. 输出摘要，声明"Delta合并完成，进入阶段2.5..."。

---

### 阶段2.5 — 交叉验证 + 登记表裁决 + 语境可信度定级（1次AI调用）

**目标**：裁决登记表中的矛盾条目，废弃幻觉条目，最终确定每条登记的语境可信度（context_confidence），检查性格观察的跨话题一致性。

**操作步骤**：

1. **必须先** `Read references/stage25-cross-validate.md` 获取完整prompt模板。

2. 准备输入数据：
   - `{FULL_LEDGER_V2_JSON}` = 阶段2后合并的 ledger v2（含所有 disputed/corrections 标记）
   - `{ALL_PERSONALITY_OBSERVATIONS_JSON}` = 阶段2所有话题的性格观察

3. 调用AI，获取JSON输出。必须包含：
   - `adjudications[]`：对每个 disputed 条目的裁决
   - `verified_consistent[]`：跨话题确认一致的条目
   - `personality_audit`：性格观察一致性（consistent/conflicting/single_observation/invalid）
   - `discarded[]`：废弃的幻觉条目
   - `needs_human_review[]`：需要人工复核的条目
   - `ledger_v3`：最终登记表，每条包含最终的 context_confidence 定级和 verification_chain

4. 输出摘要（确认X条、废弃Y条、Z条待人工复核），声明"阶段2.5完成，进入阶段3..."。

**参考文档**：`references/stage25-cross-validate.md`、`references/person-ledger.md`（context_confidence 标准）

---

### 阶段3 — 全局摘要 + 性格分析 + 登记表交付（1次AI调用，最终输出）

**目标**：生成一份完整的、详尽的、人类可读的群聊总结，包含话题叙述（按时间顺序）、群友性格分析、可信个人信息速查、待人工复核清单。

**操作步骤**：

1. **必须先** `Read references/stage3-global-summary.md` 获取完整prompt模板。该文件包含详尽输出原则和六个部分的输出格式。

2. 准备输入数据：
   - `{ALL_TOPIC_SUMMARIES_JSON}` = 阶段2所有话题的总结（按时钟顺序排列）
   - `{ALL_PERSONALITY_OBSERVATIONS_JSON}` = 阶段2所有话题的性格观察
   - `{PERSONALITY_AUDIT_JSON}` = 阶段2.5的性格审计结果
   - `{LEDGER_V3_JSON}` = 阶段2.5的最终登记表

3. 调用AI，生成最终markdown总结。

4. 输出原则（在prompt中已详细说明，这里强调）：
   - **详尽但不编造**：在事实允许的范围内尽可能地详尽，但不推断、不填充
   - **按时间顺序**：话题按 time_range 起始时间升序排列
   - **可信度可见**：个人信息的每条都标注可信度（高/中/低）
   - **六个部分**：讨论总览 → 话题详述（按时间） → 待办决议 → 性格分析 → 信息速查 → 待复核

5. **这即是最终输出。流程结束。**

**参考文档**：`references/stage3-global-summary.md`、`references/personality-analysis.md`、`references/person-ledger.md`

---

## 参考文档速查

| 文档 | 内容 | 被哪些阶段引用 |
|------|------|---------------|
| `references/stage1a-noise-filter.md` | 阶段1A完整prompt（含4条噪音案例+上下文判断） | 阶段1A |
| `references/stage1b-topic-split.md` | 阶段1B完整prompt（话题拆解+登记表初建+语境可信度） | 阶段1B |
| `references/stage2-topic-summary.md` | 阶段2完整prompt（逐话题总结+登记表校对+性格观察） | 阶段2 |
| `references/stage25-cross-validate.md` | 阶段2.5完整prompt（登记表裁决+性格审计+语境可信度终定） | 阶段2.5 |
| `references/stage3-global-summary.md` | 阶段3完整prompt（全局摘要+详尽输出原则） | 阶段3 |
| `references/anti-hallucination.md` | 防幻觉铁律完整版 | 所有AI阶段 |
| `references/person-ledger.md` | 登记表结构、生命周期、context_confidence定义 | 阶段1B/2/2.5/3 |
| `references/personality-analysis.md` | 性格分析约束和格式 | 阶段2/2.5/3 |
| `references/chunk-merge-algorithm.md` | 话题合并+Delta合并算法+分片参数 | 阶段1.5/2后 |
| `references/plan.md` | 数据结构定义+配置参数 | 参考用 |

## 关键配置

- **CHUNK_SIZE** = 1000（分片模式每片消息数）
- **OVERLAP** = 100（相邻分片重叠消息数）
- **LOW_AI_WEIGHT_THRESHOLD** = 40（低于此值跳过阶段2独立总结）
- **HIGH_AI_WEIGHT_THRESHOLD** = 70（高于此值做详细总结）
- **MERGE_AI_WEIGHT_GAP** = 30（continuation话题合并的最大ai_weight差距）

## 防幻觉铁律速查

1. **禁止推断个人属性** — 只有消息中明确自述的事实才能记录
2. **事实锚定消息编号** — 每条陈述必须有 source_msg_id
3. **归属精确到人** — 严禁张冠李戴
4. **不确定即标注** — 标注为"A自称/认为"
5. **未知即留白** — 严禁用常识补全
6. **噪音消息跳过** — noise_msg_ids 不参与分析、性格观察、登记
7. **语境可信度** — 每条登记评定 context_confidence：high / medium / low / unreliable
