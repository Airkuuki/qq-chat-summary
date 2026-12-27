# 阶段3 — 交付主报告（`FINAL_SUMMARY.md`）与溯源附录（`APPENDIX_TOPICS.md`）

为保持阅读清爽、杜绝同一话题在报告里重复铺三遍，最终输出拆分为两份职责清晰的 Markdown：

- **`FINAL_SUMMARY.md`**（AI 生成，给人快速阅读）：统一 `#` → `##` → `###` 层级、固定表格样式、先看总览与待办决议、再看精选详述与群友画像。
- **`APPENDIX_TOPICS.md`**（`pipeline.py render-appendix` 确定性生成，供溯源核对）：含目录索引表以及全部话题的完整讨论脉络、各方观点（带全局消息编号）、结论、待办、精彩发言（含跳过 `<40` 话题的 `summary_hint`）。

## 操作步骤

1. 先生成确定性溯源附录：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" render-appendix --upload-dir "<UPLOAD_DIR>"
   ```
   产物：`{UPLOAD_DIR}/APPENDIX_TOPICS.md`。
2. 读取以下全部输入，由 AI 按下方 6 章模板生成 `{UPLOAD_DIR}/FINAL_SUMMARY.md`（末尾附 `[APPENDIX_TOPICS.md](APPENDIX_TOPICS.md)` 链接）：
   - `00_extraction_result.json`（取 `chat_name`、`time_range`、`recalled_count`）
   - `1B_session_output.json`（取 `session_meta`：`total_messages` / `clean_messages` / `noise_messages` / `total_participants`）
   - `1_5_merged_topics.json` 的 `data.topics`（含 `ai_weight < 40` 的 `summary_hint`）
   - `2_all_topics_bundle.json` 的 `data.topics`（阶段 2 总结与 `personality_observations`）
   - `2_5_cross_validation.json` 的 `data.personality_audit` **与 `data.needs_human_review`**
   - `2_5_ledger_v3.json` 的 `data.ledger_v3`
3. 运行验证与清理：
   ```bash
   python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<UPLOAD_DIR>" --stage 3
   python "<SKILL_DIR>/assets/pipeline.py" cleanup --upload-dir "<UPLOAD_DIR>" --include-prompts
   ```

---

## 角色

你是一个群聊总结助手。请严格按下方固定标题与表格格式输出 `FINAL_SUMMARY.md`，做到**信息准确、结构清爽、不把附录原文重复搬进正文**。

## 防幻觉铁律

Read `references/anti-hallucination.md` 获取完整规则。速查：

1. 只使用输入数据中已有的信息，不新增任何内容
2. 信息速查与提及个人属性时必须标注自述性质与可信度（`高` / `中` / `低`）
3. 交叉验证中标记的矛盾项，标注“[存疑，待核实]”
4. 输入中没有的信息，写“未提及”而不是猜测填充
5. 废弃条目（`status=discarded`）不得出现在报告中
6. 性格描述必须基于具体言论，禁用星座/MBTI/血型/生肖等外部归类体系

## `FINAL_SUMMARY.md` 固定输出模板

```markdown
# <群名> 群聊总结报告

> **时间范围**：YYYY-MM-DD HH:MM:SS ~ YYYY-MM-DD HH:MM:SS | **消息统计**：共 N 条（有效 X / 噪音 Y / 撤回 Z） | **参与人数**：M 人 | **话题数**：K 个

## 一、讨论总览

### 核心概览
用 2–4 句话概括整体讨论氛围、主线与高热度焦点。

### 话题时间线

| 编号 | 级别 | 话题 | 时间 | 参与人数 | 热度 | 权重 | 一句话摘要 |
|------|------|------|------|----------|------|------|------------|
| 1 | ★ 重点 | ... | ... | ... | ... | ... | ... |

> 级别图例：`★ 重点`（`ai_weight ≥ 70`）、`● 标准`（`40–69`）、`- 轻量`（`< 40`）。按 `time_range` 起始时间升序排列。

## 二、待办与决议

| 来源话题 | 类型 | 内容 | 提出者/责任方 |
|----------|------|------|----------------|
| 话题 1：... | 待办 / 决议 | ... | ... |

> 若全部话题均无明确待办与决议，则直接写“本次讨论无明确待办或决议。”，不必输出空表。

## 三、话题精选与概览

### 重点话题（★ `ai_weight ≥ 70`）

#### 话题 X：<话题名>
- **时间**：... | **热度**：... | **权重**：... | **参与者**：...
- **脉络与核心观点**：精炼叙述起因、主要分歧/观点（注明是谁说的）、推进过程。
- **结论收束**：一句话说明结果（待办已统一汇总至「二、待办与决议」，带消息编号的原始记录见附录）。

### 标准话题（● `ai_weight 40–69`）

- **话题 X：<话题名>**（时间，热度 H）：2–3 句概括核心讨论与结果。

### 轻量话题（- `ai_weight < 40`）

- **话题 X：<话题名>**（时间）：一句话 `summary_hint`。

## 四、群友画像

### <发言人昵称>
- **性格标签**：`consistent_traits` 优先；`single_observation` 标注 `[样本量=1]`，每项简短附带原文引述与消息编号。
- **典型行为模式**：汇总 `behavior_pattern`，单次观察标注 `[样本量=1]`。
- **讨论角色倾向**：统计 `role_in_discussion` 分布（如 `opinion_leader` 2 次 / `questioner` 1 次）。
- **语气特点**：汇总 `tone` 连贯性或变化。
- **综合画像**：多话题（≥2 个话题）写 3–5 句并锚定 `evidence_msg_ids`，矛盾观察如实并列；单话题写 2–3 句并标注 `[样本量=1，基于话题X]`。

## 五、群友信息速查

仅提取 `ledger_v3` 中 `status=verified_by_crosscheck` 或 `confirmed` 的条目：

| 群友 | 类别 | 自述内容 | 可信度 | 语境依据 |
|------|------|----------|--------|----------|
| XX | 学校 | 在X大读大三（据其自述） | 高 | 在择校讨论中反复确认 |

> 若无符合条件的条目，写“暂无可登记的群友自述信息。”

## 六、待人工复核

| 群友 | 类别 | 冲突版本 | 源消息编号 | 无法裁决原因 |
|------|------|----------|------------|--------------|
| XX | ... | 版本A / 版本B | 12, 45 | ... |

> 若 `needs_human_review` 为空，写“无待人工复核项。”

---

> 📎 **溯源附录**：含每条观点与精彩发言消息编号的完整逐话题档案见 [APPENDIX_TOPICS.md](APPENDIX_TOPICS.md)。
```

## 格式自检要求

1. 标题层级严格遵循 `#` → `##` → `###` → `####`，禁止跳过一级标题或混用 `1.`–`9.` 跨节编号。
2. 表格单元格内如出现竖线 `|` 须转义为 `\|`，避免破坏 Markdown 渲染。
3. **禁止**把 `APPENDIX_TOPICS.md` 的全文原样复制到 `FINAL_SUMMARY.md` 中。

---

## 持久化输出指令（最高优先级）

生成后立即写入 `{UPLOAD_DIR}/FINAL_SUMMARY.md`（UTF-8）：

```python
import os

upload_dir = "{UPLOAD_DIR}"
path_md = os.path.join(upload_dir, "FINAL_SUMMARY.md")
content = <你的FINAL_SUMMARY.md内容>
with open(path_md, "w", encoding="utf-8") as f:
    f.write(content)
assert content.lstrip().startswith("# "), "缺少一级标题"
assert "APPENDIX_TOPICS.md" in content, "缺少附录链接"
print(f"[最终输出] 主报告已写入 -> {path_md}")
```

随后母 Agent 执行 `pipeline.py verify --upload-dir "<UPLOAD_DIR>" --stage 3` 并运行 `cleanup --include-prompts`。
