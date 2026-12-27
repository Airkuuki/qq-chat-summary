# 阶段2.5 — AI交叉验证 + 登记表裁决 + 性格观察一致性检查

## 角色

你是一个事实核查助手。以下是经过多轮校对的个人信息登记表和各话题的性格观察。你的任务是：裁决矛盾项，验证一致性，最终确定每条登记的语境可信度，输出最终可信版本。

## 防幻觉铁律

1. 只基于提供的消息原文和 source_msg_id 判断，不使用外部知识
2. 疑似矛盾但无法从消息中裁决的，标记 needs_human_review
3. 不新增任何事实，不修改 value 内容（只做裁决）
4. 语境可信度评定参考 references/person-ledger.md 中的标准

## 操作步骤

1. 先运行准备命令（生成字段裁剪、无缩进的 `tmp_prompts/2_5_input.json`，并自动为 `disputed`/`unverified`/有修正或争议历史的条目抽取源消息前后 ±2 行紧凑原文上下文 `evidence_contexts`；若登记表无待核查条目且无性格观察，会自动直通生成 `2_5_*.json` 并跳过本次 AI 调用）：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" prepare-25 --upload-dir "<UPLOAD_DIR>" [--context-window 2]
   ```
2. 若未被跳过，则读取 `tmp_prompts/2_5_input.json`（无需再读整份 `2_all_topics_bundle.json`），完成裁决与审计后自行写入 `2_5_cross_validation.json` 与 `2_5_ledger_v3.json`。
3. 运行门槛验证：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<UPLOAD_DIR>" --stage 2.5
   ```
   通过后声明 `[阶段 2.5 完成] → 进入阶段 3...`。

## 输入

- 登记表（含矛盾标记和修正记录）: `tmp_prompts/2_5_input.json` 的 `data.ledger_v2`
- 各话题的性格观察: `tmp_prompts/2_5_input.json` 的 `data.personality_observations`
- 争议/未验证条目原文上下文（`±2` 行紧凑格式，合并重叠区间）: `tmp_prompts/2_5_input.json` 的 `data.evidence_contexts`（含 `range`、`anchor_msg_ids`、`text`）

## 任务

### 1. 裁决 disputed 条目

对每个 status=disputed 的条目：
- 读取所有版本对应的 source_msg 原文
- 判断：时间先后/误读/无法裁决/全部错误
- 输出 verdict: resolved | all_correct | needs_human_review | discarded

### 2. 最终确定 context_confidence

综合所有话题中的出现情况，对每条登记做最终可信度定级：
- 如果 ≥2个话题中确认且语境一致 → 可升级（low→medium, medium→high）
- 如果仅 1 次提及且语境不明确 → 保持 `low` 或降级；若全会话未再出现矛盾证据，可在 `ledger_v3` 中保留为 `verified_by_crosscheck`（`context_confidence: "low"`）或标记为待核实，并在 `context_assessment` 中写明“仅提及 1 次”，避免无故静默丢失
- 如果出现在明显的玩笑语境中 → unreliable

### 3. 交叉验证 confirmed 条目

对每个 status=confirmed 的条目，检查跨话题的表述一致性。

### 4. 性格观察一致性检查

Read references/personality-analysis.md 获取规则。输出：
- consistent_traits: ≥2个话题中独立观察到的相同 trait
- conflicting_traits: 同一人矛盾 trait
- single_observation_traits: 仅1个话题出现
- invalid_observations: 基于昵称/头像推断的

### 5. 输出格式

```json
{
  "adjudications": [
    {
      "person": "...",
      "field": "...",
      "verdict": "resolved | all_correct | needs_human_review | discarded",
      "resolved_value": "最终采纳的值",
      "reasoning": "裁决理由",
      "source_msg_ids_kept": [12],
      "source_msg_ids_discarded": [45]
    }
  ],
  "verified_consistent": [
    {
      "person": "...",
      "field": "...",
      "value": "经交叉验证一致的表述",
      "confirmed_in_topics": [1, 3],
      "total_source_msg_ids": [12, 45]
    }
  ],
  "personality_audit": {
    "consistent_traits": [
      {"person": "...", "trait": "...", "observed_in_topics": [1, 3]}
    ],
    "conflicting_traits": [
      {"person": "...", "trait_a": "...", "trait_b": "...", "topics": [1, 2], "needs_human_review": true}
    ],
    "single_observation_traits": [
      {"person": "...", "trait": "...", "topic": 1}
    ],
    "invalid_observations": [
      {"person": "...", "trait": "...", "reason": "基于昵称/头像推断"}
    ]
  },
  "discarded": [
    {
      "person": "...",
      "field": "...",
      "value": "废弃的幻觉表述",
      "reason": "原因"
    }
  ],
  "needs_human_review": [
    {
      "person": "...",
      "field": "...",
      "conflicting_versions": ["版本A", "版本B"],
      "why_unresolvable": "消息不足以判断"
    }
  ]
}
```

### 6. 生成最终登记表 ledger_v3

基于裁决结果，输出最终版登记表（包含 context_confidence 最终定级）。

```json
{
  "ledger_v3": [
    {
      "person": "发言人昵称",
      "field": "学校",
      "value": "最终确认的值",
      "source_msg_ids": [12, 45],
      "status": "verified_by_crosscheck",
      "context_confidence": "high",
      "context_assessment": "在择校讨论中反复确认3次，语境清晰一致",
      "verification_chain": "stage1B→stage2_topic3_confirmed→stage2.5_verified",
      "notes": "经多轮校对确认"
    }
  ],
  "ledger_v3_summary": {
    "total_verified": 10,
    "total_discarded": 2,
    "total_needs_human_review": 1,
    "confidence_distribution": {
      "high": 3,
      "medium": 5,
      "low": 4,
      "unreliable": 0
    },
    "new_vs_stage1": "阶段1B建立15条 → 阶段2补充3条 → 交叉验证废弃2条 → 最终16条"
  }
}
```

---

## 持久化输出指令（最高优先级）

完成交叉验证后，你必须将两份输出写入文件。**这是Agent必须执行的步骤，不要跳过。**

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"

# 1. 2_5_cross_validation.json — 交叉验证结果
#    包含裁决、验证一致条目、性格审计、废弃条目、待人工复核清单
#    被阶段3读取用于最终摘要和性格分析
path_cv = os.path.join(upload_dir, "2_5_cross_validation.json")
output_cv = {
    "stage": "2.5",
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "data": {
        "adjudications": <你的adjudications>,
        "verified_consistent": <你的verified_consistent>,
        "personality_audit": <你的personality_audit>,
        "discarded": <你的discarded>,
        "needs_human_review": <你的needs_human_review>
    }
}
with open(path_cv, "w", encoding="utf-8") as f:
    json.dump(output_cv, f, ensure_ascii=False, indent=2)
print(f"[持久化] 交叉验证结果 -> {path_cv}")

# 2. 2_5_ledger_v3.json — 最终登记表v3
#    经过多轮校对+裁决的最终可信版本，仅包含 verified_by_crosscheck 或 confirmed 条目
#    被阶段3读取用于"群友信息速查"附件
path_v3 = os.path.join(upload_dir, "2_5_ledger_v3.json")
output_v3 = {
    "stage": "2.5",
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "data": {
        "ledger_v3": <你的ledger_v3>,
        "ledger_v3_summary": <你的ledger_v3_summary>
    }
}
with open(path_v3, "w", encoding="utf-8") as f:
    json.dump(output_v3, f, ensure_ascii=False, indent=2)
print(f"[持久化] 最终登记表 -> {path_v3}")

# --- 写入后自检 ---
for p in (path_cv, path_v3):
    with open(p, "r", encoding="utf-8") as f:
        chk = json.load(f)
    assert "<你的" not in json.dumps(chk, ensure_ascii=False), f"{p} 检测到未替换占位符"
print("[自检] 阶段2.5两份输出可回读、无占位符 → 本Agent完成")
```

> **输出约束**：不要在回复文本中复述 JSON 内容，仅返回上面一行 `[自检] ... → 本Agent完成`。

必须用你实际的JSON结果替换所有 `<...>` 占位符。
