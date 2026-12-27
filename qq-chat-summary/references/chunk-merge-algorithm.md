# 话题合并 + Delta 合并 + 分片算法说明

所有程序化步骤均已封装在 `assets/pipeline.py` 与 `assets/merge_utils.py` 中，无需手写内联 Python 代码。

## 阶段 1.5：话题合并（`pipeline.py merge-topics`）

输入：`1B_3_reviewed_topics.json`（分片模式优先）或 `1B_session_output.json`（直接模式）；输出：`1_5_merged_topics.json`。

### 算法规则（`assets/merge_utils.py` — `merge_related_topics()`）

1. **两遍分组 + 孤儿/成环保护**：
   - 第一遍收集所有非 `continuation` 根话题。
   - 第二遍沿 `related_to` 链将 `continuation` 归入根组；若遇到**不存在的父 ID** 或**循环引用**，不再静默丢弃，而是保留为独立话题并在 `merge_log` 记录 `orphan_kept` / `cycle_broken`。
2. **合并判定**：续话题与主话题 `ai_weight` 差距 ≤ `max_ai_weight_gap`（默认 30）才合并，否则保持分离。
3. **合并计算**：
   - `heat_score`：按 `msg_count` 加权平均
   - `ai_weight`：取最大值
   - `participants` / `related_persons`：保持顺序去重（`dict.fromkeys`）
   - `time_range`：解析后的最早开始 ~ 最晚结束
   - `msg_ids` / `msg_ranges`：合并去重/融合相邻区间
4. **按时间排序并重映射 `related_to`**：
   - 全部合并结果按起始时间排序后重新分配 `topic_id = 1..N`。
   - 同步重映射保留下来的 `branch` 与未合并 `continuation` 话题的 `related_to`（若指向被合并的续话题，则改指向其合并后的主话题新 ID）。
5. **分支话题（`branch`）**：不合并，由 `pipeline.py prepare-2` 将主话题 `summary_hint` 注入 `parent_topic_hint` 透传给阶段 2。

### 调用方式

```bash
python "<SKILL_DIR>/assets/pipeline.py" merge-topics --upload-dir "<UPLOAD_DIR>" [--max-gap 30]
```

---

## 阶段 2 后：Delta 合并（`pipeline.py merge-deltas`）

输入：登记表 v1（优先 `1B_3_reviewed_topics.json`，否则 `1B_session_output.json`）+ 全部 `2_topic_*_output.json`（按整数 `topic_id` 排序）；输出：`2_post_ledger_v2.json`。

### 算法规则（`assets/merge_utils.py` — `merge_ledger_deltas()`）

1. **`additions`**：新 `(person, field)` 直接加入；若已存在，合并 `source_msg_ids`，并比较标准化后的 `value`——**若值不同则写入 `disputed_versions` 并置 `status="disputed"`**，不再静默忽略冲突。
2. **`confirmed`**：追加 `match_source_msg_id`；仅当原状态为 `unverified` 时升级为 `confirmed`（不覆盖 `disputed`）。
3. **`corrections`**：保留 `old_values` 追溯链；若原条目已处于 `disputed`，不覆盖原 `value` 与状态，而是把修正值写入 `disputed_versions` 交阶段 2.5 裁决。安全处理缺失的 `old_value`。
4. **`disputes`**：追加到 `disputed_versions` 并置 `status="disputed"`。
5. **未匹配告警**：查找键统一 `strip()`，任何未命中的 `confirmed` / `corrections` / `disputes` 记入 `merge_stats.unmatched_deltas`，并在命令行打印警告。

### 调用方式

```bash
python "<SKILL_DIR>/assets/pipeline.py" merge-deltas --upload-dir "<UPLOAD_DIR>"
```

---

## 分片并行处理与全局编号 `global_id`

当消息量 > 1000 条且用户选择分片模式时启用。

### 全局编号设计（兼容 TXT 等无 `msg_id` 格式）

`format_parser.detect_and_parse()` 在过滤与精确时间排序后，为每条消息分配连续整数 `global_id`（`1..N`）。**所有切片、噪音剔除、话题引用均基于 `global_id`，绝不依赖可能为空或重复的原始 `msg_id`。**

```text
原始消息列表（如 10000 条，global_id = 1..10000）
  ↓ pipeline.py prepare-1ab（CHUNK_SIZE=1000, OVERLAP=100）
阶段 1A+1B（每片 1 个子代理复用，消息只读 1 遍）：
  · 先执行 1A 噪音清洗 → 写入 1A_noise_chunk_{id}_msg_ids.json
  · 在同一上下文中跳过刚标记的噪音，执行 1B 话题拆解（含 msg_ranges / msg_ids）→ 写入 1B_chunk_{id}_session.json
  ↓ pipeline.py merge-1a（并集去重 + 精确 total_messages / noise_count）
  ↓ pipeline.py merge-1b（按整数 chunk_id 排序，重映射片内 related_to，标记跨片噪音交集提醒）
阶段 1B-3：独立单次 AI 全局一致性审视（见 stage1b3-global-review.md）→ 1B_3_reviewed_topics.json
  ↓ pipeline.py merge-topics
阶段 1.5：程序化合并 continuation、按时间重排序并重映射 branch related_to
  ↓ pipeline.py prepare-2（默认单子代理顺序处理，总消息超 --batch-max-messages=2000 自动拆批）
阶段 2：逐话题总结（每完成 1 题立即落盘 + 防自我锚定约束）→ 2_topic_{id}_output.json
```

> 说明：如遇需要单独重跑 1A 或 1B 的场景，仍兼容使用 `prepare-1a` 与 `prepare-1b`。

### 阶段 2 切片优先级

`pipeline.py prepare-2` 按以下优先级从干净消息中切取单个话题的消息（保持 `global_id` 跳号）：

1. `topic["msg_ids"]`（最精确，适合严重交错讨论）
2. `topic["msg_ranges"]`（闭区间列表，如 `[[12, 35], [60, 74]]`）
3. `time_range` 回退（仅兼容缺少前两项的旧输出，会打印警告）

## 相关配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `CHUNK_SIZE` | 1000 | 分片模式每片消息数 |
| `OVERLAP` | 100 | 相邻分片重叠消息数 |
| `MERGE_AI_WEIGHT_GAP` | 30 | `continuation` 合并的最大 `ai_weight` 差距 |
| `LOW_AI_WEIGHT_THRESHOLD` | 40 | 低于此值跳过阶段 2 独立总结 |
| `HIGH_AI_WEIGHT_THRESHOLD` | 70 | 高于此值做详细总结 |
