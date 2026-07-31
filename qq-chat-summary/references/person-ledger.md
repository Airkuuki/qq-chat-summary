# 个人信息登记表 — 结构和生命周期

## 条目结构

```json
{
  "person": "发言人昵称",
  "field": "身份/职业 | 地域/籍贯 | 学校 | 单位 | 经历/事件 | 技能/特长 | 人际关系",
  "value": "具体内容（尽量保留原话）",
  "source_msg_ids": [12, 45],
  "status": "unverified | confirmed | disputed | verified_by_crosscheck | discarded",
  "context_confidence": "high | medium | low | unreliable",
  "context_assessment": "该条目出现的语境描述（≤50字）",
  "first_seen_stage": "阶段标识",
  "last_updated_stage": "阶段标识",
  "notes": "补充说明",
  "old_values": [{"old_value": "旧值", "corrected_by": "stage2"}],
  "disputed_versions": [{"value": "矛盾版本", "source_msg_id": 45, "reported_in": "stage2"}],
  "verification_chain": "stage1B→stage2_topic3_confirmed→stage2.5_verified"
}
```

- `old_values`：修正历史。每次 correction 时把旧值压入，`corrected_by` 记录修正来源阶段。
- `disputed_versions`：矛盾版本。dispute 时记录冲突值及其来源消息。
- `verification_chain`：交叉验证链（阶段2.5最终定级时填写），形如 `"stage1B→stage2_topic3_confirmed→stage2.5_verified"`，标记该条目经历的确认路径。

## context_confidence 评定标准

| 等级 | 判断依据 | 示例 |
|------|----------|------|
| **high** | 在严肃讨论中反复确认（≥3次独立提及）、有旁证（其他群友确认）、讨论脉络清晰一致 | "我在X大读研"在讨论考研经验的上下文中被提了3次，其他群友自然接受 |
| **medium** | 在相关话题中自然提及（1-2次）、语境合理、与其他已知信息不自相矛盾 | 群友在吐槽课程时说"我们学校的网速太差了"，语境表明他确实在该校读书 |
| **low** | 仅提及1次、上下文中无法确认是否为玩笑/夸张/角色扮演、但表达方式自然 | 群友说了一句"我以前在X大学的时候"，之后再未提及，也没有其他群友确认 |
| **unreliable** | 在有明显玩笑/玩梗/吹牛嫌疑的语境中提及、与其他信息矛盾、或说话人是已知的段子手 | 群友在明显吹牛的一段话中说"我当年在清华……"，上下文全是戏谑氛围 |

## 生命周期

```
阶段1B: 初建登记表          → ledger v1（首次扫描，标记初步 context_confidence）
阶段2: 逐话题校对          → 每个话题输出 ledger_delta（确认/修正/新增/矛盾）
阶段2后: 程序化合并delta   → ledger v2（合并所有delta，标记冲突待裁决）
阶段2.5: AI交叉验证裁决    → ledger v3（裁决冲突，最终确定 context_confidence，标记 verified_by_crosscheck / discarded）
阶段3: 最终登记表交付      → 仅输出 status=verified_by_crosscheck 或 confirmed 的条目，附带可信度标注
```

## 可信度在输出中的体现

```
"XX（据其自述，可信度：高）：在X大读大三 ← 在择校讨论中反复确认
 YY（据其自述，可信度：中）：从事XX工作 ← 在吐槽上班时自然提及
 ZZ（据其自述，可信度：低）：住在XX ← 仅提及1次，语境不明确"
```
