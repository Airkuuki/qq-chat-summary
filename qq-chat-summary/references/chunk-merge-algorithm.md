# 话题合并 + Delta合并 — 算法说明

## 阶段1.5：话题合并（程序化）

输入：阶段1B输出的 topics[]，输出：合并后的 topics[]

### 合并规则

```
1. 建立合并组（沿related_to链回溯）
2. 合并判定：续话题.ai_weight 与 主话题.ai_weight 差距 ≤ 30 → 合并
3. 合并计算：
   - heat_score: 按 msg_count 加权平均
   - ai_weight: 取最高值
   - participants: 去重并集
   - time_range: 最早开始 ~ 最晚结束
4. 分支话题（branch）：不合并，但阶段2透传主话题 summary_hint 作为上下文
```

### 相关代码

`assets/merge_utils.py` — `merge_related_topics()`

---

## 阶段2后：Delta合并（程序化）

输入：阶段1B person_ledger + 所有阶段2输出的 ledger_delta，输出：ledger v2

### 合并规则

```
1. additions → 新条目加入（同人同field合并source_msg_ids）
2. confirmations → 确认条目，status升级为 confirmed
3. corrections → 修正条目，保留 old_values 追溯链
4. disputes → 标记 disputed，保留所有版本
```

### 相关代码

`assets/merge_utils.py` — `merge_ledger_deltas()`

---

## 模式B：分片并行处理

当消息量超过安全阈值时启用。分三个阶段，其中阶段1B-1是并行化的核心。

### 流程总览

```
原始消息列表（如 10000 条）
  ↓
分片预处理：
  · 按 CHUNK_SIZE=1000 切成 10 个分片
  · 相邻分片 OVERLAP=100 条消息重叠
  · 每个分片内的消息从 1 开始局部编号（local_id）
  · 同时保留全局编号（global_id）
  ↓
阶段1B-1：逐分片分析 — 全部10个分片并行调用AI ★
  · 每个分片独立分析，互不依赖
  · 使用 Agent 工具，同时分发10个Agent，每个处理一个分片
  · 每个Agent执行相同的prompt模板（参照 stage1b-topic-split.md 的分片版本）
  · 输出：分片内话题列表 + 边界标记 + 分片内登记表
  ↓
阶段1B-2：跨分片合并（程序化）
  · 相邻分片边界话题缝合
  · 登记表跨分片合并（去重/标记disputed）
  · 分配全局 topic_id
  ↓
阶段1B-3：全局一致性审视（1次AI调用）
  · 跨分片话题关联补漏
  · 全局 heat_score 校准
  · 登记表矛盾裁决
```

### 分片并行处理的关键规则

1. **所有分片必须并行处理，而非串行**：每个分片的分析是一个独立的AI调用，分片之间没有依赖关系。串行处理会导致总耗时 = N × 单分片耗时，并行处理的总耗时 = max(各分片耗时)。

2. **每个分片使用相同的prompt模板**：但 `{chunk_id}` 和 `{total_chunks}` 变量不同，让AI知道自己处理的是哪个分片。

3. **分片内消息使用 local_id 编号**：从1开始。跨分片合并时，local_id 仅用于分片内引用，最终全局 topic 中使用 global_id。

4. **重叠区域是缝合的关键**：相邻分片重叠100条消息。如果话题A从分片3的尾部跨到分片4的头部，分片3能看到话题A的结尾，分片4能看到话题A的续谈，两者标记 `is_boundary_start/end`，合并阶段通过匹配分缝合。

### 跨分片边界话题缝合

相邻分片 (chunk_i, chunk_{i+1}) 的边界话题匹配：

```
匹配分（0-100）= topic_name相似度(0-40) + 参与人重叠率(0-40) + 内容衔接(0-20)
阈值 ≥ 50 → 缝合为同一话题
```

## 相关配置参数

| 参数 | 值 | 说明 |
|------|-----|------|
| CHUNK_SIZE | 1000 | 分片模式每片消息数 |
| OVERLAP | 100 | 相邻分片重叠消息数 |
| MERGE_AI_WEIGHT_GAP | 30 | continuation话题合并的ai_weight最大差距 |
