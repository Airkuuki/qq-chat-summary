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
  · 每个分片文本用 format_messages(index_of=全局编号回调) 显示全局编号
  ↓
阶段1B-1：逐分片分析 — 全部10个分片并行调用AI ★
  · 每个分片独立分析，互不依赖
  · 使用 Agent 工具，同时分发10个Agent，每个处理一个分片
  · 每个Agent执行相同的prompt模板（参照 stage1b-topic-split.md 的分片版本）
  · 输出：分片内话题列表 + 分片内登记表（编号已是全局编号）
  · 每个分片写入独立文件 1B_chunk_{chunk_id}_session.json
  ↓
阶段1B-2：分片汇总（程序化）
  · 收集所有 1B_chunk_*_session.json
  · 程序化分配全局唯一 topic_id（按片序+片内序号）
  · 登记表跨分片并集合并（同人同field合并source_msg_ids）
  · 写入 1B_session_output.json
  ↓
阶段1B-3：全局一致性审视（1次AI调用）
  · **融合跨片重复/延续话题**（重叠区消息导致同一话题被相邻分片各识别一次）
  · 全局 heat_score 校准
  · 登记表矛盾裁决
```

### 分片并行处理的关键规则

1. **所有分片必须并行处理，而非串行**：每个分片的分析是一个独立的AI调用，分片之间没有依赖关系。串行处理会导致总耗时 = N × 单分片耗时，并行处理的总耗时 = max(各分片耗时)。

2. **每个分片使用相同的prompt模板**：但 `{chunk_id}` 和 `{total_chunks}` 变量不同，让AI知道自己处理的是哪个分片。

3. **分片文本显示全局编号**：用 `format_messages(chunk_k, index_of=全局编号回调)` 生成分片文本，每个分片从自己的全局起始编号开始编号（如分片2从901开始）。子Agent输出的编号（`key_message_ids`/`source_msg_ids`）天然是全局编号，跨分片一致，**无需 offset 换算**。

4. **重叠区域导致跨片话题重复**：相邻分片重叠100条消息。如果话题A从分片3的尾部跨到分片4的头部，分片3和分片4都会识别到话题A（内容重叠）。**不程序化缝合**——重叠区重复/延续话题由阶段1B-3 的1次AI全局审视融合（AI 看到所有分片话题，识别并合并跨片重复话题）。

### 分片消息编号（全局编号，无需换算）

分片文本**显示全局编号**：分片 k 的每条消息用 `format_messages(chunk_k, index_of=全局编号回调)` 显示其在全局序列中的编号（如分片2从901开始），子Agent输出的 `key_message_ids`/`source_msg_ids` 天然是全局编号，跨分片一致，**无需 offset 换算**。

**切片约定**：分片 k（从1起）覆盖全局消息 `[ (k-1)*step + 1 , (k-1)*step + CHUNK_SIZE ]`，其中 `step = CHUNK_SIZE - OVERLAP`。分片 k 的全局起始编号 = `(k-1)*step + 1`。

**代码**（`assets/merge_utils.py` / `format_parser.py`）：
- `compute_chunk_offsets(chunk_size, overlap, num_chunks)` → 返回每片全局起始偏移量 `[0, step, 2*step, ...]`，配合 `format_messages(index_of=...)` 使用
- `format_messages(messages, index_of=回调)` → 按 `index_of(msg)` 返回的编号显示每条消息。**跳号场景必须用 `index_of`**（`start_idx` 是线性枚举，无法产生跳号）
- `merge_noise_chunks(upload_dir)` → 读取全部 `1A_noise_chunk_*` 文件，噪音ID已是全局编号，直接并集去重

**噪音剔除发生在分片之后、每个分片内部**：
1. 按原始消息序列切片（分片k从全局起始编号开始显示）
2. 阶段1A并发Agent识别各分片噪音 → 产出全局编号的 `1A_noise_chunk_{id}_msg_ids.json`
3. 母Agent对每个分片**剔除该分片的噪音消息**（将噪音提出）
4. 剔除后的分片文本传给阶段1B Agent总结话题

**剔除规则**：剔除只删消息行，**不重新编号**——被剔除消息的编号直接消失（跳号），其余消息保持原全局编号不变。这样编号始终是全局的、跨分片一致，后续阶段回查原文不会错位。

```python
# 母Agent剔除某分片噪音的步骤：
# 1. 建立"msg_id → 全局编号"映射（每条消息在全局序列中的位置）
#    ⚠️ 用 msg_id（字符串，可哈希）作 key，不要用 NormalizedMessage 对象
#    （含 list 字段不可哈希，会 TypeError）
global_id = {m.msg_id: i+1 for i, m in enumerate(all_messages)}
# 2. 读取该分片的噪音ID（全局编号）
noise_set = set(chunk_noise_ids)
# 3. 从该分片消息中删除噪音，保留其余消息（不重排编号）
clean_chunk = [msg for msg in chunk_messages
               if global_id[msg.msg_id] not in noise_set]
# 4. 用 format_messages(clean_chunk, index_of=lambda m: global_id[m.msg_id]) 生成 {CHAT_LOG}
#    被删编号跳号，其余编号保持全局不变
```

**stage2 同理**：阶段2单话题的 `{TOPIC_MESSAGES}` 从已剔除噪音的干净消息中切取，编号是**全局编号**（跳号保留），`source_msg_ids`/`key_message_ids` 直接引用全局编号，无需换算。

## 相关配置参数

| 参数 | 值 | 说明 |
|------|-----|------|
| CHUNK_SIZE | 1000 | 分片模式每片消息数 |
| OVERLAP | 100 | 相邻分片重叠消息数 |
| MERGE_AI_WEIGHT_GAP | 30 | continuation话题合并的ai_weight最大差距 |
