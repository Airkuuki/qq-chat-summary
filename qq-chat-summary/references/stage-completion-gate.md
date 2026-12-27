# 阶段完成门槛 — Stage Completion Gate

本文档是全流程的阶段完成判定标准。**宣告阶段完成 ≠ 文件已写入**。必须同时满足：

1. **所有已分发子 Agent 正常结束任务**（返回含 `[自检]` 确认的消息，无异常中断；不能仅凭文件存在判断）。
2. **`pipeline.py verify` 验证通过**（文件存在、非空、UTF-8 可读、JSON 可解析、无残留占位符、必需字段齐全、分片/话题文件数量与期望一致）。

## 失败协议（暂停并报告用户）

任一检查失败时，**立即停止流水线**，向用户报告：
- 阶段号、失败文件路径或缺失的 `chunk_id` / `topic_id`
- 失败原因（缺失 / 空文件 / JSON 损坏 / 占位符残留 / 子 Agent 未结束 / 数量不齐）
- 可选操作：**重跑该阶段** / **跳过该阶段继续** / **放弃流水线**

此规则覆盖正常自动执行原则，与阶段 0 的切片确认同为唯二允许中途询问用户的例外。

## 验证清单与命令

统一执行：

```bash
python "<SKILL_DIR>/assets/pipeline.py" verify \
  --upload-dir "<UPLOAD_DIR>" \
  --stage <0|1AB|1A|1B|1B3|1.5|2|2post|2.5|3> \
  [--expected-ids "1,2,3"]
```

退出码 `0` 为通过，`1` 为失败。

| 阶段 | `--stage` | 关键产物 | 必须验证 |
|------|-----------|---------|---------|
| 0 | `0` | `00_chat_formatted.txt`、`00_extraction_result.json`、`00_pipeline_params.json` | 文本非空；JSON 可解析；`mode` 非 `pending_confirmation` |
| 1A+1B | `1AB` | `1A_noise_msg_ids.json`、`1B_session_output.json`（sharded 时另查全部 `1A_noise_chunk_*` 与 `1B_chunk_*`） | **默认推荐**：自动对照 `tmp_prompts/1AB_manifest.json` 校验每个分片两份产物齐全、字段有效且汇总主文件通过；确认所有分片子代理均已结束 |
| 1A | `1A` | （兼容独立模式）`1A_noise_msg_ids.json` 或全部 `1A_noise_chunk_{id}_msg_ids.json` | `data.noise_msg_ids` 存在；无占位符；sharded 时核对 `--expected-ids` 且所有子 Agent 已结束 |
| 1B | `1B` | （兼容独立模式）`1B_session_output.json` | `data.topics` 非空；`data.person_ledger` 存在；sharded 时传 `--expected-ids` 且所有子 Agent 已结束 |
| 1B-3 | `1B3` | `1B_3_reviewed_topics.json`（仅 sharded） | `data.topics` 非空；`data.person_ledger`、`data.review_summary` 存在 |
| 1.5 | `1.5` | `1_5_merged_topics.json` | `data.topics` 非空；`data.merge_summary` 存在 |
| 2 | `2` | 每个需派发话题的 `2_topic_{id}_output.json` + `2_all_topics_bundle.json` | 自动对照 `tmp_prompts/2_manifest.json` 的 `dispatched_topic_ids`（或手动 `--expected-ids`）；`data.discussion_flow` 非空；**若全部话题 `ai_weight < 40`（`dispatched_topic_ids == []`），允许 `topics` 为空且通过验证** |
| 2 后 | `2post` | `2_post_ledger_v2.json` | `data.ledger`、`data.merge_stats` 存在 |
| 2.5 | `2.5` | `2_5_cross_validation.json`、`2_5_ledger_v3.json` | `adjudications`、`personality_audit`、`needs_human_review`、`ledger_v3`、`ledger_v3_summary` 均存在 |
| 3 | `3` | `FINAL_SUMMARY.md`、`APPENDIX_TOPICS.md` | 两者均非空；`FINAL_SUMMARY.md` 含 `# ` 一级标题、“一、讨论总览”至“六、待人工复核”全部标题，并包含 `APPENDIX_TOPICS.md` 链接 |

## 双层验证

- **子 Agent 侧**：各阶段 Prompt 末尾的回读自检代码，确认无占位符后打印 `[自检] ... 本Agent完成`。
- **母 Agent 侧**：逐一确认子 Agent 返回正常结束信号，再运行 `pipeline.py verify` 完成文件与内容校验。
