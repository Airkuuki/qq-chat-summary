# qq-chat-summary

QQ群聊记录自动总结工具 —— 一个 Agent Skill，将QQ群聊天记录自动分析为结构化总结报告。

本 Skill 专为**大规模聊天记录**的总结提取设计：上万条消息的聊天记录，人工翻看费时费力，AI 直接处理会丢失很多关键信息。本 Skill 会指导 AI 自动分片并行处理、逐话题总结、提取人物信息，最终产出一份结构化的 Markdown 报告。

## 功能

输入一份 QQ 群聊天记录（文件或粘贴文本），自动完成：

- **格式归一化**：自动识别 QQChatExporter 5 种导出格式（JSON / JSONL / TXT / XLSX / HTML ZIP 或独立 HTML），保留回复引用、`@提及` 和资源信息，分配稳定的全局编号 `global_id`（1..N）
- **噪音过滤**：识别并排除无意义的灌水/玩梗/刷屏消息
- **话题拆解与全局审视**：按主题切分讨论（含精确 `msg_ranges` / `msg_ids`）、计算热力值和 AI 分析权重、登记人物信息；分片模式自动执行跨分片全局一致性审视（阶段 1B-3）
- **逐话题深度总结**：讨论脉络、各方观点、结论、待办事项、精彩发言；支持 `branch` 主话题背景透传
- **人物信息登记与交叉验证**：追踪群友自述身份与可信度，检测冲突并裁决/废弃幻觉条目
- **性格分析**：基于具体言论推断群友性格特征和行为模式
- **最终报告**：主报告 + 独立溯源附录双文件交付（`FINAL_SUMMARY.md` 清爽可读，`APPENDIX_TOPICS.md` 由 Python 确定性渲染供溯源核对）

## 输出示例

最终产物拆分为两份职责清晰的 Markdown 文件：

- **`FINAL_SUMMARY.md`（主报告，给人快速阅读）**：统一 `#` → `##` → `###` 层级与固定表格样式
  1. **一、讨论总览** — 元信息头部、整体氛围与固定格式话题时间线表（`★ 重点` / `● 标准` / `- 轻量`）
  2. **二、待办与决议** — 前置汇总表（来源话题 / 类型 / 内容 / 提出者）
  3. **三、话题精选与概览** — 重点话题展开、标准话题概括、轻量话题一句话（不再重复铺附录全文）
  4. **四、群友画像** — 标签、行为模式、角色分布、语气与综合画像
  5. **五、群友信息速查** — 固定表格（群友 / 类别 / 自述内容 / 可信度 / 语境依据）
  6. **六、待人工复核** — 无法裁决的矛盾项表格（无则一行带过）
  7. 末尾链接至 `APPENDIX_TOPICS.md`
- **`APPENDIX_TOPICS.md`（溯源附录，由 `pipeline.py render-appendix` 确定性生成）**：含目录索引表以及全部话题的完整讨论脉络、各方观点（带全局消息编号）、结论、待办、精彩发言（含跳过 `<40` 话题的 `summary_hint`）。

## 安装

将仓库内的 `qq-chat-summary/` 目录放入你的 Agent Skills 目录（例如 Claude Code）：

```
~/.claude/skills/qq-chat-summary/
```

核心流程仅依赖 Python 标准库（建议 Python 3.10+）；如需解析 `.xlsx` 文件，再安装可选依赖：

```bash
pip install openpyxl
```

## 使用方式

在会话中发送 QQ 聊天记录文件或粘贴聊天文本，触发词示例：

- "总结一下这个聊天"
- "分析群聊"
- "总结群聊"
- "聊天总结"
- "帮我看看这个聊天记录"
- "群里聊了什么"

正常流程自动推进，仅在以下两种情况会暂停确认：
1. **阶段 0**：消息量 > 1000 条且未显式指定切片大小时，询问处理模式（`direct` / `1000` / `2000` / `500` / 自定义如 `1500/150`）。
2. **门槛失败**：任意阶段 `pipeline.py verify` 或子 Agent 完成状态校验失败时，报告原因等待决策。

## 工作流程

```text
阶段0      格式归一化（pipeline.py preprocess）           识别5种导出格式 → 分配 global_id → 确定模式
阶段1A+1B  分片复用分析（prepare-1ab → 每片1个子代理）     同一上下文先做1A噪音清洗再做1B话题拆解（消息只读1遍）
           汇总（merge-1a + merge-1b + verify 1AB）        精确去重 + 重映射片内 related_to + 跨片噪音交集提醒
阶段1B-3   全局一致性审视（仅 sharded，独立单次AI）        融合跨片重复话题 + 校准 heat_score
阶段1.5    话题合并（pipeline.py merge-topics）            合并 continuation + 时间排序重映射
阶段2      逐话题总结（prepare-2 → 单代理/自动分批）        默认1个子代理顺序总结；超2000条自动拆批防爆上下文
阶段2后    Delta合并（pipeline.py merge-deltas）           合并 ledger_delta + 冲突检测告警
阶段2.5    交叉验证（独立单次AI）                          裁决矛盾 + 审计性格 + ledger v3
阶段3      最终输出（render-appendix + AI主报告）        生成 APPENDIX_TOPICS.md 与 6 章 FINAL_SUMMARY.md + verify + cleanup
```

## 项目结构

```text
.
├── requirements.txt                # 可选依赖说明（核心零第三方依赖）
├── tests/                          # 纯标准库 unittest 测试集（合成脱敏数据）
│   ├── test_format_parser.py
│   ├── test_merge_utils.py
│   └── test_pipeline.py
└── qq-chat-summary/
    ├── SKILL.md                    # 运行时铁律 + 流程总览
    ├── assets/
    │   ├── format_parser.py        # 5种导出格式检测、归一化与上下文保留
    │   ├── merge_utils.py          # 话题合并、Delta合并与分片边界工具
    │   └── pipeline.py             # 统一程序化流水线 CLI
    └── references/
        ├── stage0-preprocess.md
        ├── stage1ab-chunk-analyze.md
        ├── stage1a-noise-filter.md
        ├── stage1b-topic-split.md
        ├── stage1b3-global-review.md
        ├── stage2-topic-summary.md
        ├── stage25-cross-validate.md
        ├── stage3-global-summary.md
        ├── stage-completion-gate.md
        ├── chunk-merge-algorithm.md
        ├── anti-hallucination.md
        ├── person-ledger.md
        ├── personality-analysis.md
        └── plan.md
```

## 运行测试

```bash
python -m unittest discover -s tests -v
```

## 使用须知

### 隐私与数据安全

QQ 群聊导出记录可能包含真实姓名、学校、单位、联系方式等个人敏感信息。将聊天记录交给云端大模型处理前，请注意评估隐私风险，必要时先筛选时间范围（`--time-start` / `--time-end`）或做脱敏处理。

### 总结的可信度

AI 总结追求"只依据聊天里的原话"，不凭空补充，也不会因为某个群友说了句话就当成事实。人物信息会标注可信度——只提过一次的、语境像开玩笑的，都会标低。但 AI 终究会漏、会错，**重要信息请回聊天记录原文核对**。

### 花销提醒

这套流程通过“每片 1A+1B 共用一个子代理”让聊天记录只读一遍，通过“阶段 2 默认单代理顺序总结（超 `--batch-max-messages=2000` 自动拆批）”大幅减少并发子代理数量、提升提示词缓存命中率；同时保留 1B-3 和 2.5 为独立核查调用以防自我锚定。此外程序化步骤已收拢进 `pipeline.py`（第三部分由 Python 直接拼接、阶段 2 按参与者并集裁剪登记表快照），进一步降低 token 开销。

---

## 写在最后

这个项目是从零开始，靠 AI 一步步搭出来的。我对编程谈不上熟练，很多东西是边踩坑边学的，代码和文档里可能有不少想当然的地方，结构也不一定标准。欢迎修改喵()
