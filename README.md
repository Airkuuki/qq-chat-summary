# qq-chat-summary

QQ群聊记录自动总结工具 —— 一个 Claude Code Skill，将QQ群聊天记录自动分析为结构化总结报告。

## 功能

输入一份QQ群聊天记录（文件或粘贴文本），自动完成：

- **噪音过滤**：识别并排除无意义的灌水/玩梗/刷屏消息
- **话题拆解**：按主题自动切分讨论，计算每个话题的热力值和AI分析权重
- **逐话题深度总结**：讨论脉络、各方观点、结论、待办事项、精彩发言
- **人物信息登记**：从聊天中提取群友自述的身份/职业/学校等信息，并追踪可信度
- **交叉验证**：跨话题核对人物信息一致性，废弃矛盾/幻觉条目
- **性格分析**：基于具体言论推断群友性格特征和行为模式
- **最终报告**：7部分结构的Markdown总结（总览→话题详述→待办→性格→信息速查→待复核）

## 输出示例

最终产物是一份结构化的Markdown文件，包含：

1. **讨论总览** — 话题时间线、整体氛围
2. **话题详述** — 按ai_weight分层的深度展开
3. **话题总结文档** — 阶段2完整产出
4. **待办与决议** — 汇总所有action_items
5. **群友性格分析** — 按人聚合的性格画像（含证据锚定）
6. **群友信息速查** — 可信度标注的人物信息表
7. **待人工复核** — 无法裁决的矛盾项

## 安装

将本目录放入 Claude Code 的 skills 目录：

```
~/.claude/skills/qq-chat-summary/
```

## 使用方式

在 Claude Code 会话中发送QQ聊天记录文件或粘贴聊天文本，使用以下触发词：

- "总结一下这个聊天"
- "分析群聊"
- "总结群聊"
- "聊天总结"
- "帮我看看这个聊天记录"
- "群里聊了什么"

处理流程全自动，无需用户中途交互，最终输出 `FINAL_SUMMARY.md`。

## 工作流程（7阶段流水线）

```
阶段0  选择格式归一化      识别QQChatExporter 5种导出格式 → 统一文本 → 确定切片参数
阶段1A 噪音清洗           识别转发/段子/玩梗/刷屏 → 标记 noise_msg_ids
阶段1B 话题拆解           话题切分 + 热力计算 + 登记表初建
阶段1.5 话题合并（程序化）  合并跨分片的连续话题
阶段2  逐话题深度总结      每个话题一个独立Agent ★并行处理★
阶段2后 Delta合并（程序化） 合并 ledger_delta → ledger v2
阶段2.5 交叉验证           裁决矛盾 + 废弃幻觉 + 最终可信度定级
阶段3  最终输出            生成 FINAL_SUMMARY.md
```

消息量 > 1000条时自动启用分片并行模式，阶段1A和1B的分片Agent一次性并行分发。

## 项目结构

```
qq-chat-summary/
├── SKILL.md                        # 运行时铁律 + 流程总览
├── assets/
│   ├── format_parser.py            # 5种QQChatExporter格式自动检测与归一化
│   └── merge_utils.py              # 话题合并 + 登记表Delta合并
└── references/
    ├── stage0-preprocess.md        # 格式归一化 + 切片参数确认
    ├── stage1a-noise-filter.md     # 噪音清洗（prompt + 操作代码）
    ├── stage1b-topic-split.md      # 话题拆解（prompt + 分片合并逻辑）
    ├── stage2-topic-summary.md     # 逐话题总结（prompt + 并行规则）
    ├── stage25-cross-validate.md   # 交叉验证（prompt + 裁决schema）
    ├── stage3-global-summary.md    # 最终输出（prompt + 7部分结构）
    ├── chunk-merge-algorithm.md    # 话题合并/Delta合并算法 + 分片参数
    ├── anti-hallucination.md       # 防幻觉铁律完整版（所有AI阶段引用）
    ├── person-ledger.md            # 人物登记表结构 + 可信度生命周期
    ├── personality-analysis.md     # 性格分析约束（与person-ledger互补）
    └── plan.md                     # 数据结构定义 + 配置参数
```

## 设计原则

### 防幻觉机制

- 禁止推断个人属性——只有消息中明确自述的事实才能记录
- 每条陈述必须锚定具体消息编号（source_msg_id）
- 不确定的信息标注为"自称/认为"而非客观事实
- 未知信息使用"未提及"留白，严禁用常识补全
- 人格分析不得使用星座/MBTI等外部归类体系

### 并行效率

阶段1A/1B的分片Agent和阶段2的话题Agent全部强制并行分发，串行耗时 = sum(各Agent) → 并行耗时 = max(各Agent)。

### 数据自持久化

子Agent将结果自行写入磁盘文件，不依赖母Agent回写，避免长上下文场景下的数据丢失。
