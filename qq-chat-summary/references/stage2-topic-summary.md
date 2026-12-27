# 阶段2 — 逐话题深度总结 + 登记表校对 + 性格观察

## 操作步骤

1. 运行准备命令，为所有 `ai_weight >= 40` 的话题精确切取干净消息（优先使用 `msg_ids` / `msg_ranges`，兼容缺失时回退 `time_range` 并打印警告），并按**总消息数阈值**自动打包为批次（默认 `--batch-max-messages 2000`；不超过阈值时仅生成 **1 批**，由单个子代理顺序处理全部话题；超过阈值时自动拆为多批防止撑爆上下文）：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" prepare-2 --upload-dir "<UPLOAD_DIR>" [--batch-max-messages 2000]
   ```
   产物：
   - `tmp_prompts/2_manifest.json`（含 `total_batches`、`batches`、`dispatched_topic_ids`、`skipped_topic_ids`）
   - `tmp_prompts/2_batch_{batch_id}.json`（该批 `topic_ids`、并集裁剪后的 `ledger_snapshot`、`topic_files` 列表）
   - `tmp_prompts/2_topic_{topic_id}.json`（单话题精确消息、`parent_topic_hint`、元数据）

   （可选参数：`--batch-max-messages 0` 强制单子代理不拆批；`--full-ledger` 传入全量登记表。）

2. 派发执行：
   - 若 `dispatched_topic_ids` 为空（全部话题 `ai_weight < 40`），跳过派发直接执行 `bundle-2`。
   - 若 `total_batches == 1`：只派发 **1 个**子代理，按 `2_batch_1.json` 的 `topic_ids` 顺序逐话题处理。
   - 若 `total_batches > 1`：**一次性并行分发** `total_batches` 个批处理子代理（每批 1 个），各自顺序处理本批 `topic_ids`。
   - **断点续跑**：子代理每完成 1 个话题必须**立即写入** `2_topic_{topic_id}_output.json` 并自检；重跑时若某话题输出文件已存在且自检通过，可直接跳过。

3. 汇总与验证：确认所有批处理子代理返回 `[自检]` 确认（含本批完成的话题 ID 清单）后执行：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" bundle-2 --upload-dir "<UPLOAD_DIR>"
   python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<UPLOAD_DIR>" --stage 2
   ```
   （`bundle-2` 按整数 `topic_id` 排序，避免 `10` 排在 `2` 之前。）通过后声明 `[阶段 2 完成] → 进入阶段 2 后 Delta 合并...`。

---

## 角色（Prompt 模板——发送给批处理子代理）

你是阶段 2 的群聊总结助手，负责批次 `{batch_id}/{total_batches}`（话题列表：`{batch_topic_ids}`）。
请**逐个话题依次读取对应的 `tmp_prompts/2_topic_{topic_id}.json` → 完成分析 → 立即写入 `2_topic_{topic_id}_output.json` 并自检**，完成后再处理下一个话题。

> **关键防锚定规则**：在同一子代理中连续处理多个话题时，分析当前话题的 `personality_observations` **必须只依据当前话题消息中的具体言论（`evidence_msg_ids`）**，严禁把上一话题的性格标签或行为模式未经当前话题验证就直接沿用！

## 防幻觉铁律

Read `references/anti-hallucination.md` 获取完整规则。速查：

1. 禁止推断个人属性
2. 每一条关于"某人是什么/做了什么/说了什么"的陈述，必须标注来源消息编号
3. 归属精确到发言人，不确定时标注"[发言人待确认]"
4. 不确定的信息标注为"A自称/认为"
5. 消息未覆盖的细节用"未提及"留白
6. 不要把发言人 A 说的话归到发言人 B 头上
7. 性格特征必须基于**当前话题**具体言论推断，每项 trait 必须有 `evidence_msg_ids` 锚定。不得使用星座、MBTI 等外部归类体系
8. 噪音消息已在预处理中剔除，无需重复过滤

## 本批输入

- 批处理清单文件：`{BATCH_FILE_PATH}`（紧凑 JSON，包含 `topic_ids`、`topic_files` 与本批参与者并集裁剪后的 `ledger_snapshot`；**只在此文件读取一次登记表快照**）
- 逐话题数据文件：按 `topic_files` 顺序逐一读取（紧凑 JSON，内含 `topic_id`、`topic_name`、`time_range`、`participant_count`、`ai_weight`、`parent_topic_hint`、`messages_text`；不再重复携带 `ledger_snapshot`）

## 总结要求（按每个话题自身的 `ai_weight` 调整）

- `ai_weight ≥ 70`：`detailed` 详细总结（讨论脉络、各方观点、结论/决议、待办事项）
- `ai_weight 40–69`：`standard` 标准总结（讨论脉络 + 主要观点 + 结论）
- `ai_weight < 40`：已由流水线跳过，不会出现在批处理清单中
- 若 `parent_topic_hint` 非空（`branch` 分支话题），将其作为主话题背景参考，不要混淆归属。

## 单个话题输出格式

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

> 说明：`messages_text` 采用紧凑格式：`=== YYYY-MM-DD ===` 分天、`[HH:MM]` 仅在分钟变化时显示、`↳` 表示与上一条连续编号同发言人（跳号/跨天不折叠）、`[×N]` 为折叠的重复刷屏内容。编号均为**全局编号 `global_id`**，直接使用即可。若消息含 `[回复 ...]`、`[提及 ...]`、`[image: ...]`，请一并结合上下文判断归属。

---

## 逐话题持久化与自检指令（最高优先级——不可违反）

**不要等整批全部做完才写文件！** 每完成一个话题 `topic_id`，立即写入 `{UPLOAD_DIR}/2_topic_{topic_id}_output.json` 并回读自检：

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"
topic_id = <当前topic_id>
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
print(f"[自检] 话题{topic_id}已落盘校验 -> {path}")
```

本批全部话题写完并通过自检后，**不要在回复中复述任何话题 JSON**，仅返回一行：`[自检] 批次{batch_id}已完成话题 [...] → 本Agent完成`。
