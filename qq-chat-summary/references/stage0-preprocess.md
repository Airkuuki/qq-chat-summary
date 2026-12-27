# 阶段0 — 格式归一化（程序化）

## 目标

将聊天记录文件转为统一格式文本，分配全局连续编号 `global_id`（1..N），确认切片参数，所有产物写入 `upload_dir`。

## 操作步骤

### 1. 执行格式归一化

使用本 Skill 自带的 `assets/pipeline.py`（`<SKILL_DIR>` 为 `SKILL.md` 所在目录）：

```bash
python "<SKILL_DIR>/assets/pipeline.py" preprocess \
  --input "<聊天记录文件路径或JSONL目录>"
```

可选参数：
- `--upload-dir "<DIR>"`：指定输出目录（默认与输入文件同目录）
- `--chunk-spec "<SPEC>"`：用户已在对话中显式指定时传入，如 `"direct"` / `"1000"` / `"2000"` / `"500"` / `"1500/150"`
- `--time-start "2026-07-01"` / `--time-end "2026-07-31"`：按时间范围筛选（仅日期的 `--time-end` 自动包含当天全天）
- `--include-recalled`：默认跳过撤回消息（仅在统计中记录 `recalled_count`）；如需保留并标注 `[已撤回]` 可加此参数

### 2. 切片参数确认（阶段 0 允许的用户交互例外）

- 若用户已在对话中显式指定切片大小 → 直接带 `--chunk-spec` 执行。
- 若未指定且消息量 ≤ 1000 条 → `pipeline.py` 自动设为 `mode="direct"`，无需询问。
- 若未指定且消息量 > 1000 条 → `pipeline.py` 会将 `mode` 设为 `"pending_confirmation"` 并打印选项。此时**暂停并向用户询问**（不要猜测）：

```
检测到 {N} 条消息。请选择处理模式：
- 直接模式：输入 "direct"（≤1000条推荐）
- 默认推荐：输入 "1000"（CHUNK_SIZE=1000, OVERLAP=100）
- 大切片：输入 "2000"（CHUNK_SIZE=2000, OVERLAP=200）
- 小切片：输入 "500"（CHUNK_SIZE=500, OVERLAP=50）
- 自定义：输入 "1500/150"（每片1500条，重叠150条）
```

收到用户回复后（若用户直接确认默认，则使用 `"1000"`），带 `--chunk-spec` 重新运行 `preprocess` 更新 `00_pipeline_params.json`。

### 3. 门槛验证

```bash
python "<SKILL_DIR>/assets/pipeline.py" verify --upload-dir "<UPLOAD_DIR>" --stage 0
```

验证通过后输出统计信息（必须显式输出 `upload_dir` 绝对路径），声明 `[阶段 0 完成] → 进入阶段 1A+1B...`。

## 产物清单

- `00_chat_formatted.txt` — 归一化可读文本（保留 `[回复 ...]`、`[提及 ...]` 与资源标记）
- `00_extraction_result.json` — 含 `global_id`、`recalled_count`、`participants`、`time_range` 的完整解析结果
- `00_pipeline_params.json` — `CHUNK_SIZE`、`OVERLAP`、`mode`、`total_messages`、`recalled_count`、`include_recalled`
