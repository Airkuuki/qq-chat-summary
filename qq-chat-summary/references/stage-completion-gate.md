# 阶段完成门槛 — Stage Completion Gate

本文档是全流程的阶段完成判定标准。**宣告阶段完成 ≠ 文件已写入**。只有文件存在、内容验证通过、子Agent消息一致，三者齐备才算阶段完成。

## 通用原则

1. **文件存在 ≠ 阶段完成**。空文件、JSON损坏、残留占位符、字段缺失的文件不能代表阶段完成。
2. **内容验证优先**：每个阶段必须按下方验证清单核对产出文件，用 Python 代码验证。
3. **子Agent消息一致**：分片/并行模式（阶段1A/1B/2），必须逐一确认**所有已分发的子Agent**都已产出文件且非空。只要有一个分片缺失，阶段未完成。
4. **完成宣告条件**：验证全部通过后，才允许输出 `[阶段 X 完成]` 并进入下一阶段。

## 失败协议（暂停并报告用户）

验证失败时，**必须停止流水线**，向用户报告以下信息并等待用户决策：

- 阶段号、失败文件绝对路径
- 失败原因：文件缺失 / JSON损坏 / 字段缺失 / 占位符残留 / 某分片未完成
- 用户可选：**重跑该阶段** / **跳过该阶段继续** / **放弃流水线**

此规则**覆盖** SKILL.md 的"无用户交互"铁律——门槛失败是唯一允许中途询问用户的例外。

## 验证清单

| 阶段 | 产出文件 | 必须验证 |
|------|---------|---------|
| 0 | `00_chat_formatted.txt`、`00_extraction_result.json`、`00_pipeline_params.json` | 文本非空；两个JSON可解析；params 含 CHUNK_SIZE/OVERLAP/mode |
| 1A | `1A_noise_msg_ids.json`（direct）；或全部 `1A_noise_chunk_{id}_msg_ids.json`（sharded，**逐一存在**） | `data.noise_msg_ids` 存在且为列表；无 `<你的` 占位符残留 |
| 1B | `1B_session_output.json` | `data.topics` 为非空数组；`data.person_ledger` 存在 |
| 1.5 | `1_5_merged_topics.json` | 可解析；`data.topics` 非空；`data.merge_summary` 存在 |
| 2 | **每个已分发话题** `2_topic_{id}_output.json`（**逐一存在**） | `data.discussion_flow` 非空；无 `<你的` 占位符残留。**ai_weight < 40 的话题不派发子Agent（跳过阶段2），不要求文件** |
| 2后 | `2_post_ledger_v2.json` | 可解析；`data.ledger` 非空 |
| 2.5 | `2_5_cross_validation.json`、`2_5_ledger_v3.json` | `data.adjudications` 存在；`data.ledger_v3` 非空 |
| 3 | `FINAL_SUMMARY.md` | 非空；包含全部七部分标题 |

## 通用验证代码

母Agent在每阶段末尾运行。将"期望文件列表"和"非空字段"替换为该阶段实际值（见验证清单）。

```python
import json, os, glob

upload_dir = "阶段0输出的upload_dir路径"
stage = "1A"  # 替换为当前阶段号

# 1. 期望文件列表（按验证清单填写）
expected_files = ["1A_noise_msg_ids.json"]  # sharded 则用 glob 收集分片文件并逐一验证

# 2. 必需非空字段（data 下的路径，用点号分隔）
required_fields = ["data.noise_msg_ids"]

# 3. 逐一验证
failed = []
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

# 4. 分片/并行模式：验证所有已分发子Agent的文件
#    sharded 例子：
#    chunks = glob.glob(os.path.join(upload_dir, "1A_noise_chunk_*_msg_ids.json"))
#    if len(chunks) != expected_chunk_count:
#        failed.append(f"分片Agent未全部完成: 期望 {expected_chunk_count} 个, 实际 {len(chunks)} 个")

if failed:
    print("❌ 阶段未完成，验证失败:")
    for f in failed:
        print(f"  - {f}")
    print("停止流水线，向用户报告并等待决策（重跑/跳过/放弃）。")
else:
    print("✅ 阶段验证通过，允许宣告完成并进入下一阶段。")
```

## 双层验证

- **子Agent侧**：各阶段"持久化输出指令"中的**写入后自检**（回读 `json.load`、查占位符、查必需字段）。
- **母Agent侧**：本文档的**阶段完成门槛**（验证清单 + 通用代码）。

两层都通过才宣告完成；子Agent自检失败应立即重写，母Agent门槛失败则暂停报用户。
