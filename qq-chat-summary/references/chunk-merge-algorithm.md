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

### 持久化代码（母Agent在阶段1.5执行）

```python
import json, os, sys
from datetime import datetime, timezone
from pathlib import Path

upload_dir = "阶段0输出的upload_dir路径"

# 定位 assets 目录并导入 merge_utils
skill_base = None
for candidate in [
    Path(__file__).resolve().parent.parent,
    Path.cwd(),
    Path.home() / ".claude" / "skills" / "qq-chat-summary",
]:
    if (candidate / "assets" / "merge_utils.py").exists():
        skill_base = candidate
        break
sys.path.insert(0, str(skill_base / "assets"))
from merge_utils import merge_related_topics

# 读取阶段1B输出
with open(os.path.join(upload_dir, "1B_session_output.json"), "r", encoding="utf-8") as f:
    stage1b = json.load(f)
topics = stage1b["data"]["topics"]

# 合并 continuation 话题
merged_topics, merge_summary = merge_related_topics(topics)

# 写入 1_5_merged_topics.json
out_path = os.path.join(upload_dir, "1_5_merged_topics.json")
with open(out_path, "w", encoding="utf-8") as f:
    json.dump({
        "stage": "1.5",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": {"topics": merged_topics, "merge_summary": merge_summary}
    }, f, ensure_ascii=False, indent=2)
print(f"[持久化] 合并后话题 -> {out_path}")
print(f"  合并前 {merge_summary['total_topics_before']} 个话题 → 合并后 {merge_summary['total_topics_after']} 个")
```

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

### 持久化代码（母Agent在阶段2后执行）

```python
import json, os, sys
from datetime import datetime, timezone
from pathlib import Path

upload_dir = "阶段0输出的upload_dir路径"

# 定位 assets 目录并导入 merge_utils
skill_base = None
for candidate in [
    Path(__file__).resolve().parent.parent,
    Path.cwd(),
    Path.home() / ".claude" / "skills" / "qq-chat-summary",
]:
    if (candidate / "assets" / "merge_utils.py").exists():
        skill_base = candidate
        break
sys.path.insert(0, str(skill_base / "assets"))
from merge_utils import merge_ledger_deltas

# 读取阶段1B登记表
with open(os.path.join(upload_dir, "1B_session_output.json"), "r", encoding="utf-8") as f:
    stage1b = json.load(f)
ledger_v1 = stage1b["data"]["person_ledger"]

# 收集所有阶段2的 ledger_delta
all_deltas = []
for f in sorted(os.listdir(upload_dir)):
    if f.startswith("2_topic_") and f.endswith("_output.json"):
        with open(os.path.join(upload_dir, f), "r", encoding="utf-8") as fh:
            all_deltas.append(json.load(fh)["data"]["ledger_delta"])

# 合并 → ledger v2
ledger_v2, stats = merge_ledger_deltas(ledger_v1, all_deltas)

# 写入 2_post_ledger_v2.json
out_path = os.path.join(upload_dir, "2_post_ledger_v2.json")
with open(out_path, "w", encoding="utf-8") as f:
    json.dump({
        "stage": "2post",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": {"ledger": ledger_v2, "merge_stats": stats}
    }, f, ensure_ascii=False, indent=2)
print(f"[持久化] 登记表v2 -> {out_path}")
print(f"  共 {stats['total']} 条: 确认 {stats['entries_confirmed']}, 新增 {stats['entries_added']}, "
      f"修正 {stats['entries_corrected']}, 冲突 {stats['entries_disputed']}")
```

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
  · 逐分片按 offset 换算全局编号（rebase_msg_ids，见"分片消息编号换算"）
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

### 分片消息编号换算（local_id → global_id）

分片导致消息编号偏移：每个分片从1重新局部编号，但 `format_messages()` 显示的是分片内的 enumerate 序号。合并前必须把局部编号换算为全局编号，否则重叠区消息会重复/冲突。

**切片约定**：分片 k（从1起）覆盖全局消息 `[ (k-1)*step + 1 , (k-1)*step + CHUNK_SIZE ]`，其中 `step = CHUNK_SIZE - OVERLAP`。

**换算公式**：局部编号 i ↔ 全局编号 `(k-1)*step + i`。

**代码**（`assets/merge_utils.py`）：
- `compute_chunk_offsets(chunk_size, overlap, num_chunks)` → 返回每片偏移量 `[0, step, 2*step, ...]`
- `rebase_msg_ids(obj, offset)` → 递归遍历 dict/list，对全部编号类字段（`source_msg_ids`、`key_message_ids`、`noise_msg_ids`、`evidence_msg_ids`、`match_source_msg_id` 等）统一加 offset，原地修改
- `merge_noise_chunks(upload_dir, chunk_size, overlap)` → 读取全部 `1A_noise_chunk_*` 文件，按 `chunk_id` 换算全局编号后并集去重

**换算时机**：在阶段1B-2缝合/合并**之前**，对每个分片的分片内输出（topics 的 `key_message_ids`、person_ledger 的 `source_msg_ids`）先执行 `rebase_msg_ids(obj, offset_k)` 换算为全局编号。

**1B 噪音物理剔除**：阶段1A产出的 `1A_noise_msg_ids.json` 是**全局编号**。母Agent构建阶段1B分片提示词时，**在下发 `{CHAT_LOG}` 前直接从该分片消息中删除噪音消息**，子Agent无需接收噪音ID。删除后该分片内消息**重新连续编号**，编号是剔除后的序列。

```python
# 母Agent构建某分片的提示词前：
# 1. 该分片原始局部编号范围: [1, CHUNK_SIZE]，对应全局 [offset_k+1, offset_k+CHUNK_SIZE]
# 2. 该分片的全局噪音ID: 落在 [offset_k+1, offset_k+CHUNK_SIZE] 内的 noise_msg_ids
# 3. 剔除这些消息后，剩余消息重新从1连续编号
clean = [msg for msg in chunk_messages if global_id(msg) not in chunk_noise]
# 用 format_messages(clean) 生成 {CHAT_LOG}，编号即剔除后连续编号
```

**注意**：剔除后子Agent输出的 `key_message_ids`/`source_msg_ids` 是**剔除后序列的局部编号**，合并阶段仍按 `offset_k` 换算为全局编号（换算公式不变，但偏移基准变为"剔除噪音后的全局消息序列"）。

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
