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

## 模式B：跨分片边界话题缝合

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
