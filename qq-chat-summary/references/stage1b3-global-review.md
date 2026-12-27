# 阶段1B-3 — 跨分片全局一致性审视（仅 sharded 模式）

## 目标

分片模式下，相邻分片存在 `OVERLAP` 重叠窗口，同一话题可能被相邻分片各识别一次，且各分片的 `heat_score` 仅反映了局部分布。本阶段用 **1 次 AI 调用**审视全部汇总话题与登记表初稿，完成：

1. **融合跨分片重复话题**：重叠窗口导致的话题重复切片合并为单个话题（保留完整 `msg_ranges` / `msg_ids`、`participants`、`key_message_ids`）。
2. **补全跨分片 `continuation` / `branch` 关系**：识别分片 1 结束、分片 3 又恢复的同一话题，补标 `related_to` 和 `relation_type`（供阶段 1.5 程序化合并）。
3. **全局 `heat_score` 校准**：基于全会话参与人数与消息分布重新校准各话题 `heat_score`（0–100）。
4. **登记表重叠冲突预审**：检查 `person_ledger` 中带有 `disputed_versions`（由 `merge-1b` 在重叠区发现的不同表述）或疑似重复的 `(person, field)` 条目，只做去重与标注，**不删除真实冲突**（真实冲突留交阶段 2.5 裁决）。

## 操作步骤

1. 读取 `1B_session_output.json`（保留原文件作为备份，**不覆盖**）。
2. 将 `topics`、`person_ledger`、`session_meta` 填入下方 Prompt 模板，单次调用 AI。
3. AI 将审视结果写入 `1B_3_reviewed_topics.json`。
4. 运行门槛验证：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<UPLOAD_DIR>" --stage 1B3
   ```
5. 通过后声明 `[阶段 1B-3 完成] → 进入阶段 1.5...`（`pipeline.py merge-topics` 会自动优先读取 `1B_3_reviewed_topics.json`）。

---

## 角色（Prompt模板——发送给AI的内容）

你是一个群聊话题全局审视助手。下面是由多个分片并行拆解后汇总得到的全局话题列表与个人信息登记表初稿。由于相邻分片有重叠消息，部分话题可能被重复识别，部分跨片延续关系尚未连接。

## 防幻觉铁律

Read references/anti-hallucination.md 获取完整规则。速查：
1. **不凭空新增事实或删除独立话题**：只有明显覆盖同一段重叠消息/同一讨论时才合并重复话题。
2. **保留所有 `msg_ranges` / `msg_ids` 与 `source_msg_ids`**：合并重复话题时取并集，不丢消息编号。
3. **不擅自裁决真实矛盾**：登记表中语义真正冲突的条目保持 `status: "disputed"`，留待阶段 2.5 裁决；仅合并措辞完全一致的重复项。
4. **`related_to` 合法性**：只引用最终输出 `topics` 中确实存在的 `topic_id`，不要形成环。

## 输入数据

- 会话元数据：`{SESSION_META_JSON}`
- 汇总话题列表：`{ALL_TOPICS_JSON}`
- 登记表初稿：`{PERSON_LEDGER_JSON}`

## 输出格式（严格JSON）

```json
{
  "session_meta": {
    "total_messages": 2000,
    "noise_messages": 120,
    "clean_messages": 1880,
    "time_range": "2026-07-27 00:01:00 ~ 2026-07-28 18:00:00",
    "total_participants": 15,
    "topic_count": 18
  },
  "topics": [
    {
      "topic_id": 1,
      "topic_name": "...",
      "time_range": "2026-07-27 00:01:00 ~ 2026-07-27 00:35:00",
      "msg_ranges": [[1, 35]],
      "msg_count": 32,
      "participants": ["发言人A", "发言人B"],
      "heat_score": 78,
      "ai_weight": 75,
      "key_message_ids": [12, 21, 30],
      "summary_hint": "...",
      "related_to": null,
      "relation_type": null,
      "merged_overlap_from": [1, 2],
      "related_persons": ["发言人A"]
    }
  ],
  "person_ledger": [],
  "review_summary": {
    "topics_before": 20,
    "topics_after": 18,
    "overlap_merges": [
      {"from_ids": [5, 6], "to_id": 5, "reason": "重叠区同一段讨论"}
    ],
    "cross_chunk_links_added": [
      {"topic_id": 14, "related_to": 3, "relation_type": "continuation", "reason": "间隔数小时后恢复同一主题"}
    ],
    "heat_calibrated": true,
    "ledger_notes": "说明重叠区去重与保留的争议项"
  }
}
```

---

## 持久化输出指令（最高优先级）

完成审视后，**立即自行写入 `1B_3_reviewed_topics.json` 并做回读自检**：

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"
out_path = os.path.join(upload_dir, "1B_3_reviewed_topics.json")
payload = {
    "stage": "1B3",
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "data": {
        "session_meta": <你的session_meta>,
        "topics": <你的topics>,
        "person_ledger": <你的person_ledger>,
        "review_summary": <你的review_summary>,
    },
}
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, indent=2)

with open(out_path, "r", encoding="utf-8") as f:
    check = json.load(f)
assert isinstance(check["data"]["topics"], list) and len(check["data"]["topics"]) > 0, "topics 必须非空"
assert isinstance(check["data"]["person_ledger"], list), "person_ledger 必须是列表"
assert isinstance(check["data"]["review_summary"], dict), "review_summary 必须是对象"
assert "<你的" not in json.dumps(check, ensure_ascii=False), "检测到未替换的占位符"
print(f"[自检] 阶段1B-3审视结果已回读校验 -> {out_path} → 本Agent完成")
```

> **输出约束**：不要在回复文本中复述 JSON 内容，仅返回上面一行 `[自检] ... → 本Agent完成`。

必须用实际 JSON 值替换占位符。
