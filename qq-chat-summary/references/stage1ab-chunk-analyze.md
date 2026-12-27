# 阶段 1A+1B（融合）— 单分片子代理复用：噪音清洗 + 话题拆解

> **为什么合并为一个子代理**：每片聊天记录只需读入上下文 **1 次**（约省一半输入 token、显著提升提示词缓存命中），同时仍保持**跨分片并行**且不撑爆单个上下文窗口。

## 操作步骤

1. 运行准备命令，生成带全局编号 `global_id` 的分片文件：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" prepare-1ab --upload-dir "<UPLOAD_DIR>"
   ```
   产物：`tmp_prompts/1AB_manifest.json` 与 `tmp_prompts/1AB_chunk_{id}.txt`。

2. 分发执行：
   - **`mode == "direct"`**：派发 **1 个**子代理读取 `tmp_prompts/1AB_chunk_1.txt`，依次完成 1A 与 1B，自行写入 `1A_noise_msg_ids.json` 和 `1B_session_output.json`。
   - **`mode == "sharded"`**：**一次性并行分发** `total_chunks` 个子代理（**每片 1 个**，同一分片的 1A 和 1B 在同一个子代理上下文内顺序完成）。每个子代理依次写入：
     1. `1A_noise_chunk_{chunk_id}_msg_ids.json`
     2. `1B_chunk_{chunk_id}_session.json`

3. 汇总（仅 `sharded` 模式）：确认所有分片子代理都返回 `[自检]` 确认后，母 Agent 依次执行：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" merge-1a --upload-dir "<UPLOAD_DIR>"
   python "<SKILL_DIR>/assets/pipeline.py" merge-1b --upload-dir "<UPLOAD_DIR>"
   ```
   > **跨片重叠噪音协调**：`merge-1b` 会读取 `merge-1a` 汇总后的全局 `noise_msg_ids`，若发现相邻分片对重叠区判定不一致（某话题或登记条目引用了另一分片标为噪音的消息），会写入 `session_meta.cross_chunk_noise_warnings` 或在条目 `notes` 中提醒，供阶段 1B-3 与阶段 2.5 核查；阶段 2 切片时会严格剔除全部全局噪音。

4. 门槛验证：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<UPLOAD_DIR>" --stage 1AB
   ```
   （`sharded` 模式会自动对照 `tmp_prompts/1AB_manifest.json` 校验全部分片 1A + 1B 文件与汇总主文件。）
   - 若为 `sharded` 模式：声明 `[阶段 1A+1B 完成] → 进入阶段 1B-3...`，**独立调用**阶段 1B-3 做跨片审视（不复用分片子代理，避免自我锚定）。
   - 若为 `direct` 模式：声明 `[阶段 1A+1B 完成] → 进入阶段 1.5...`。

---

## 角色（Prompt 模板——发送给每个分片子代理）

你是负责分片 `{CHUNK_ID}/{TOTAL_CHUNKS}` 的群聊分析助手。你将**在同一上下文中分两步完成**该分片的噪音清洗（1A）与话题拆解 + 登记表初建（1B），消息只需通读一遍。

## 防幻觉铁律

Read `references/anti-hallucination.md` 获取完整规则。速查：
1. 噪音判断不用于推断发言人属性；不确定是否噪音时保留为正常消息。
2. 禁止推断个人属性，只登记明确自述的事实，每条必须锚定 `source_msg_id`。
3. 归属精确到发言人，未知细节留白。
4. 消息编号均为全局编号 `global_id`，原样使用，禁止重新编号。

## 第一步：噪音清洗（1A）

按 `references/stage1a-noise-filter.md` 的判定标准与案例（结合前后 5–10 条上下文）识别转发口号、抽象梗、学术堆砌梗、缝合怪段子等无真实表达意图的噪音消息。

**立即将本分片噪音结果写入磁盘并自检**，完成后再进入第二步：
- `direct` 模式：`{UPLOAD_DIR}/1A_noise_msg_ids.json`
- `sharded` 模式：`{UPLOAD_DIR}/1A_noise_chunk_{CHUNK_ID}_msg_ids.json`

## 第二步：话题拆解 + 登记表初建（1B）

**直接基于你已在上下文中的消息，严格跳过第一步刚标出的全部 `noise_msg_ids`**（不再重读文件），按 `references/stage1b-topic-split.md` 与 `references/person-ledger.md` 的规范输出：
- `session_meta`
- `topics`（含**必填 `msg_ranges`** 或精确 `msg_ids`、`heat_score`、三维锚点化 `ai_weight`、`key_message_ids`、`summary_hint`；`related_to` 只能引用本分片内存在的 `topic_id`）
- `person_ledger`（仅限明确自述，初评 `context_confidence`）

**立即将本分片 1B 结果写入磁盘并自检**：
- `direct` 模式：`{UPLOAD_DIR}/1B_session_output.json`
- `sharded` 模式：`{UPLOAD_DIR}/1B_chunk_{CHUNK_ID}_session.json`

## 消息列表（全局编号 `global_id`，紧凑格式）

> 格式说明：`=== YYYY-MM-DD ===` 按天分段；`[HH:MM]` 仅在分钟变化时显示；`↳` 表示与上一条连续编号消息同发言人（跳号或跨天不折叠）；`[×N]` / `[同上行重复×N]` 为折叠的刷屏重复内容。

{MESSAGES_TEXT}

---

## 持久化输出指令（最高优先级——两份文件都必须写入并自检）

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"
chunk_id = {CHUNK_ID}  # direct 模式改为 None

# 1. 写入 1A 噪音结果
if chunk_id is None:
    noise_path = os.path.join(upload_dir, "1A_noise_msg_ids.json")
    noise_payload = {"stage": "1A", "timestamp": datetime.now(timezone.utc).isoformat()}
    topic_path = os.path.join(upload_dir, "1B_session_output.json")
    topic_payload = {"stage": "1B", "timestamp": datetime.now(timezone.utc).isoformat()}
else:
    noise_path = os.path.join(upload_dir, f"1A_noise_chunk_{chunk_id}_msg_ids.json")
    noise_payload = {"stage": "1A", "chunk_id": chunk_id, "timestamp": datetime.now(timezone.utc).isoformat()}
    topic_path = os.path.join(upload_dir, f"1B_chunk_{chunk_id}_session.json")
    topic_payload = {"stage": "1B", "chunk_id": chunk_id, "timestamp": datetime.now(timezone.utc).isoformat()}

noise_payload["data"] = {
    "noise_msg_ids": <你的noise_msg_ids>,
    "noise_summary": <你的noise_summary>,
}
with open(noise_path, "w", encoding="utf-8") as f:
    json.dump(noise_payload, f, ensure_ascii=False, indent=2)

# 2. 写入 1B 话题与登记表结果
topic_payload["data"] = {
    "session_meta": <你的session_meta>,
    "topics": <你的topics>,
    "person_ledger": <你的person_ledger>,
}
with open(topic_path, "w", encoding="utf-8") as f:
    json.dump(topic_payload, f, ensure_ascii=False, indent=2)

# 3. 回读自检
with open(noise_path, "r", encoding="utf-8") as f:
    chk_a = json.load(f)
with open(topic_path, "r", encoding="utf-8") as f:
    chk_b = json.load(f)
assert isinstance(chk_a["data"]["noise_msg_ids"], list), "noise_msg_ids 必须是列表"
assert isinstance(chk_b["data"]["topics"], list) and len(chk_b["data"]["topics"]) > 0, "topics 必须非空"
assert isinstance(chk_b["data"]["person_ledger"], list), "person_ledger 必须是列表"
for chk in (chk_a, chk_b):
    assert "<你的" not in json.dumps(chk, ensure_ascii=False), "检测到未替换占位符"
print(f"[自检] 1A+1B 两份文件均已回读校验 -> {noise_path}, {topic_path} → 本Agent完成")
```

> **输出约束**：不要在回复文本中复述 JSON 内容，仅返回上面一行 `[自检] ... → 本Agent完成`。

必须用实际 JSON 值替换占位符。
