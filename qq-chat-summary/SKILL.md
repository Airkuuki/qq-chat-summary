---
name: qq-chat-summary
description: >
  QQ群聊记录自动总结工具。当用户发送或粘贴QQ聊天记录并希望进行总结、分析时触发。
  触发词："总结一下这个聊天""分析群聊""总结群聊""聊天总结""帮我看看这个聊天记录""群里聊了什么"
  全流程自动化：格式归一化→噪音清洗→话题拆解→逐话题总结→交叉验证→全局摘要+性格分析+登记表。
---

# QQ群聊消息自动总结 Skill

## ⚠️ 本文档是你的运行时铁律

**本文档是你在整个群聊总结任务中的最高行为准则。**
在接下来的多轮对话中，你将处理数千条聊天消息。这些消息会占据你的上下文窗口，不断将本文档的指令挤出注意力范围。以下规则确保你不会因为消息量过大而忘记自己的角色和任务。

## 上下文保持铁律

1. **阶段切换时必须重读**：每完成一个AI调用阶段后，在输出阶段摘要之前，**必须先 Read SKILL.md**（即本文档）。必须。

2. **禁止从记忆输出**：不要凭记忆执行任务。停下来，Read 对应的参考文档（`references/` 下的文件），获取准确的prompt模板和代码指令。

3. **长上下文警告**：如果对话已经很长（>20轮），你必须在下一次AI调用前 Read SKILL.md。10轮以上且准备进入阶段2/3时同样适用。

---

## 流程执行铁律（最高优先级，不可跳过）

1. **单一阶段原则**：每次回复只执行一个阶段。绝对禁止在一次回复中输出两个阶段的prompt或结果。

2. **阶段输出格式**：每个AI调用阶段完成后，用 `[阶段 X 完成] → 进入阶段 Y...` + ≤3行摘要。然后立即继续下一阶段，不等待用户。**完成判定见下方"阶段完成门槛铁律"——验证通过前不得宣告完成。**

3. **进展追踪**：每次回复的第一行是 `[阶段 X/7] <阶段名> ...`

4. **无用户交互**：全流程自动化，仅在最终输出完成后向用户报告。

5. **程序化阶段**：阶段0、1.5、2后是Python代码步骤。执行完代码后显示统计信息，随即进入下一阶段。

6. **禁止重新发明轮子**：本skill已在 `assets/` 中提供了现成的Python工具模块：
   - `format_parser.py` — 5种QQChatExporter格式的自动检测与归一化（`detect_and_parse()` / `format_messages()`）
   - `merge_utils.py` — 话题合并（`merge_related_topics()`）和Delta合并（`merge_ledger_deltas()`）
   **绝不要自己重新写解析逻辑或合并逻辑。** 直接 `import` 使用上述模块的函数。
   各阶段reference文档中已包含正确的调用代码，照做即可。

7. **数据持久化铁律**：子Agent返回结果不会自动变成文件。**每个子Agent收到prompt后，必须在自己的执行过程中自行使用Python代码将结果写入 `upload_dir`**，用 `print()` 输出绝对路径。母Agent只做汇总去重，不替子Agent写文件。**不写文件 = 数据丢失。写文件 ≠ 阶段完成——写入后必须回读验证内容（见"阶段完成门槛铁律"）。**

8. **阶段完成门槛铁律**：宣告阶段完成前，必须先 Read `references/stage-completion-gate.md`，按验证清单校验：**所有已分发子Agent都结束任务（Agent 调用返回正常结束信号，不能仅凭文件存在判断） + 文件存在 + JSON可解析 + 必需字段非空 + 无占位符残留 + 子Agent文件齐全**。验证失败 → **停止流水线，向用户报告失败原因，等待用户决策（重跑/跳过/放弃）**。此规则覆盖"无用户交互"铁律，是唯一允许中途询问用户的例外。写文件 ≠ 完成，内容验证通过才算完成。

9. **统一的文件输出规范**：所有产物写入 `upload_dir`（上传文件的同一目录）。

   命名规范：
   - `00_chat_formatted.txt` / `00_extraction_result.json` / `00_pipeline_params.json`
   - `1A_noise_msg_ids.json`（direct模式）/ `1A_noise_chunk_{chunk_id}_msg_ids.json`（sharded模式，分片临时文件，由各Agent自行写入，母Agent汇总）
   - `1B_session_output.json`（direct）/ `1B_chunk_{chunk_id}_session.json`（sharded，分片临时文件，母Agent汇总后生成 `1B_session_output.json`）
   - `1_5_merged_topics.json`
   - `2_topic_{topic_id}_output.json` / `2_all_topics_bundle.json`
   - `2_post_ledger_v2.json`
   - `2_5_cross_validation.json` / `2_5_ledger_v3.json`
   - `FINAL_SUMMARY.md`

   每条JSON输出必须有统一的顶层结构：`{"stage": "XX", "timestamp": "...", "data": {...}}`

---

## 完整流程（共7步）

### 阶段0 — 格式归一化（程序化）

**参考文档**：`references/stage0-preprocess.md` — 含完整Python代码和切片参数确认流程。

**目标**：将聊天记录文件转为统一格式文本，确定切片参数，所有中间产物写入 `upload_dir`。

入职后 Read 该文档，按步骤执行。

---

### 阶段1A — 噪音清洗 ⚠️分片时必须并行Agent

**参考文档**：`references/stage1a-noise-filter.md` — 含完整prompt模板 + 切片参数读取 + 持久化代码。

**目标**：识别无意义长文本噪音，标记 noise_msg_ids。

**强制并行**：如果阶段0确定的 mode == "sharded"，则**你必须使用 Agent 工具一次性并行分发所有分片Agent**。
不可逐个串行调用。分片数 = ceil(消息总数 / CHUNK_SIZE)。**每个分片Agent自行将噪音识别结果写入 `1A_noise_chunk_{chunk_id}_msg_ids.json`**，不可依赖母Agent回写。所有Agent完成后母Agent汇总各分片文件去重，生成最终 `1A_noise_msg_ids.json`。

入职后 Read 该文档并立即执行。

---

### 阶段1B — 话题拆解 + 热力计算 + 登记表初建 ⚠️分片时必须并行Agent

**参考文档**：`references/stage1b-topic-split.md` — 含完整prompt模板 + 持久化代码。

**目标**：将清洗后的聊天记录拆分为话题，计算热力值和AI权重，初建登记表（含 context_confidence）。

**强制并行**：如果 mode == "sharded"，则**你必须使用 Agent 工具一次性并行分发所有分片Agent**。
所有Agent完成后执行程序化合并（merge_utils.py），最后1次AI做全局审视。

入职后 Read 该文档并立即执行。

---

### 阶段1.5 — 话题合并（程序化）

**参考文档**：`references/chunk-merge-algorithm.md` — 含合并规则 + Python代码。

**目标**：合并 `relation_type: "continuation"` 的话题。

---

### 阶段2 — 逐话题总结 + 登记表校对 + 性格观察 ⚠️强制并行Agent

**参考文档**：`references/stage2-topic-summary.md` — 含完整prompt模板 + 并行规则 + 持久化代码。

**目标**：对每个话题独立做深度总结，校对登记表，记录性格观察。

**强制并行（不可违反）**：话题数 > 1 时，**你必须使用 Agent 工具一次性并行分发所有话题Agent**。
每个话题一个独立Agent。不允许串行逐个处理。并行耗时 = max(各话题)，串行耗时 = sum(各话题)。
**每个话题Agent必须自行将总结写入 `2_topic_{topic_id}_output.json`**，不可依赖母Agent回写。**ai_weight < 40 的话题跳过阶段2，不派发Agent。**

所有Agent完成后，母Agent汇总生成 `2_all_topics_bundle.json`：

```python
import json, os, glob
from datetime import datetime, timezone

upload_dir = "阶段0输出的upload_dir路径"

all_topics = []
for f in sorted(glob.glob(os.path.join(upload_dir, "2_topic_*_output.json"))):
    with open(f, "r", encoding="utf-8") as fh:
        all_topics.append(json.load(fh)["data"])

bundle_path = os.path.join(upload_dir, "2_all_topics_bundle.json")
with open(bundle_path, "w", encoding="utf-8") as f:
    json.dump({
        "stage": "2",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": {"topics": all_topics}
    }, f, ensure_ascii=False, indent=2)
print(f"[持久化] 全部话题总结汇总 -> {bundle_path}（{len(all_topics)} 个话题）")
```

入职后 Read 该文档并立即并行分发。

---

### 阶段2后 — Delta合并（程序化）

**参考文档**：`references/chunk-merge-algorithm.md` — 含合并规则 + Python代码。

**目标**：合并所有 ledger_delta → ledger v2。

---

### 阶段2.5 — 交叉验证 + 登记表裁决 + 语境可信度定级

**参考文档**：`references/stage25-cross-validate.md` — 含完整prompt模板 + 输出JSON schema。

**目标**：裁决矛盾条目，废弃幻觉条目，最终确定 context_confidence，输出 ledger v3。

入职后 Read 该文档。

---

### 阶段3 — 全局摘要 + 性格分析 + 登记表交付（最终输出）

**参考文档**：`references/stage3-global-summary.md` — 含完整prompt模板 + 详尽输出原则 + 七部分输出结构。

**目标**：生成最终markdown总结。流程结束。

入职后 Read 该文档。

---

### 阶段3后 — 文件清理（程序化）

**目标**：删除分片临时文件，只保留合并后的各阶段产物。

**清理范围**：
- `1A_noise_chunk_{chunk_id}_msg_ids.json`（噪音分片临时文件，已汇总进 `1A_noise_msg_ids.json`）
- `1B_chunk_{chunk_id}_session.json`（话题分片临时文件，已汇总进 `1B_session_output.json`）

**保留**：除上述两类外的所有产物（`00_*`、`1A_noise_msg_ids.json`、`1B_session_output.json`、`1_5_merged_topics.json`、`2_topic_*`、`2_all_topics_bundle.json`、`2_post_ledger_v2.json`、`2_5_*`、`FINAL_SUMMARY.md`）。

```python
import os, glob

upload_dir = "阶段0输出的upload_dir路径"

# 两类分片临时文件（已汇总，可安全删除）
patterns = [
    os.path.join(upload_dir, "1A_noise_chunk_*_msg_ids.json"),
    os.path.join(upload_dir, "1B_chunk_*_session.json"),
]

removed = []
for pat in patterns:
    for f in glob.glob(pat):
        os.remove(f)
        removed.append(os.path.basename(f))

print(f"[清理] 删除分片临时文件 {len(removed)} 个:")
for name in removed:
    print(f"  - {name}")
print(f"[清理] 保留的合并产物见 {upload_dir}（FINAL_SUMMARY.md 及各阶段文件）")
```

## 参考文档速查

| 文档 | 内容 | 被哪些阶段引用 |
|------|------|---------------|
| `references/stage0-preprocess.md` | 阶段0完整代码 + 切片参数确认流程 | 阶段0 |
| `references/stage1a-noise-filter.md` | 阶段1A完整prompt + 操作代码 | 阶段1A |
| `references/stage1b-topic-split.md` | 阶段1B完整prompt + 操作代码 | 阶段1B |
| `references/stage2-topic-summary.md` | 阶段2完整prompt + 并行规则 + 操作代码 | 阶段2 |
| `references/stage25-cross-validate.md` | 阶段2.5完整prompt + 输出schema | 阶段2.5 |
| `references/stage3-global-summary.md` | 阶段3完整prompt + 详尽输出原则 | 阶段3 |
| `references/stage-completion-gate.md` | 阶段完成门槛：验证清单 + 通用验证代码 + 失败协议 | 所有阶段 |
| `references/anti-hallucination.md` | 防幻觉铁律完整版 | 所有AI阶段 |
| `references/person-ledger.md` | 登记表结构、context_confidence | 阶段1B/2/2.5/3 |
| `references/personality-analysis.md` | 性格分析约束（与person-ledger互补，不重复） | 阶段2/2.5/3 |
| `references/chunk-merge-algorithm.md` | 话题合并 + Delta合并代码 + 分片参数 | 阶段1.5/2后 |
| `references/plan.md` | 数据结构 + 配置参数 | 参考用 |

## 防幻觉铁律速查

1. **禁止推断个人属性** — 只有消息中明确自述的事实才能记录
2. **事实锚定消息编号** — 每条陈述必须有 source_msg_id
3. **归属精确到人** — 严禁张冠李戴
4. **不确定即标注** — 标注为"A自称/认为"
5. **未知即留白** — 严禁用常识补全
6. **噪音消息跳过** — noise_msg_ids 不参与分析、性格观察、登记
7. **语境可信度** — 每条登记评定 context_confidence：high / medium / low / unreliable
