# 阶段3 — 全局摘要 + 群友性格分析 + 最终登记表交付

## 操作步骤

1. 读取以下全部输入（注意不要遗漏 `1_5_merged_topics.json` 与 `needs_human_review`）：
   - `1_5_merged_topics.json` 的 `data.topics`（含 `ai_weight < 40` 被跳过阶段 2 的话题及其 `summary_hint`）
   - `2_all_topics_bundle.json` 的 `data.topics`（阶段 2 总结与各话题 `personality_observations`）
   - `2_5_cross_validation.json` 的 `data.personality_audit` **与 `data.needs_human_review`**
   - `2_5_ledger_v3.json` 的 `data.ledger_v3`
2. AI 生成 `FINAL_SUMMARY.md`；其中**第三部分不要由 AI 手写复读阶段 2 JSON**，只输出独占一行的占位符：
   ```markdown
   <!-- AUTO_PART_3_TOPIC_SUMMARIES -->
   ```
3. 运行确定性回填、验证与清理：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" render-appendix --upload-dir "<UPLOAD_DIR>" --inject
   python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<UPLOAD_DIR>" --stage 3
   python "<SKILL_DIR>/assets/pipeline.py" cleanup --upload-dir "<UPLOAD_DIR>" --include-prompts
   ```
   （`render-appendix --inject` 会从 `1_5_merged_topics.json` + `2_all_topics_bundle.json` 按时间顺序原样生成完整第三部分，并替换占位符，同时另存 `3_part3_topic_summaries.md`。）

---

## 角色

你是一个群聊总结助手。以下是全量话题清单、逐话题总结、交叉验证结果与最终登记表。请生成一份结构清晰、严谨可信的全局摘要。

## 防幻觉铁律

Read references/anti-hallucination.md 获取完整规则。速查：

1. 只使用输入数据中已有的信息，不新增任何内容
2. 提及个人信息时必须附带"（据其自述，可信度：X）"限定语
3. 交叉验证中标记的矛盾项，标注"[存疑，待核实]"
4. 输入中没有的信息，写"未提及"而不是猜测填充
5. 废弃条目（`status=discarded`）的信息不得在摘要中出现
6. 性格描述必须基于具体言论，不得使用星座/MBTI 等外部归类体系

## 输入数据

- 全量合并后话题清单（含 `<40` 跳过话题的 `summary_hint`）：`{MERGED_TOPICS_JSON}`
  - 来源：`upload_dir/1_5_merged_topics.json` 的 `data.topics`
- 阶段 2 话题总结与性格观察：`{ALL_TOPIC_SUMMARIES_JSON}`
  - 来源：`upload_dir/2_all_topics_bundle.json` 的 `data.topics`
- 性格审计：`{PERSONALITY_AUDIT_JSON}`
  - 来源：`upload_dir/2_5_cross_validation.json` 的 `data.personality_audit`
- 待人工复核清单：`{NEEDS_HUMAN_REVIEW_JSON}`
  - 来源：`upload_dir/2_5_cross_validation.json` 的 `data.needs_human_review`
- 最终登记表：`{LEDGER_V3_JSON}`
  - 来源：`upload_dir/2_5_ledger_v3.json` 的 `data.ledger_v3`

## 输出原则

1. **详尽优先**：在不编造、不推断的前提下尽可能详实。
2. **事实性不可妥协**：没有 `source_msg_id` 支撑或可信度为 `low` 时如实标注，绝不靠常识补全。
3. **不重复**：话题详述讲脉络，性格分析引述言论不复述整段剧情，信息速查只列要点。
4. **第三部分交由脚本确定性渲染**：严格保留 `<!-- AUTO_PART_3_TOPIC_SUMMARIES -->` 占位符，节省输出 token 并杜绝复述失真或截断。

## 输出格式（七部分）

### 第一部分：讨论总览

1. **概览**：本次讨论覆盖话题数、总参与人数、整体氛围
2. **话题时间线**：按 `time_range` 起始时间升序排列所有话题（含 `ai_weight < 40` 的话题）：话题名 | 时间 | 参与人数 | 热度 | 详细说明摘要
   - `ai_weight ≥ 70` 标记 `★`，`ai_weight < 40` 标记 `-`

### 第二部分：话题详述（按时间顺序）

3. **重点话题详述**（`ai_weight ≥ 70`）：展开起因、讨论脉络、各方观点、结论、待办
4. **标准话题概要**（`ai_weight 40–69`）：每个话题 2–3 句话概括
5. **轻量话题速览**（`ai_weight < 40`）：直接使用 `summary_hint` 一句话概括

<!-- AUTO_PART_3_TOPIC_SUMMARIES -->

### 第四部分：待办与决议

6. 汇总所有话题中的 `action_items` 和 `conclusion`，按话题出现顺序排列

### 第五部分：群友性格分析

7. 从所有 `personality_observations` 中按发言人聚合（参照 `references/personality-analysis.md`）：
   a) **性格标签**：`consistent_traits` 优先，`single_observation` 标注 `[样本量=1]`，每项附带一句原文引述及消息编号。
   b) **典型行为模式**：汇总 `behavior_pattern`，单次观察标 `[样本量=1]`。
   c) **讨论角色倾向**：统计 `role_in_discussion` 分布。
   d) **语气特点**：汇总 `tone` 连贯性或变化。
   e) **性格画像**：
      - 多话题数据（≥2 个话题）：3–5 句综合描述，锚定 `evidence_msg_ids`，如有矛盾观察（`conflicting_traits`）如实并列。
      - 单话题数据：2–3 句并标注 `[样本量=1，基于话题X]`，相应降低确定性。
      - 禁用星座/MBTI/血型/生肖等外部归类体系。

### 第六部分：群友信息速查（附件）

8. 从 `ledger_v3` 提取 `status=verified_by_crosscheck` 或 `confirmed` 的条目，按发言人分组：
   ```
   XX（据其自述，可信度：高）：在X大读大三 ← 在择校讨论中反复确认
   YY（据其自述，可信度：中）：从事XX工作 ← 在吐槽上班时自然提及
   ZZ（据其自述，可信度：低）：住在XX ← 仅提及1次，语境不明确
   ```

### 第七部分：待人工复核

9. 列出 `needs_human_review` 中全部矛盾项，每项标注源消息编号与无法裁决原因；若无则写“无待人工复核项”。

---

## 持久化输出指令（最高优先级）

生成 Markdown 后立即写入 `{UPLOAD_DIR}/FINAL_SUMMARY.md`（使用 UTF-8 编码）：

```python
import os

upload_dir = "{UPLOAD_DIR}"
path_md = os.path.join(upload_dir, "FINAL_SUMMARY.md")
content = <你的markdown总结（第三部分保留 <!-- AUTO_PART_3_TOPIC_SUMMARIES -->）>
with open(path_md, "w", encoding="utf-8") as f:
    f.write(content)
assert "<!-- AUTO_PART_3_TOPIC_SUMMARIES -->" in content, "请保留第三部分占位符"
print(f"[最终输出] 群聊总结草稿 -> {path_md}")
```

随后母 Agent 立即执行 `pipeline.py render-appendix --upload-dir "<UPLOAD_DIR>" --inject` 完成最终产物并运行 `verify --stage 3`。
