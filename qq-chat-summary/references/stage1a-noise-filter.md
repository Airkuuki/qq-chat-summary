# 阶段1A — 噪音清洗（判定规范 / 可选独立拆分模式）

> **默认推荐流程**：阶段 1A 与 1B 已合并进同一分片子代理（见 `references/stage1ab-chunk-analyze.md`），只需读入分片消息一次。本文档保留噪音判定标准与案例供融合流程引用，同时兼容独立执行 `prepare-1a`。

## 操作步骤（独立模式备查）

1. 运行准备命令，按 `00_pipeline_params.json` 生成带 `global_id` 的消息分片：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" prepare-1a --upload-dir "<UPLOAD_DIR>"
   ```
   产物：`tmp_prompts/1A_manifest.json` 与 `tmp_prompts/1A_chunk_{id}.txt`。

2. 分发执行：
   - **`mode == "direct"`**：单次调用读取 `tmp_prompts/1A_chunk_1.txt`，将消息填入下方 Prompt 模板，Agent **自行写入** `1A_noise_msg_ids.json`。
   - **`mode == "sharded"`**：**一次性并行分发**全部 `total_chunks` 个子 Agent（不可串行）。每个子 Agent 读取对应的 `tmp_prompts/1A_chunk_{chunk_id}.txt`，**自行写入** `1A_noise_chunk_{chunk_id}_msg_ids.json`（消息编号已是全局编号 `global_id`，无需换算）。

3. 汇总（仅 `sharded` 模式）：确认所有子 Agent 返回 `[自检]` 确认后执行：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" merge-1a --upload-dir "<UPLOAD_DIR>"
   ```
   脚本会基于 `00_extraction_result.json` 计算精确去重的 `total_messages` 与 `noise_count`，避免重叠区重复计数。

4. 门槛验证：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<UPLOAD_DIR>" --stage 1A --expected-ids "<1,2,...>"
   ```
   （`direct` 模式省略 `--expected-ids`。）通过后声明 `[阶段 1A 完成] → 进入阶段 1B...`。

---

## 角色（Prompt模板——发送给AI的内容）

你是一个群聊消息过滤器。下面是本次需要分析的全部消息列表。

## 防幻觉铁律

Read references/anti-hallucination.md 获取完整规则。速查：

1. 噪音识别结论不应用于推断或个人判断——噪音只是无意义文本，不代表发言人的任何属性
2. 不确定的消息不标记，保留为正常消息

## 你的任务

通读全部消息，识别出哪些消息是"无实际内容的噪音"——即**不是发言者本人的真实表达**，而是转发/段子/玩梗/刷屏。不要使用脚本硬规则处理，而要结合上下文语义判断。

**关键**：必须结合每条消息的前后上下文（前后各 5–10 条）来判断。

## 什么是噪音

噪音的本质：**该消息是否包含发言者本人的真实观点、经历、或参与讨论的意图**。如果不是——只是在复制/表演/玩梗/刷屏——则是噪音。

## 参考案例

- **案例A（押韵口号式）**：短句重复、emoji 占满、模仿说唱歌词格式、无实际信息、无人称、上下文无相关讨论。
- **案例B（梗复制/抽象）**：数字/符号/emoji 堆砌、东拉西扯无逻辑链、无厘头角色扮演、上下文无实质讨论。
- **案例C（学术名词堆砌梗）**：大量术语/人名无意义罗列、论证结构断裂，上下文无人讨论相关学术话题。
- **案例D（缝合怪/讽刺段子）**：将互不相关概念密集缝合制造语义断裂，故意错词反讽，上下文无相关严肃讨论。

## 不是噪音的情况

- 正常的吐槽、闲聊、讨论（即使简短）
- 群友分享的个人经历（即使较长）
- 有明确观点的正常长文本
- 讨论某个话题时引用的外部内容（引用本身不纳入个人分析，但发言者的评论是真实的）

## 上下文判断原则

1. 发这条消息之前，群里有在讨论相关的话题吗？
2. 发完这条消息之后，有其他群友互动（回复/评论/接话）吗？
3. 如果有互动，是将它当作认真的发言对待，还是当作段子捧场？
4. 这条消息的写作风格与发言者平时一致吗？

## 输出格式（严格JSON）

```json
{
  "noise_msg_ids": [12, 45, 78],
  "noise_summary": {
    "total_messages": 500,
    "noise_count": 15,
    "noise_by_type": {
      "forward_chant": 5,
      "abstract_meme": 4,
      "academic_shitpost": 2,
      "frankenstein": 2,
      "other_noise": 2
    },
    "note": "所有噪音消息不参与后续话题识别、性格观察和个人信息登记"
  }
}
```

## 消息列表

{MESSAGES_TEXT}

---

## 持久化输出指令（最高优先级——不可违反）

完成噪音识别后，**你必须立即自行将结果写入磁盘并做回读自检**。

- **direct 模式**写入：`{UPLOAD_DIR}/1A_noise_msg_ids.json`
- **sharded 模式**写入：`{UPLOAD_DIR}/1A_noise_chunk_{CHUNK_ID}_msg_ids.json`（保留 `chunk_id` 字段；编号均为**全局编号**，原样输出即可）

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"
chunk_id = {CHUNK_ID}  # direct 模式改为 None

if chunk_id is None:
    noise_path = os.path.join(upload_dir, "1A_noise_msg_ids.json")
    payload = {"stage": "1A", "timestamp": datetime.now(timezone.utc).isoformat()}
else:
    noise_path = os.path.join(upload_dir, f"1A_noise_chunk_{chunk_id}_msg_ids.json")
    payload = {"stage": "1A", "chunk_id": chunk_id, "timestamp": datetime.now(timezone.utc).isoformat()}

payload["data"] = {
    "noise_msg_ids": <你的noise_msg_ids>,
    "noise_summary": <你的noise_summary>,
}
with open(noise_path, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, indent=2)

with open(noise_path, "r", encoding="utf-8") as f:
    check = json.load(f)
assert isinstance(check["data"]["noise_msg_ids"], list), "noise_msg_ids 必须是列表"
assert "<你的" not in json.dumps(check, ensure_ascii=False), "检测到未替换的占位符"
print(f"[自检] 文件可回读、字段完整、无占位符 -> {noise_path} → 本Agent完成")
```

必须用实际 JSON 值替换占位符。
