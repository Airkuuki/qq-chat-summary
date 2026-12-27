---
name: qq-chat-summary
description: >
  QQ群聊记录自动总结工具。当用户发送或粘贴QQ聊天记录并希望进行总结、分析时触发。
  触发词："总结一下这个聊天""分析群聊""总结群聊""聊天总结""帮我看看这个聊天记录""群里聊了什么"
  全流程自动化：格式归一化→分片复用(噪音清洗+话题拆解)→跨片全局审视→话题总结(单代理/超阈值自动分批)→交叉验证→全局摘要+性格分析+登记表。
---

# QQ群聊消息自动总结 Skill

## ⚠️ 本文档是你的运行时铁律

**本文档是你在整个群聊总结任务中的最高行为准则。**
在多轮对话处理数千条聊天消息时，遵循以下规则防止指令漂移：

1. **阶段切换时重读**：每完成一个 AI 阶段，在进入下一阶段前重读对应 `references/` 文档（长对话 >20 轮或进入阶段 2/3 前同步重读本文件）。
2. **禁止从记忆输出**：不要凭记忆拼凑 prompt 或命令，直接 Read 对应参考文档。
3. **单一阶段原则**：每次回复只执行一个阶段，第一行标注 `[阶段 X/7] <阶段名> ...`，结束后输出 `[阶段 X 完成] → 进入阶段 Y...` + ≤3 行摘要。

---

## 核心执行原则

1. **用户交互例外（仅两处）**：正常情况下全流程自动推进，无需中途确认；仅以下两种情况暂停并询问用户：
   - **阶段 0 切片确认**：消息量 > 1000 条且用户未在对话中显式指定切片参数时（见 `references/stage0-preprocess.md`）。
   - **阶段完成门槛失败**：任意阶段 `pipeline.py verify` 或子 Agent 完成状态校验失败时（见 `references/stage-completion-gate.md`）。

2. **统一使用 `assets/pipeline.py`（禁止内联重写解析/合并/拼接代码）**：
   本 Skill 的全部确定性步骤已收拢在 `assets/pipeline.py`（仅用 Python 标准库，`.xlsx` 可选依赖 `openpyxl`）。
   启动时确定 `<SKILL_DIR>` 为本 `SKILL.md` 所在目录（常见安装位置如 `~/.claude/skills/qq-chat-summary`，不要硬编码依赖 `__file__`）：
   - `format_parser.py` — 5 种 QQChatExporter 格式检测、归一化、`global_id` 分配、保留回复/提及/资源上下文
   - `merge_utils.py` — 话题合并（孤儿/成环保护、时间排序、`related_to` 重映射）、Delta 合并（冲突检测与未匹配告警）
   - `pipeline.py` — 所有程序化阶段统一 CLI

3. **数据持久化铁律**：子 Agent 返回结果不会自动变成文件。**每个子 Agent 必须在执行过程中自行将 JSON 写入 `upload_dir`** 并做回读自检。母 Agent 不替子 Agent 写文件。

4. **阶段完成门槛铁律**：宣告任何阶段完成前，必须核对：**所有已分发子 Agent 正常结束（返回 `[自检]` 确认） + 运行 `python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<upload_dir>" --stage <stage>` 通过**。失败即停止并按 `references/stage-completion-gate.md` 报告用户。

5. **子代理复用与独立核查平衡原则**：
   - **分片复用（1A+1B）**：每片只派发 **1 个**子代理，在同一上下文中完成该片的 1A 噪音清洗与 1B 话题拆解（消息只读 1 遍、保持跨片并行、显著提高缓存命中）。
   - **话题总结（阶段 2）**：默认用 **1 个**子代理顺序逐话题处理并立即落盘（高缓存命中 + 断点续跑）；当总消息数超过 `--batch-max-messages`（默认 2000）时自动拆为多批防爆上下文。
   - **独立核查保留（1B-3 与 2.5）**：阶段 1B-3 与阶段 2.5 必须使用独立调用，避免与分析代理同一上下文产生自我锚定。

6. **统一产物命名（全部写入 `upload_dir`）**：
   - `00_chat_formatted.txt` / `00_extraction_result.json` / `00_pipeline_params.json`
   - `1A_noise_msg_ids.json`（主文件）/ `1A_noise_chunk_{chunk_id}_msg_ids.json`（分片临时）
   - `1B_session_output.json`（主文件）/ `1B_chunk_{chunk_id}_session.json`（分片临时）
   - `1B_3_reviewed_topics.json`（分片模式阶段 1B-3 全局审视产物）
   - `1_5_merged_topics.json`
   - `2_topic_{topic_id}_output.json` / `2_all_topics_bundle.json`
   - `2_post_ledger_v2.json`
   - `2_5_cross_validation.json` / `2_5_ledger_v3.json`
   - `APPENDIX_TOPICS.md` / `FINAL_SUMMARY.md`（阶段 3 双产物：主报告 + 确定性溯源附录）
   - `tmp_prompts/`（由 `pipeline.py prepare-*` 生成的切片/批次清单，阶段 3 后可随 `cleanup --include-prompts` 删除）

   每份 JSON 顶层结构统一为：`{"stage": "XX", "timestamp": "...", "data": {...}}`。

---

## 完整流程

### 阶段 0 — 格式归一化（程序化）
- **参考**：`references/stage0-preprocess.md`
- **命令**：`python "<SKILL_DIR>/assets/pipeline.py" preprocess --input "<PATH>" [--chunk-spec "<SPEC>"]`
- **目标**：解析导出文件、生成全局编号 `global_id`（1..N）、确定 `direct` 或 `sharded` 模式。

### 阶段 1A+1B — 噪音清洗 + 话题拆解（每片共用 1 个子代理）
- **参考**：`references/stage1ab-chunk-analyze.md`（判定细则见 `stage1a-noise-filter.md` 与 `stage1b-topic-split.md`）
- **准备**：`pipeline.py prepare-1ab --upload-dir "<UPLOAD_DIR>"`
- **执行**：
  - `sharded` 模式一次性并行分发 `total_chunks` 个子代理（**每片 1 个**，先写 `1A_noise_chunk_{id}_msg_ids.json`，再跳过噪音写 `1B_chunk_{id}_session.json`）。
  - `direct` 模式派发 **1 个**子代理，依次写 `1A_noise_msg_ids.json` 和 `1B_session_output.json`。
- **汇总与验证**：`sharded` 完成后执行 `merge-1a`、`merge-1b`，最后运行 `verify --stage 1AB`。

### 阶段 1B-3 — 跨分片全局一致性审视（仅 sharded，独立调用）
- **参考**：`references/stage1b3-global-review.md`
- **执行**：独立单次 AI 调用审视 `1B_session_output.json`（含 `cross_chunk_noise_warnings`），融合跨分片重复/延续话题、校准全局 `heat_score`，写入 `1B_3_reviewed_topics.json` 并运行 `verify --stage 1B3`。

### 阶段 1.5 — 话题合并（程序化）
- **参考**：`references/chunk-merge-algorithm.md`
- **命令**：`pipeline.py merge-topics --upload-dir "<UPLOAD_DIR>"`（自动优先读取 `1B_3_reviewed_topics.json`，否则读取 `1B_session_output.json`）。

### 阶段 2 — 逐话题深度总结（默认单子代理顺序处理，超阈值自动分批）
- **参考**：`references/stage2-topic-summary.md`
- **准备**：`pipeline.py prepare-2 --upload-dir "<UPLOAD_DIR>" [--batch-max-messages 2000]`
  - 按 `msg_ids`/`msg_ranges` 精确切消息、生成批次文件 `tmp_prompts/2_batch_{batch_id}.json`（含并集裁剪的登记表快照）与 `tmp_prompts/2_topic_{topic_id}.json`（含 `branch` 主话题 `parent_topic_hint`）。
- **执行**：`ai_weight < 40` 的话题跳过；1 批时只派发 **1 个**子代理顺序处理，多批时可并行分发各批子代理（每批 1 个）。子代理**每完成 1 个话题立即写入 `2_topic_{topic_id}_output.json`**，并严格按当前话题消息独立做性格观察。
- **汇总**：`pipeline.py bundle-2 --upload-dir "<UPLOAD_DIR>"` + `verify --stage 2`。

### 阶段 2 后 — Delta 合并（程序化）
- **参考**：`references/chunk-merge-algorithm.md`
- **命令**：`pipeline.py merge-deltas --upload-dir "<UPLOAD_DIR>"` → `2_post_ledger_v2.json`。

### 阶段 2.5 — 交叉验证 + 登记表裁决 + 性格审计（独立调用）
- **参考**：`references/stage25-cross-validate.md`
- **准备**：`pipeline.py prepare-25 --upload-dir "<UPLOAD_DIR>"`（裁剪紧凑 `tmp_prompts/2_5_input.json`；若无待裁决条目且无性格观察则直接直通跳过 AI）。
- **输出**：`2_5_cross_validation.json`、`2_5_ledger_v3.json`，运行 `verify --stage 2.5`。

### 阶段 3 — 交付主报告与溯源附录
- **参考**：`references/stage3-global-summary.md`
- **附录**：`pipeline.py render-appendix --upload-dir "<UPLOAD_DIR>"`（确定性生成 `APPENDIX_TOPICS.md`，含目录索引表与带消息编号的完整话题档案）。
- **主报告**：AI 生成清爽的 6 章 `FINAL_SUMMARY.md`（`#` → `##` 统一层级、固定表格样式、先看总览与待办决议、末尾链向 `APPENDIX_TOPICS.md`，不重复铺附录原文）。
- **验证与清理**：`pipeline.py verify --upload-dir "<UPLOAD_DIR>" --stage 3`，通过后执行 `pipeline.py cleanup --upload-dir "<UPLOAD_DIR>" --include-prompts`。

---

## 参考文档速查

| 文档 | 内容 | 引用阶段 |
|------|------|---------|
| `references/stage0-preprocess.md` | 格式归一化命令与切片确认流程 | 阶段 0 |
| `references/stage1ab-chunk-analyze.md` | 融合 1A+1B 单分片复用流程与 prompt | 阶段 1A+1B |
| `references/stage1a-noise-filter.md` | 噪音判定标准、案例（及可选拆分模式说明） | 阶段 1A+1B |
| `references/stage1b-topic-split.md` | 话题拆解标准、打分与 schema（及可选拆分模式说明） | 阶段 1A+1B |
| `references/stage1b3-global-review.md` | 跨分片全局一致性审视 prompt 与 schema | 阶段 1B-3 |
| `references/stage2-topic-summary.md` | 逐话题总结 prompt（单代理/自动分批 + 防锚定） | 阶段 2 |
| `references/stage25-cross-validate.md` | 交叉验证 prompt 与输出 schema | 阶段 2.5 |
| `references/stage3-global-summary.md` | 主报告（6 章表格模板）与独立溯源附录交付 | 阶段 3 |
| `references/stage-completion-gate.md` | 阶段完成门槛验证清单与失败协议 | 所有阶段 |
| `references/anti-hallucination.md` | 防幻觉铁律完整版 | 所有 AI 阶段 |
| `references/person-ledger.md` | 登记表结构、`context_confidence` | 阶段 1B/2/2.5/3 |
| `references/personality-analysis.md` | 性格分析约束与句数规范 | 阶段 2/2.5/3 |
| `references/chunk-merge-algorithm.md` | 话题合并 / Delta 合并 / 分片算法说明 | 阶段 1.5/2 后 |
| `references/plan.md` | 数据结构与配置参数 | 参考用 |

## 防幻觉铁律速查

1. **禁止推断个人属性** — 只有消息中明确自述的事实才能记录
2. **事实锚定消息编号** — 每条陈述必须有 `source_msg_id`
3. **归属精确到人** — 严禁张冠李戴
4. **不确定即标注** — 标注为"A自称/认为"
5. **未知即留白** — 严禁用常识补全
6. **噪音消息跳过** — `noise_msg_ids` 不参与分析、性格观察、登记
7. **语境可信度** — 每条登记评定 `context_confidence`：`high` / `medium` / `low` / `unreliable`
