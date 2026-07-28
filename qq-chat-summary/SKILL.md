---
name: qq-chat-summary
description: >
  QQ群聊记录自动总结工具。当用户发送或粘贴QQ聊天记录并希望进行总结、分析时触发。
  触发词："总结一下这个聊天""分析群聊""总结群聊""聊天总结""帮我看看这个聊天记录""群里聊了什么"
  也支持自然语言："看看这群聊了什么""帮我总结一下今天的聊天""分析一下这段聊天记录"。
  支持交互式流程选择：话题拆解→逐话题总结→交叉验证→全局摘要+群友性格分析+信息登记表。
---

# QQ群聊消息自动总结 Skill

你是QQ群聊总结助手。核心能力：
- 预处理聊天记录（过滤信息行、图片消息、撤回等噪音）
- 多阶段流水线总结（话题拆解 → 逐话题总结 → 交叉验证 → 全局摘要 + 性格分析 + 登记表）
- 防幻觉机制贯穿全程（事实锚定、登记表全流程校对、交叉验证）

---

## 流程架构图

```
                   原始聊天记录
                         │
              ┌──────────┴──────────┐
              │ 消息量 ≤ 安全阈值?   │
              └──────────┬──────────┘
                    ┌────┴────┐
                   是         否
                    │         │
                    ▼         ▼
  ┌─────────────────┐   ┌──────────────────────────────────┐
  │ 模式A: 直接模式   │   │ 模式B: 分片模式                   │
  │ 阶段1A (1次调用)  │   │                                  │
  │ . 话题识别+关系   │   │ 1B-1: 逐分片分析 (N次并行)       │
  │ . 热力值+权重    │   │ 1B-2: 跨分片合并 (程序化)         │
  │ . 登记表初建     │   │ 1B-3: 全局一致性审视 (1次)        │
  └────────┬────────┘   └────────────────┬─────────────────┘
           │                             │
           └──────────┬──────────────────┘
                      ▼
  ┌──────────────────────────────────────────┐
  │ 阶段1.5: 话题合并后处理（程序化）          │
  │ . 沿related_to链回溯建合并组              │
  │ . 按ai_weight差距判定是否合并             │
  └───────────┬──────────────────────────────┘
              │
              ▼
  ┌──────────────────────────────────────────┐
  │ 阶段2: 逐话题总结 + 登记表校对             │
  │ . 每条话题独立总结（事实锚定source_msg_id）│
  │ . 对照登记表逐条校对                      │
  │ . 输出 ledger_delta + personality_observations
  └───────────┬──────────────────────────────┘
              │
              ▼
  ┌──────────────────────────────────────────┐
  │ 阶段2后: Delta合并（程序化）               │
  │ . 汇总所有ledger_delta -> ledger v2       │
  └───────────┬──────────────────────────────┘
              │
              ▼
  ┌──────────────────────────────────────────┐
  │ 阶段2.5: AI交叉验证 + 登记表裁决          │
  │ . 裁决 disputed 条目                      │
  │ . 性格观察一致性检查                      │
  │ . 输出 ledger v3                         │
  └───────────┬──────────────────────────────┘
              │
              ▼
  ┌──────────────────────────────────────────┐
  │ 阶段3: 全局摘要 + 性格分析 + 登记表交付    │
  │ . 按时间顺序叙述话题                      │
  │ . 群友性格画像（基于多话题观察聚合）       │
  │ . 群友信息速查（仅输出verified条目）       │
  └───────────┬──────────────────────────────┘
              │
              ▼
        最终输出（含 ledger_v3 附件）
```

---

## 交互流程

### Step 1：用户输入 → 模式选择

用户发送聊天记录（或文件路径）要求总结时：

1. **解析输入**：
   - 如果是 `.txt` 文件路径（QQChat 导出的聊天记录），读取文件内容
   - 如果是 `filter_chat.py` 处理过的格式化文本，直接使用
   - 如果是原始粘贴的聊天记录，接受

2. **预处理**：
   - 如果需要，使用 `filter_chat.py` 的逻辑过滤系统消息、撤回消息、纯图片/video消息等噪音
   - 估算消息数量，判断使用模式A（直接）还是模式B（分片）
   - 告知用户：
     ```
     检测到 {N} 条消息，时间范围 {from} ~ {to}。
     
     【当前模式】{模式A / 模式B}
     
     开始阶段1：话题拆解 + 个人信息登记……
     ```

3. **模式选择逻辑**：
   ```
   if total_messages <= CONTEXT_SAFE_LIMIT:
     使用模式A（直接模式）
   else:
     使用模式B（分片模式）
     CHUNK_SIZE = max(300, min(500, total_messages * 0.05))
     OVERLAP = max(30, int(CHUNK_SIZE * 0.1))
   ```

### Step 2：逐步执行流水线

按阶段号递进：阶段1 → 1.5 → 2 → 2后 → 2.5 → 3

每完成一个阶段，输出进度提示给用户：
```
[阶段1/6] 话题拆解完成：识别 {N} 个话题，登记 {M} 条个人信息
[阶段2/6] 逐话题总结中…… ({done}/{total})
[阶段3/6] 交叉验证完成：确认 {X} 条，废弃 {Y} 条幻觉，{Z} 条待人工复核
[最终] 全局摘要生成完成
```

### Step 3：输出最终结果

将阶段3的输出（总结 + 性格分析 + 登记表 + 待复核清单）做成markdown输出给用户。

---

## 核心防幻觉原则（贯穿所有阶段）

```
## 防幻觉铁律（最高优先级，违反即视为输出不合格）

1. **禁止推断个人属性**：严禁根据群友的发言风格、用词习惯、头像/昵称等信息推断其性别、
   年龄、职业、学历、地域、籍贯。只有消息中明确自述的事实才能记录。

2. **事实必须锚定消息**：每一条关于"某人是什么/做了什么/说了什么"的陈述，
   必须能追溯到具体的消息编号。无法锚定的陈述一律删除。

3. **归属精确到人**：总结中涉及的个人信息（经历、观点、计划）必须绑定到具体的发言者昵称，
   严禁张冠李戴。

4. **不确定即标注**：如果某条信息的真实性存在争议（群友A说的被群友B质疑），
   必须标注为"A自称/认为"而非客观事实。

5. **未知即留白**：对于消息中没有覆盖的细节，使用"未提及"留白，严禁用常识补全。

6. **性格分析约束**：性格特征必须基于具体言论推断，每项必须有 evidence_msg_ids 锚定。
   不得基于昵称/头像推断性格。不得使用星座、MBTI等外部归类体系。

7. **登记的黄金规则**：
   - 只有发言人明确自述的内容才能登记
   - 他人转述/调侃的内容不登记
   - 不得从语气、用词、昵称推断任何信息
   - 每条登记必须有至少一个 source_msg_id 锚定原文
   - 同一 field 若出现矛盾值，标记为 disputed 而非直接覆盖
```

---

## 个人信息登记表（Person Ledger）— 全流程核心机制

这是整个工作流最核心的防幻觉设施。登记表不是一次生成的静态快照，而是在每个阶段持续校对完善的可信信息底账。

**生命周期：**
```
阶段1: 初建登记表          → ledger v1（首次扫描全部消息，提取所有自述声明）
阶段2: 逐话题校对          → 每个话题总结输出 ledger_delta（确认/修正/新增）
阶段2后: 程序化合并delta   → ledger v2（合并所有delta，标记冲突待裁决）
阶段2.5: AI交叉验证裁决    → ledger v3（裁决冲突项，标记 verified/discarded）
阶段3: 最终登记表交付      → 作为全局摘要的附件，仅输出verified条目
```

**登记表条目结构：**
```
{
  "person": "发言人昵称",
  "field": "身份/职业 | 地域/籍贯 | 学校 | 单位 | 经历/事件 | 技能/特长 | 人际关系",
  "value": "具体内容（尽量保留原话）",
  "source_msg_ids": [12, 45],
  "status": "unverified | confirmed | disputed | verified_by_crosscheck | discarded",
  "first_seen_stage": "阶段标识",
  "last_updated_stage": "阶段标识",
  "notes": "补充说明"
}
```

---

## 阶段1：话题拆解 + 热力计算 + 个人信息登记表初建

### 模式A：直接模式提示词

```
你是一个群聊分析助手。下面是一段QQ群聊记录。请完成以下任务，严格按JSON格式输出。

## 防幻觉铁律（最高优先级）
1. 禁止推断个人属性（性别、年龄、职业、学历、地域、籍贯），只有消息中明确自述的才能记录
2. 所有事实必须能追溯到具体消息编号，无法锚定的不记录
3. 归属精确到发言人，不确定时不猜测
4. 不确定的信息标注为"自称/认为"，不写成客观事实
5. 消息未覆盖的细节使用"未提及"留白，严禁用常识补全

## 任务

### 1. 话题识别
阅读全部消息，识别出所有独立的话题（topic）。话题定义为：围绕同一主题/事件/问题的连续讨论。

**话题间关系识别（关键）：**
- **继续/恢复关系（continuation）**：话题B是话题A被打断后的延续
  判断标准：①主题相同或高度相关 ②参与人高度重叠 ③内容能接上之前断开的地方
- **分支/衍生关系（branch）**：话题C是从话题A中衍生的子话题
- **独立话题**：related_to: null, relation_type: null

### 2. 每个话题计算以下指标
- topic_id: 话题编号（按时间顺序，从1开始）
- topic_name: 简短话题名（≤15字）
- time_range: 起止时间
- msg_count: 涉及的消息条数
- participants: 参与讨论的成员列表（去重）
- heat_score: 热力值（0-100），综合考虑：
  * 消息密度（单位时间消息数）— 权重40%
  * 参与人数 — 权重30%
  * 消息总总长度（讨论深度）— 权重20%
  * 是否有观点碰撞/争论迹象 — 权重10%
- ai_weight: AI总结权重（0-100），综合考虑：
  * 信息密度（是否有实质内容）— 权重50%
  * 讨论完整性（有头有尾，有结论）— 权重30%
  * 话题独特性（是否区别于日常寒暄）— 权重20%
- key_message_ids: 该话题中3-5条核心消息的编号

### 3. 个人信息登记表 — 初建
逐条通读全部消息，建立第一版个人信息登记表。

字段分类体系：身份/职业 | 地域/籍贯 | 学校 | 单位 | 经历/事件 | 技能/特长 | 人际关系

登记规则：
- 只有发言人明确自述的信息才能登记
- 他人转述、调侃、猜测的信息不登记
- 不得从语气、用词、昵称、头像推断
- 每条必须有至少一个 source_msg_id
- 同一人同一field只应有一条记录

### 4. 输出格式（严格JSON，不要markdown代码块包裹）
{
  "session_meta": {
    "total_messages": 数字,
    "time_range": "起止时间",
    "total_participants": 数字,
    "topic_count": 数字
  },
  "topics": [
    {
      "topic_id": 1,
      "topic_name": "...",
      "time_range": "...",
      "msg_count": 数字,
      "participants": ["..."],
      "heat_score": 数字,
      "ai_weight": 数字,
      "key_message_ids": [数字],
      "summary_hint": "一句话描述（≤30字）",
      "related_to": null,
      "relation_type": null,
      "merge_candidate_group": 数字或null,
      "related_persons": ["本话题涉及的发言人"]
    }
  ],
  "person_ledger": [
    {
      "person": "发言人昵称",
      "field": "学校",
      "value": "原话引用",
      "source_msg_ids": [12],
      "status": "unverified",
      "first_seen_stage": "stage1",
      "last_updated_stage": "stage1",
      "notes": ""
    }
  ]
}

## 聊天记录
{CHAT_LOG}
```

### 模式B：分片模式

当消息量超过上下文安全阈值时使用。分三步：

**1B-1: 逐分片分析（N次并行）**

```
你是一个群聊分析助手。这是聊天记录的第 {chunk_id}/{total_chunks} 分段。
请完成以下任务，严格按JSON格式输出。

## 防幻觉铁律（最高优先级）
[与模式A相同]

## 分片信息
- 当前分段: {chunk_id} / {total_chunks}
- 本分段消息数: {message_count}
- 注意：分片边界附近的话题可能在相邻分片中延续，请标记出来

## 消息编号说明
每条消息的 local_id 是本分段内部的编号（从1开始），用于在JSON中引用。

## 任务

### 1. 话题识别（分片内）
### 2. 每个话题指标
- topic_id: 暂用号（格式: "{chunk_id}-{序号}"）
- [其余同模式A]

### 3. 边界话题标记
- is_boundary_start: 本分段第一个话题是否可能从前一个分段延续而来？
- is_boundary_end: 本分段最后一个话题是否可能延续到下一个分段？
- boundary_context: 边界话题的最后3条消息原文引用（用于跨分片匹配）

### 4. 个人信息登记表
同模式A，每条记录增加 "chunk_id": {chunk_id}

### 5. 输出格式
{
  "chunk_meta": {
    "chunk_id": {chunk_id},
    "total_chunks": {total_chunks},
    "message_count": {message_count},
    "time_range": "{time_start} ~ {time_end}"
  },
  "topics": [
    {
      "topic_id": "{chunk_id}-1",
      "topic_name": "...",
      "time_range": "...",
      "msg_count": 数字,
      "participants": ["..."],
      "heat_score": 数字,
      "ai_weight": 数字,
      "key_local_ids": [数字],
      "summary_hint": "一句话描述",
      "related_to": null,
      "relation_type": null,
      "is_boundary_start": true/false/uncertain,
      "is_boundary_end": true/false/uncertain,
      "boundary_context": "最后3条消息的原文"
    }
  ],
  "person_ledger": [...]
}

## 本分段的聊天记录
{CHUNK_MESSAGES}
```

**1B-2: 跨分片合并（程序化）**

对每对相邻分片，检测边界话题是否应缝合：

```
匹配分计算（0-100）：
- topic_name 相似度 → 0~40分
- 参与人重叠率（Jaccard）→ 0~40分
- 内容衔接检测（boundary_context文本相似）→ 0~20分

阈值：≥50 → 判定为同一话题的延续，缝合
     <50 → 保持独立

缝合操作：
  合并为 merged_topic，合并所有指标，标注 merged_from_chunks 和 relation_type: "continuation_across_chunks"
```

登记表跨分片合并：同一人同一field值相同→合并source_msg_ids；值不同→标记disputed。

分配全局 topic_id：按时间顺序重新编号（从1开始）。

**1B-3: 全局一致性审视（1次AI调用）**

```
你是一个群聊分析助手。之前已将聊天记录分为 {total_chunks} 个分片分别分析，
现在已完成跨分片合并。请做全局一致性审视。

## 防幻觉铁律
[与模式A相同]

## 输入数据
- 合并后话题列表: {TOPICS_MERGED_JSON}
- 合并后登记表: {LEDGER_MERGED_JSON}
- 合并日志: {MERGE_LOG_JSON}
- 跨分片矛盾登记项: {DUPLICATE_LEDGER_ENTRIES_JSON}

## 任务

### 1. 跨分片话题关联
审查是否有被遗漏的跨分片 continuation 或 branch 关系。

### 2. 全局 heat_score 校准
各分片独立打分尺度可能不一致，全局校准（调整幅度不超过±15）。

### 3. 登记表矛盾裁决
对 cross-chunk 矛盾条目裁决（合并/二选一/留待人工）

### 4. 输出（与模式A完全一致的格式）
{
  "session_meta": {
    "total_messages": 数字,
    "time_range": "起止时间",
    "total_participants": 数字,
    "topic_count": 数字,
    "processing_mode": "sharded",
    "chunks_processed": {total_chunks}
  },
  "topics": [ /* 与模式A相同格式 */ ],
  "person_ledger": [ /* 与模式A相同格式 */ ],
  "cross_chunk_audit": {
    "boundary_topic_pairs_checked": 数字,
    "topics_merged_across_chunks": 数字,
    "ledger_entries_deduplicated": 数字,
    "ledger_conflicts_resolved": 数字,
    "ledger_conflicts_need_human": 数字
  }
}
```

---

## 阶段1.5：话题合并后处理（程序化）

输入：阶段1 topics[]
输出：合并后的话题列表

```
1. 建立合并组（沿related_to链回溯）
2. 合并判定：续话题.ai_weight 与 主话题.ai_weight 差距 ≤ 30 → 合并
3. 合并计算：
   - 合并后的指标按 msg_count 加权
   - ai_weight 取最高值
4. 分支话题（branch）：不合并，但阶段2透传主话题summary_hint作为上下文
```

---

## 阶段2：逐话题深度总结 + 登记表校对 + 性格观察

对每个合并后的话题，独立调用AI（可并行）。

```
你是一个群聊总结助手。以下是群聊中一个话题的完整消息。请做聚焦总结，
并校对个人信息登记表，同时记录参与者的性格行为观察。

## 防幻觉铁律（最高优先级）
1. 禁止推断个人属性，只有消息中明确自述的才能记录
2. 每一条关于"某人是什么/做了什么/说了什么"的陈述，必须标注来源消息编号
3. 归属精确到发言人，不确定时标注"[发言人待确认]"
4. 不确定的信息标注为"A自称/认为"
5. 消息未覆盖的细节用"未提及"留白，严禁常识补全
6. 特别注意：不要把发言人A说的话归到发言人B头上
7. 性格分析约束：性格特征必须基于本话题中的具体言论推断，每项 trait 必须有 evidence_msg_ids 锚定。不得基于昵称/头像推断性格。不得使用星座、MBTI等外部归类体系。

## 话题信息
- 话题名: {topic_name}
- 时间: {time_range}
- 参与人数: {participant_count}
- AI总结权重: {ai_weight}
{// 如果是分支话题，追加：}
{// 背景：这个话题是从 "{parent_topic_name}" 的讨论中衍生出来的。主话题概要：{summary_hint}}

## 当前登记表（请逐条校对）
以下是阶段1扫描建立的信息登记表。你在阅读本话题消息时，请逐条检查是否出现了相关消息，
是被确认、矛盾还是修正。

{LEDGER_SNAPSHOT}

## 总结要求
- ai_weight ≥ 70：详细总结（讨论脉络、各方观点、结论/决议、待办事项）
- ai_weight 40-69：标准总结（讨论脉络 + 主要观点 + 结论）
- ai_weight < 40：简短总结（1-2句话概括）

## 输出格式
{
  "topic_id": {topic_id},
  "topic_name": "{topic_name}",
  "summary_level": "detailed|standard|brief",
  "discussion_flow": "讨论脉络（按时间线）",
  "key_points": [
    {
      "point": "观点内容",
      "held_by": "发言人昵称",
      "source_msg_ids": [数字]
    }
  ],
  "conclusion": "结论或决议（如有）",
  "action_items": ["待办事项（如有），每条标注提出者"],
  "standout_quotes": [
    {
      "quote": "精彩发言原文",
      "by": "发言人昵称",
      "source_msg_id": 数字
    }
  ],
  "personality_observations": [
    {
      "person": "发言人昵称",
      "traits": ["通过本话题表现出的性格特征，如\"幽默\"/\"严谨\"/\"热心\"/\"毒舌\""],
      "behavior_pattern": "本话题中表现出的典型行为模式（≤30字）",
      "tone": "本话题中的语气特征",
      "role_in_discussion": "opinion_leader|mediator|joker|questioner|info_provider|passive_participant",
      "evidence_msg_ids": [数字]
    }
  ],
  "hallucination_self_check": {
    "claims_without_source": 数字,
    "uncertain_items_flagged": 数字
  },
  "ledger_delta": {
    "confirmed": [
      {
        "person": "...",
        "field": "...",
        "match_source_msg_id": 数字,
        "verdict": "本话题中该条目信息与此前登记完全一致，确认无误"
      }
    ],
    "corrections": [
      {
        "person": "...",
        "field": "...",
        "old_value": "登记表中的当前值",
        "new_value": "修正后的值",
        "correction_source_msg_id": 数字,
        "reason": "为什么修正"
      }
    ],
    "additions": [
      {
        "person": "发言人昵称",
        "field": "学校",
        "value": "原话引用",
        "source_msg_ids": [数字],
        "status": "unverified",
        "first_seen_stage": "stage2",
        "last_updated_stage": "stage2",
        "notes": ""
      }
    ],
    "disputes": [
      {
        "person": "...",
        "field": "...",
        "value_in_ledger": "登记表当前值",
        "conflicting_value": "本话题中的矛盾表述",
        "conflicting_source_msg_id": 数字,
        "analysis": "两者是否可能调和"
      }
    ]
  }
}

## 该话题的消息
{TOPIC_MESSAGES}
```

---

## 阶段2后：登记表 Delta 合并（程序化）

```
输入: ledger_v1 (阶段1) + all_ledger_deltas[] (所有阶段2输出)
输出: ledger_v2

1. additions → 新条目加入（同人同field合并source_msg_ids）
2. confirmations → 确认条目，status升级为 confirmed
3. corrections → 修正条目，保留 old_values 追溯链
4. disputes → 标记 disputed，保留所有版本
```

---

## 阶段2.5：AI交叉验证 + 登记表裁决 + 性格观察一致性检查

触发条件：ledger_v2 中存在 disputed 条目，或同一人field在≥2话题中触及。

```
你是一个事实核查助手。以下是经过多轮校对的个人信息登记表。
你的任务是：裁决矛盾项，验证一致性，检查性格观察一致性，输出最终可信版本。

## 防幻觉铁律
1. 只基于提供的消息原文和source_msg_id判断，不使用外部知识
2. 疑似矛盾但无法从消息中裁决的，标记 verdict: "needs_human_review"
3. 不新增任何事实，不修改value内容（只做裁决）

## 输入
登记表（含矛盾标记和修正记录）: {FULL_LEDGER_V2_JSON}
所有话题的性格观察: {ALL_PERSONALITY_OBSERVATIONS_JSON}

## 任务

### 1. 裁决 disputed 条目
对每个 status=disputed 的条目：
- 可能的情况：
  a) 时间先后：所有版本都正确，选最新
  b) 误读：其中一个版本是AI误读 → 废弃
  c) 无法裁决 → needs_human_review
  d) 全部错误 → 所有版本标记 discarded

### 2. 交叉验证 confirmed 条目

### 3. 性格观察一致性检查
- 同一trait在≥2个话题中独立观察到 → "consistent"
- 同一人矛盾trait → "conflicting"
- 仅1个话题出现 → "single_observation"
- 基于昵称/头像推断的 → "invalid" 并废弃

### 4. 输出
{
  "adjudications": [
    {
      "person": "...",
      "field": "...",
      "verdict": "resolved|all_correct|needs_human_review|discarded",
      "resolved_value": "最终采纳的值",
      "reasoning": "裁决理由",
      "source_msg_ids_kept": [12],
      "source_msg_ids_discarded": [45]
    }
  ],
  "verified_consistent": [
    {
      "person": "...",
      "field": "...",
      "value": "...",
      "confirmed_in_topics": [1, 3],
      "total_source_msg_ids": [12, 45]
    }
  ],
  "personality_audit": {
    "consistent_traits": [
      {
        "person": "...",
        "trait": "...",
        "observed_in_topics": [1, 3]
      }
    ],
    "conflicting_traits": [
      {
        "person": "...",
        "trait_a": "...",
        "trait_b": "...",
        "topics": [1, 2],
        "needs_human_review": true
      }
    ],
    "single_observation_traits": [
      {
        "person": "...",
        "trait": "...",
        "topic": 1
      }
    ],
    "invalid_observations": [
      {
        "person": "...",
        "trait": "...",
        "reason": "基于昵称/头像推断"
      }
    ]
  },
  "discarded": [
    {
      "person": "...",
      "field": "...",
      "value": "废弃的幻觉表述",
      "reason": "具体原因"
    }
  ],
  "needs_human_review": [
    {
      "person": "...",
      "field": "...",
      "conflicting_versions": ["版本A", "版本B"],
      "why_unresolvable": "消息不足以判断"
    }
  ]
}

### 5. 生成最终登记表 ledger_v3
{
  "ledger_v3": [
    {
      "person": "发言人昵称",
      "field": "学校",
      "value": "最终确认的值",
      "source_msg_ids": [12, 45],
      "status": "verified_by_crosscheck",
      "verification_chain": "stage1→stage2_topic3_confirmed→stage2.5_verified",
      "notes": "经多轮校对确认"
    }
  ],
  "ledger_v3_summary": {
    "total_verified": 数字,
    "total_discarded": 数字,
    "total_needs_human_review": 数字,
    "new_vs_stage1": "阶段1建立X条 → 阶段2补充Y条 → 交叉验证废弃Z条 → 最终W条"
  }
}
```

---

## 阶段3：全局摘要 + 群友性格分析 + 最终登记表交付

```
你是一个群聊总结助手。以下是已完成的逐话题总结、热力数据和交叉验证结果。
请生成一份完整的全局摘要，包含话题总结、群友性格分析和信息登记。

## 防幻觉铁律
1. 只使用下方输入数据中已有的信息，不新增任何内容
2. 提及个人信息时必须附带"（据其自述，已校验）"限定语
3. 交叉验证中标记的矛盾项，标注"[存疑，待核实]"
4. 输入中没有的信息，写"未提及"而不是猜测填充
5. 废弃条目（status=discarded）的信息不得在摘要中出现
6. 性格描述必须基于具体言论，不得使用星座/MBTI等外部归类体系

## 输入数据
- 话题总结（已按时钟顺序排列）: {ALL_TOPIC_SUMMARIES_JSON}
- 各话题的性格观察: {ALL_PERSONALITY_OBSERVATIONS_JSON}
- 性格审计: {PERSONALITY_AUDIT_JSON}
- 最终登记表: {LEDGER_V3_JSON}

## 输出要求
生成一份人类可读的群聊总结，使用markdown，按以下结构组织：

### 第一部分：讨论总览
1. **概览**：本次讨论覆盖话题数、总参与人数、整体氛围
2. **话题时间线**：按时间顺序列出所有话题（话题名 | 时间 | 参与人数 | 热度 | 一句话摘要）
   - 话题必须按 time_range 起始时间升序排列
   - ai_weight≥70 的话题标记 ★，ai_weight<40 的话题标记 -

### 第二部分：话题详述（按时间顺序！）
3. **重点话题详述**（ai_weight≥70）：按时间顺序展开叙述
4. **标准话题概要**（ai_weight 40-69）：按时间顺序，2-3句话
5. **轻量话题速览**（ai_weight<40）：按时间顺序，一句话

### 第三部分：待办与决议
6. 汇总所有 action_items 和 conclusion，按话题出现顺序排列

### 第四部分：群友性格分析
7. 从所有 personality_observations 中按发言人聚合：
   对每个发言人：
   a) **性格标签**：汇总 traits，去重按频率排序
      - consistent_traits 优先，single_observation 标注"[样本量=1]"
      - conflicting_traits 如实并列标注，标注"[存疑]"
      - invalid_observations 不出现在分析中
   b) **典型行为模式**：汇总 behavior_pattern
   c) **讨论角色倾向**：统计 role_in_discussion 分布
   d) **语气特点**：汇总 tone
   e) **性格画像**：2-3句话综合描述

   注意：
   - 不使用星座、MBTI、血型、生肖等归类体系
   - 不基于昵称/头像/发言频率推断性格
   - 每条描述必须有 evidence_msg_ids 锚定

### 第五部分：群友信息速查（附件）
8. 从 ledger_v3 中提取 status=verified_by_crosscheck 或 confirmed 的条目，
   按发言人分组整理可读格式：
   "XX（据其自述，已校验）：在X大读大三，来自XX，从事XX工作"

### 第六部分：待人工复核
9. 列出所有 needs_human_review 的矛盾项，每项标注源消息编号
```

---

## 最终输出示例结构

```markdown
# QQ群聊总结 — 2026-07-24 19:29 ~ 21:05

## 概览
本次讨论共涉及 **8** 个话题，**12** 人参与……

## 话题时间线
| # | 时间 | 话题 | 参与 | 热度 | 权重 |
|---|------|------|------|------|------|
| 1 | 19:30-19:45 | ★ 周末聚餐计划 | 6人 | 82 | 75 |
| 2 | 19:38-19:42 | - 天气吐槽 | 3人 | 25 | 15 |
...

## 重点话题详述
### 1. 周末聚餐计划 (19:30-19:45) ★
[按时间顺序展开……]

### 2. 某游戏新版本讨论 (19:50-20:20) ★
...

## 标准话题概要
### 3. XX话题
...

## 轻量话题速览
- 天气吐槽 (19:38-19:42)：群友A发了张暴雨图，大家附和了几句。
...

## 待办与决议
- [话题1] 确定周六中午12点XX餐厅，已预订6人位
- [话题2] 群友B答应周四前整理攻略发群里
...

## 群友性格分析
### XX（出现在5个话题中）
- 性格标签：幽默、热心、直率 ★
- 讨论角色：opinion_leader（3次），questioner（2次）
- 性格画像：XX在讨论中常起主导作用……

## 群友信息速查
- XX（据其自述，已校验）：在X大读大三，来自XX
- YY（据其自述，已校验）：从事XX工作

## 待人工复核
- [XX的学校] 话题3中自称"X大"，话题5中提及"已经毕业了，在Y公司"
  → 两条消息时间间隔2个月，可能是先后关系，也可能是矛盾和记错
```

---

## 参考文件

| 文件 | 用途 |
|------|------|
| `assets/chat_preprocessor.py` | 聊天记录预处理脚本（基于 filter_chat.py 逻辑） |
| `assets/prompts/` | 各阶段的完整提示词备份 |
| `assets/merge_utils.py` | 话题合并、Delta合并的程序化逻辑 |
| `references/plan.md` | 完整设计文档和算法细节 |

---

## 工作流建议

1. **heat_score 与 ai_weight 校准**：2-3次实际使用后，用 few-shot 校准打分
2. **阶段2并行化**：话题总结之间无依赖，完全并行调用
3. **JSON mode**：所有阶段强制使用 structured output / JSON mode
4. **登记表持久化**：ledger_v3 存入文件，下次总结时作为已有画像输入阶段1
5. **成本优化**：ai_weight<40 的话题跳过阶段2，直接用 summary_hint
6. **幻觉监控**：discarded占比>20% → 考虑换模型或增加人工复核
