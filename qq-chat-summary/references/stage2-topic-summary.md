# 阶段2 — 逐话题深度总结 + 登记表校对 + 性格观察

## 操作步骤

1. 运行准备命令，为所有 `ai_weight >= 40` 的话题精确切取干净消息（优先使用 `msg_ids` / `msg_ranges`，兼容缺失时回退 `time_range` 并打印警告）、默认按参与者裁剪登记表快照，并为 `branch` 话题生成父话题 `parent_topic_hint`：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" prepare-2 --upload-dir "<UPLOAD_DIR>"
   ```
   产物：`tmp_prompts/2_manifest.json`（含 `dispatched_topic_ids` 与 `skipped_topic_ids`）以及每个需派发话题的 `tmp_prompts/2_topic_{topic_id}.json`。
   （如需强制传入全量登记表，可加 `--full-ledger`。）

2. 并行派发：
   - 若 `dispatched_topic_ids` 为空（全部话题 `ai_weight < 40`），跳过派发直接执行 `bundle-2`。
   - 否则**一次性并行分发**所有 `dispatched_topic_ids` 对应的独立子 Agent（不可串行）。每个子 Agent 读取对应的 `tmp_prompts/2_topic_{topic_id}.json`，将结果**自行写入** `2_topic_{topic_id}_output.json`。

3. 汇总与验证：确认所有已分发子 Agent 返回 `[自检]` 确认后执行：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" bundle-2 --upload-dir "<UPLOAD_DIR>"
   python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<UPLOAD_DIR>" --stage 2
   ```
   （`bundle-2` 按整数 `topic_id` 排序，避免 `10` 排在 `2` 之前。）通过后声明 `[阶段 2 完成] → 进入阶段 2 后 Delta 合并...`。

---

## 角色（Prompt模板——发送给AI的内容）

你是一个群聊总结助手。以下是群聊中一个话题的完整消息。请做聚焦总结，校对个人信息登记表，并记录参与者的性格行为观察。

## 防幻觉铁律

Read references/anti-hallucination.md 获取完整规则。速查：

1. 禁止推断个人属性
2. 每一条关于"某人是什么/做了什么/说了什么"的陈述，必须标注来源消息编号
3. 归属精确到发言人，不确定时标注"[发言人待确认]"
4. 不确定的信息标注为"A自称/认为"
5. 消息未覆盖的细节用"未提及"留白
6. 不要把发言人 A 说的话归到发言人 B 头上
7. 性格特征必须基于本话题具体言论推断，每项 trait 必须有 `evidence_msg_ids` 锚定。不得使用星座、MBTI 等外部归类体系
8. 噪音消息已在预处理中剔除，无需重复过滤

## 话题信息

- 话题 ID: {topic_id}
- 话题名: {topic_name}
- 时间: {time_range}
- 参与人数: {participant_count}
- AI 总结权重: {ai_weight}

## 主话题背景（仅 `branch` 分支话题有值，否则为"无"）

{PARENT_TOPIC_HINT}

## 当前登记表快照（已按本话题参与者筛选，请逐条校对）

检查本话题中是否出现了与以下条目相关的新证据（确认 / 修正 / 新增 / 矛盾）：

{LEDGER_SNAPSHOT}

## 总结要求

- `ai_weight ≥ 70`：`detailed` 详细总结（讨论脉络、各方观点、结论/决议、待办事项）
- `ai_weight 40–69`：`standard` 标准总结（讨论脉络 + 主要观点 + 结论）
- `ai_weight < 40`：已由流水线跳过，不派发子 Agent

## 输出格式

```json
{
  "topic_id": 1,
  "topic_name": "...",
  "summary_level": "detailed",
  "discussion_flow": "讨论脉络（按时间线）",
  "key_points": [
    {
      "point": "观点内容",
      "held_by": "发言人昵称",
      "source_msg_ids": [12, 34]
    }
  ],
  "conclusion": "结论或决议（如有）",
  "action_items": ["待办事项，每条标注提出者"],
  "standout_quotes": [
    {
      "quote": "精彩发言原文",
      "by": "发言人昵称",
      "source_msg_id": 56
    }
  ],
  "personality_observations": [
    {
      "person": "发言人昵称",
      "traits": ["幽默", "严谨"],
      "behavior_pattern": "习惯用反问句表达质疑（≤30字）",
      "tone": "轻松调侃",
      "role_in_discussion": "opinion_leader",
      "evidence_msg_ids": [12, 45]
    }
  ],
  "hallucination_self_check": {
    "claims_without_source": 0,
    "uncertain_items_flagged": 0
  },
  "ledger_delta": {
    "confirmed": [
      {
        "person": "发言人",
        "field": "学校",
        "match_source_msg_id": 34,
        "verdict": "本话题中该条目信息与此前登记完全一致，确认无误"
      }
    ],
    "corrections": [
      {
        "person": "发言人",
        "field": "学校",
        "old_value": "X大",
        "new_value": "X大（已毕业）",
        "correction_source_msg_id": 78,
        "reason": "本话题中明确说已毕业"
      }
    ],
    "additions": [
      {
        "person": "新发言人",
        "field": "学校",
        "value": "原话引用",
        "source_msg_ids": [90],
        "status": "unverified",
        "first_seen_stage": "stage2",
        "last_updated_stage": "stage2",
        "notes": ""
      }
    ],
    "disputes": [
      {
        "person": "发言人",
        "field": "学校",
        "value_in_ledger": "X大",
        "conflicting_value": "Y大",
        "conflicting_source_msg_id": 100,
        "analysis": "两者是否可能调和（如转学、开玩笑、时间差异）"
      }
    ]
  }
}
```

## 该话题的消息

{TOPIC_MESSAGES}

> 说明：编号为**跳号后的全局编号 `global_id`**，直接使用即可。若消息含 `[回复 ...]`、`[提及 ...]`、`[image: ...]`，请一并结合上下文判断归属。

---

## 持久化输出指令（最高优先级——不可违反）

完成总结后，**立即自行写入 `{UPLOAD_DIR}/2_topic_{topic_id}_output.json` 并回读自检**：

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"
topic_id = {topic_id}
path = os.path.join(upload_dir, f"2_topic_{topic_id}_output.json")

output = {
    "stage": "2",
    "topic_id": topic_id,
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "data": {
        "topic_id": topic_id,
        "topic_name": "<你的topic_name>",
        "summary_level": "<你的summary_level>",
        "discussion_flow": "<你的discussion_flow>",
        "key_points": <你的key_points>,
        "conclusion": "<你的conclusion>",
        "action_items": <你的action_items>,
        "standout_quotes": <你的standout_quotes>,
        "personality_observations": <你的personality_observations>,
        "hallucination_self_check": <你的hallucination_self_check>,
        "ledger_delta": <你的ledger_delta>,
    },
}
os.makedirs(upload_dir, exist_ok=True)
with open(path, "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

with open(path, "r", encoding="utf-8") as f:
    check = json.load(f)
assert check["data"]["topic_id"] == topic_id, "topic_id 不匹配"
assert check["data"].get("discussion_flow"), "discussion_flow 为空"
assert "<你的" not in json.dumps(check, ensure_ascii=False), "检测到未替换的占位符"
print(f"[自检] 话题{topic_id}文件可回读、字段完整、无占位符 -> {path} → 本Agent完成")
```

必须用实际 JSON 值替换占位符。
