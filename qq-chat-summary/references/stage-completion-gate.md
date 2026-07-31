# 阶段完成门槛 — Stage Completion Gate

本文档是全流程的阶段完成判定标准。**宣告阶段完成 ≠ 文件已写入**。只有文件存在、内容验证通过、所有已分发子Agent结束任务，三者齐备才算阶段完成。

## 通用原则

1. **文件存在 ≠ 阶段完成**。空文件、JSON损坏、残留占位符、字段缺失的文件不能代表阶段完成。
2. **内容验证优先**：每个阶段必须按下方验证清单核对产出文件，用 Python 代码验证。
3. **子Agent结束任务（必须验证）**：分片/并行模式（阶段1A/1B/2），母Agent必须逐一确认**每个已分发的子Agent都正常结束任务**——即 Agent 工具返回了完成消息（含 `[自检]` 完成确认或等效的结束信号），**不能仅凭文件存在就当作 Agent 已结束**。文件可能是残留的旧文件、被中断写入的，或子Agent实际报错但意外留下了文件。
4. **子Agent文件齐全**：在子Agent都结束任务的前提下，逐一确认所有已分发子Agent都产出了文件且非空。
5. **完成宣告条件**：上述验证全部通过后，才允许输出 `[阶段 X 完成]` 并进入下一阶段。

## 失败协议（暂停并报告用户）

验证失败时，**必须停止流水线**，向用户报告以下信息并等待用户决策：

- 阶段号、失败文件绝对路径
- 失败原因：文件缺失 / JSON损坏 / 字段缺失 / 占位符残留 / **某子Agent未结束任务** / 某分片文件不齐
- 用户可选：**重跑该阶段** / **跳过该阶段继续** / **放弃流水线**

此规则**覆盖** SKILL.md 的"无用户交互"铁律——门槛失败是唯一允许中途询问用户的例外。

## 验证清单

| 阶段 | 产出文件 | 必须验证 |
|------|---------|---------|
| 0 | `00_chat_formatted.txt`、`00_extraction_result.json`、`00_pipeline_params.json` | 文本非空；两个JSON可解析；params 含 CHUNK_SIZE/OVERLAP/mode |
| 1A | `1A_noise_msg_ids.json`（direct）；或全部 `1A_noise_chunk_{id}_msg_ids.json`（sharded，**逐一存在**） | `data.noise_msg_ids` 存在且为列表；无 `<你的` 占位符残留；**sharded时所有分片子Agent已结束任务** |
| 1B | `1B_session_output.json` | `data.topics` 为非空数组；`data.person_ledger` 存在；**分片模式时所有分片子Agent已结束任务** |
| 1.5 | `1_5_merged_topics.json` | 可解析；`data.topics` 非空；`data.merge_summary` 存在 |
| 2 | **每个已分发话题** `2_topic_{id}_output.json`（**逐一存在**）+ `2_all_topics_bundle.json` | `data.discussion_flow` 非空；无 `<你的` 占位符残留；**所有已分发话题子Agent已结束任务**；`2_all_topics_bundle.json` 存在且 `data.topics` 非空、话题数 = 已分发话题数。**ai_weight < 40 的话题不派发子Agent（跳过阶段2），不要求文件** |
| 2后 | `2_post_ledger_v2.json` | 可解析；`data.ledger` 非空 |
| 2.5 | `2_5_cross_validation.json`、`2_5_ledger_v3.json` | `data.adjudications` 存在；`data.ledger_v3` 非空 |
| 3 | `FINAL_SUMMARY.md` | 非空；包含全部七部分标题 |

## 通用验证代码

母Agent在每阶段末尾运行。将"期望文件列表"和"非空字段"替换为该阶段实际值（见验证清单）。

```python
import json, os, glob

upload_dir = "阶段0输出的upload_dir路径"
stage = "1A"  # 替换为当前阶段号

failed = []

# 0. 【关键】所有已分发子Agent都已结束任务？
#    不能仅凭文件存在判断——文件可能是残留/中断写入。必须核对子Agent返回的
#    完成信号。母Agent在分发时记录 agent_ids/chunk_ids，逐个核对：
#    · 每个子Agent的调用都返回了正常结束结果（含 [自检] 完成确认 或等效信号）
#    · 返回结果里没有报错/异常/未完成标记
dispatched = {1, 2, 3, ...}   # 记录实际分发的 chunk_id / topic_id（母Agent维护）
completed = {...}             # 记录已确认结束任务的子Agent标识
missing_agents = dispatched - completed
if missing_agents:
    failed.append(f"子Agent未结束任务: {sorted(missing_agents)}")
    # 未结束的Agent即使有文件也视为阶段未完成

# 1. 期望文件列表（按验证清单填写）
expected_files = ["1A_noise_msg_ids.json"]  # sharded 则用 glob 收集分片文件并逐一验证

# 2. 必需非空字段（data 下的路径，用点号分隔）
required_fields = ["data.noise_msg_ids"]

# 3. 逐一验证文件
for fname in expected_files:
    path = os.path.join(upload_dir, fname)
    if not os.path.exists(path):
        failed.append(f"{fname}: 文件缺失")
        continue
    if os.path.getsize(path) == 0:
        failed.append(f"{fname}: 文件为空")
        continue
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text)
    except json.JSONDecodeError as e:
        failed.append(f"{fname}: JSON损坏 ({e})")
        continue
    # 占位符残留检查
    if "<你的" in text or "<..." in text or "{TIMESTAMP}" in text:
        failed.append(f"{fname}: 残留占位符")
    # 必需字段非空检查
    for field in required_fields:
        obj = data
        ok = True
        for part in field.split("."):
            if not isinstance(obj, dict) or part not in obj:
                ok = False
                break
            obj = obj[part]
        if not ok or obj in (None, "", [], {}):
            failed.append(f"{fname}: 字段 {field} 缺失或为空")

# 4. 分片/并行模式：验证已分发子Agent的文件齐全
#    sharded 例子：
#    chunks = glob.glob(os.path.join(upload_dir, "1A_noise_chunk_*_msg_ids.json"))
#    if len(chunks) != len(dispatched):
#        failed.append(f"分片文件不齐: 期望 {len(dispatched)} 个, 实际 {len(chunks)} 个")

if failed:
    print("❌ 阶段未完成，验证失败:")
    for f in failed:
        print(f"  - {f}")
    print("停止流水线，向用户报告并等待决策（重跑/跳过/放弃）。")
else:
    print("✅ 阶段验证通过（含所有子Agent已结束任务），允许宣告完成并进入下一阶段。")
```

## 双层验证

- **子Agent侧**：各阶段"持久化输出指令"中的**写入后自检**（回读 `json.load`、查占位符、查必需字段），完成后必须返回含 `[自检] ... 本Agent完成` 的结束确认信号。
- **母Agent侧**：本文档的**阶段完成门槛**（验证清单 + 通用代码），其中必须核对**所有已分发子Agent都返回了结束确认**，再做文件与内容验证。

两层都通过才宣告完成；子Agent自检失败应立即重写，母Agent门槛失败则暂停报用户。
