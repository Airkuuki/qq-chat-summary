# 阶段0 — 格式归一化（程序化）

## 目标

将聊天记录文件转为统一格式文本。确定切片参数。所有中间产物写入上传文件同目录（upload_dir）。

## 操作步骤

### 1. 用户提供文件路径

等待用户上传或指定QQ聊天记录文件路径。

### 2. 切片参数确认

- 如果用户已在初始消息中指定了切片大小（如"用1500的切片"），直接使用
- 如果用户未指定且消息量 ≤ 1000条 → 直接模式（mode="direct"），跳过询问
- 如果用户未指定且消息量 > 1000条 → 向用户询问：

```
检测到 {N} 条消息。请选择处理模式：
- 直接模式：输入 "direct"（≤1000条推荐）
- 默认推荐：输入 "1000" 或直接回车（CHUNK_SIZE=1000, OVERLAP=100）
- 大切片：输入 "2000"（CHUNK_SIZE=2000, OVERLAP=200）
- 小切片：输入 "500"（CHUNK_SIZE=500, OVERLAP=50）
- 自定义：输入 "1500/150"（每片1500条，重叠150条）
```

等待用户回复。如用户直接回车无输入，使用默认值 CHUNK_SIZE=1000, OVERLAP=100。

### 3. 执行格式归一化

```python
import sys, json, os, dataclasses
from datetime import datetime, timezone
from pathlib import Path

# 自动定位 skill 的 assets 目录
# SKILL_BASE 为当前 skill 的根目录（SKILL.md 所在目录）
# 如果不在已知位置，尝试从当前工作目录向上搜索
skill_base = None
for candidate in [
    Path(__file__).resolve().parent.parent,  # 从本文件的 references/../
    Path.cwd(),
    Path.home() / ".claude" / "skills" / "qq-chat-summary",
]:
    assets_dir = candidate / "assets"
    if (assets_dir / "format_parser.py").exists():
        skill_base = candidate
        break

if skill_base is None:
    raise FileNotFoundError(
        "无法找到 qq-chat-summary skill 的 assets 目录。"
        "请确保 skill 已正确安装。"
    )

sys.path.insert(0, str(skill_base / "assets"))
from format_parser import detect_and_parse, format_messages, get_stats

# PATH = 用户提供的文件路径
upload_dir = os.path.dirname(os.path.abspath(r'PATH'))
result = detect_and_parse(r'PATH')

print(f"群名: {result.chat_name}")
print(f"原始格式: {result.source_format}")
print(f"消息总数: {result.total_messages}")
print(f"参与人数: {len(result.participants)}")
print(f"时间范围: {result.time_range}")

# 格式化文本
formatted = format_messages(result.messages, include_ids=True, include_time=True)
filepath = os.path.join(upload_dir, "00_chat_formatted.txt")
with open(filepath, "w", encoding="utf-8") as f:
    f.write(formatted)
print(f"[持久化] 格式化文本 -> {filepath}")

# 保存解析结果
class MsgEncoder(json.JSONEncoder):
    def default(self, o):
        if dataclasses.is_dataclass(o):
            return dataclasses.asdict(o)
        return super().default(o)

result_path = os.path.join(upload_dir, "00_extraction_result.json")
with open(result_path, "w", encoding="utf-8") as f:
    json.dump({"stage": "00", "timestamp": datetime.now(timezone.utc).isoformat(),
               "data": result}, f, cls=MsgEncoder, ensure_ascii=False, indent=2)
print(f"[持久化] 解析结果 -> {result_path}")

# 写入流水线参数
params = {"CHUNK_SIZE": chunk_size, "OVERLAP": overlap, "mode": mode}
params_path = os.path.join(upload_dir, "00_pipeline_params.json")
with open(params_path, "w") as f:
    json.dump({"stage": "00", "timestamp": datetime.now(timezone.utc).isoformat(),
               "data": params}, f)
print(f"[持久化] 流水线参数 -> {params_path}")
print(f"[目录] upload_dir = {upload_dir}")
```

### 4. 输出统计

声明"阶段0完成，进入阶段1A..."。**必须显式输出 `upload_dir` 的绝对路径**，后续所有阶段依赖此路径读取和写入文件。
