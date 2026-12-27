# 阶段1B — 话题拆解 + 热力计算 + 个人信息登记表初建（规范 / 可选独立拆分模式）

> **默认推荐流程**：阶段 1A 与 1B 已合并进同一分片子代理（见 `references/stage1ab-chunk-analyze.md`），只需读入分片消息一次。本文档保留话题拆解、打分与输出 schema 供融合流程引用，同时兼容独立执行 `prepare-1b`。

## 操作步骤（独立模式备查）

1. 运行准备命令（自动剔除阶段 1A 噪音，**只删行不重编号**，跳号保留 `global_id`）：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" prepare-1b --upload-dir "<UPLOAD_DIR>"
   ```
   产物：`tmp_prompts/1B_manifest.json` 与 `tmp_prompts/1B_chunk_{id}.txt`。

2. 分发执行：
   - **`mode == "direct"`**：单次调用读取 `tmp_prompts/1B_chunk_1.txt`，写入 `1B_session_output.json`。
   - **`mode == "sharded"`**：**一次性并行分发**全部 `total_chunks` 个子 Agent（不可串行）。每个子 Agent 读取 `tmp_prompts/1B_chunk_{chunk_id}.txt`，写入 `1B_chunk_{chunk_id}_session.json`。

3. 汇总（仅 `sharded` 模式）：确认所有分片子 Agent 返回 `[自检]` 确认后执行：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" merge-1b --upload-dir "<UPLOAD_DIR>"
   ```
   脚本会自动按整数 `chunk_id` 排序、分配全局唯一 `topic_id`、同步重映射**片内** `related_to`、合并去重 `person_ledger`（冲突值保留在 `disputed_versions`），并写入精确的全局 `session_meta`（含 `time_range` 与真实参与人数）。

4. 门槛验证：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<UPLOAD_DIR>" --stage 1B --expected-ids "<1,2,...>"
   ```
   （`direct` 模式省略 `--expected-ids`。）
   - 若为 `sharded` 模式：声明 `[阶段 1B 完成] → 进入阶段 1B-3...`，按 `references/stage1b3-global-review.md` 做全局一致性审视。
   - 若为 `direct` 模式：声明 `[阶段 1B 完成] → 进入阶段 1.5...`。

---

## 角色（Prompt模板——发送给AI的内容）

你是一个群聊分析助手。下面是一段 QQ 群聊记录（**母 Agent 已在预处理中剔除了阶段 1A 识别的噪音消息**，仅保留干净消息并跳号维持全局编号）。请完成以下任务，严格按 JSON 格式输出。

## 全局编号与分片说明

- **分片阈值**：以 `00_pipeline_params.json` 为准（默认消息量 > 1000 条启用 `sharded` 模式，每片 1000 条、重叠 100 条）。
- **全局编号提醒**：你在 `{CHAT_LOG}` 中看到的编号是**跳号后的全局编号 `global_id`**（不是从 1 开始的局部编号）。你输出的 `msg_ranges`、`key_message_ids`、`source_msg_ids` 必须原样使用这些全局编号，不要重新编号。
- 噪音消息已从 `{CHAT_LOG}` 中移除，你无需再处理 `noise_msg_ids`。
- 若本分片是 `sharded` 模式：当前处理分片 `{CHUNK_ID}/{TOTAL_CHUNKS}`，不要试图猜测其他分片的内容；跨分片重复/延续话题由后续阶段 1B-3 全局一致性审视统一融合。

## 防幻觉铁律

Read references/anti-hallucination.md 获取完整规则。速查：

1. 禁止推断个人属性，只有消息中明确自述的才能记录
2. 所有事实必须能追溯到具体全局消息编号（`source_msg_id`）
3. 归属精确到发言人，不确定时不猜测
4. 不确定的信息标注为"自称/认为"，不写成客观事实
5. 消息未覆盖的细节使用"未提及"留白，严禁用常识补全

## 任务

### 1. 话题识别与关系标注

识别所有围绕同一主题/事件/问题的讨论话题，并标注关系：
- **继续/恢复关系（`continuation`）**：话题 B 是话题 A 被打断后的延续（主题高度相关、参与人重叠、内容接续断开处）→ `related_to: A的片内topic_id`，`relation_type: "continuation"`。
- **分支/衍生关系（`branch`）**：话题 C 是从话题 A 中衍生的子话题 → `related_to: A的片内topic_id`，`relation_type: "branch"`。
- **独立话题**：`related_to: null`，`relation_type: null`。

> **重要**：`related_to` 只能引用当前文本内确实存在的 `topic_id`，不要跨片引用或构造循环引用。

### 2. 每个话题必须输出的字段

- `topic_id`: 片内话题编号（按时间顺序从 1 开始）
- `topic_name`: 简短话题名（≤15字）
- `time_range`: 起止时间（格式 `"YYYY-MM-DD HH:MM:SS ~ YYYY-MM-DD HH:MM:SS"`）
- `msg_ranges`: **必填**，该话题覆盖的全局编号闭区间列表，如 `[[12, 35], [60, 74]]`（若话题与别的讨论交错穿插，拆成多段区间或额外提供精确 `msg_ids` 列表）。阶段 2 将优先按 `msg_ids` / `msg_ranges` 精确切取消息！
- `msg_ids`: 可选，交错严重时直接给出该话题的精确全局编号列表（int 数组）
- `msg_count`: 涉及的干净消息条数
- `participants`: 参与讨论的成员列表（去重，原始昵称）
- `heat_score`: 热力值（0–100）：消息密度 40% + 参与人数 30% + 消息总长度 20% + 观点碰撞/争论 10%
- `ai_weight`: AI 总结权重（0–100），锚点化三维打分加权求和（详见 `references/plan.md`）：
  `ai_weight = 信息密度×0.5 + 讨论完整性×0.3 + 话题独特性×0.2`
  * **信息密度（50%）**：0–20 纯寒暄/刷屏；20–40 零星信息；40–60 实质讨论（3–5 信息点）；60–80 信息密集（5+ 信息点+观点碰撞）；80–100 极高密度（大量事实/决策/待办/完整构思）
  * **讨论完整性（30%）**：0–30 被截断无起因发展；30–60 有起因发展无结论；60–80 有起因+发展+阶段性结论；80–100 完整闭环（起因→讨论→结论→待办）
  * **话题独特性（20%）**：0–30 纯闲聊；30–60 半闲聊半实质；60–80 明确主题/事件；80–100 独特事件/深度创作
- `key_message_ids`: 3–5 条核心全局消息编号
- `summary_hint`: 50–150 字详细说明（起因、核心讨论点、完整度评估）

### 3. 个人信息登记表 — 初建

Read references/person-ledger.md 获取登记规则与结构。逐条扫描 `{CHAT_LOG}`，只记录明确自述的个人事实，并初评 `context_confidence`（`high` / `medium` / `low` / `unreliable`，语境不明默认 `low`）。

### 4. 输出格式（严格JSON）

```json
{
  "session_meta": {
    "total_messages": 500,
    "noise_messages": 15,
    "clean_messages": 485,
    "time_range": "2026-07-27 00:01:00 ~ 2026-07-27 14:41:00",
    "total_participants": 6,
    "topic_count": 8
  },
  "topics": [
    {
      "topic_id": 1,
      "topic_name": "...",
      "time_range": "2026-07-27 00:01:00 ~ 2026-07-27 00:25:00",
      "msg_ranges": [[1, 25]],
      "msg_count": 25,
      "participants": ["发言人A", "发言人B"],
      "heat_score": 82,
      "ai_weight": 75,
      "key_message_ids": [12, 18, 22],
      "summary_hint": "详细说明（50-150字）：起因是……核心讨论了……完整度：……",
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

---

## 持久化输出指令（最高优先级）

完成分析后，**你必须立即自行写入文件并做回读自检**。

- **direct 模式**写入：`{UPLOAD_DIR}/1B_session_output.json`
- **sharded 模式**写入：`{UPLOAD_DIR}/1B_chunk_{CHUNK_ID}_session.json`（切勿覆盖 `1B_session_output.json`）

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"
chunk_id = {CHUNK_ID}  # direct 模式改为 None

if chunk_id is None:
    path = os.path.join(upload_dir, "1B_session_output.json")
    payload = {"stage": "1B", "timestamp": datetime.now(timezone.utc).isoformat()}
else:
    path = os.path.join(upload_dir, f"1B_chunk_{chunk_id}_session.json")
    payload = {"stage": "1B", "chunk_id": chunk_id, "timestamp": datetime.now(timezone.utc).isoformat()}

payload["data"] = {
    "session_meta": <你的session_meta>,
    "topics": <你的topics>,
    "person_ledger": <你的person_ledger>,
}
with open(path, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, indent=2)

with open(path, "r", encoding="utf-8") as f:
    check = json.load(f)
assert isinstance(check["data"]["topics"], list) and len(check["data"]["topics"]) > 0, "topics 必须非空"
assert isinstance(check["data"]["person_ledger"], list), "person_ledger 必须是列表"
assert "<你的" not in json.dumps(check, ensure_ascii=False), "检测到未替换的占位符"
print(f"[自检] 文件可回读、字段完整、无占位符 -> {path} → 本Agent完成")
```

必须用实际 JSON 值替换占位符。
