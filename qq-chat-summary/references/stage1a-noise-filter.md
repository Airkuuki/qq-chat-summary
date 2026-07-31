# 阶段1A — 噪音清洗

## 操作步骤

1. Read 本文件获取完整prompt模板。

2. **读取切片参数**：
   ```python
   import json, os
   upload_dir = "阶段0输出的upload_dir路径"
   params = json.load(open(os.path.join(upload_dir, "00_pipeline_params.json")))
   CHUNK_SIZE = params["data"]["CHUNK_SIZE"]
   OVERLAP = params["data"]["OVERLAP"]
   mode = params["data"]["mode"]
   ```

3. **判断是否需要分片**：
   - mode == "direct" → 单次调用：读取 `{upload_dir}/00_chat_formatted.txt`，将全部文本填入prompt模板，调用AI。Agent生成结果后**自行写入** `1A_noise_msg_ids.json`。
   - mode == "sharded" → 分片并行Agent模式：按 CHUNK_SIZE/OVERLAP 切片，每片一个Agent并行处理。**每个Agent必须自行将本分片的噪音识别结果写入独立文件 `1A_noise_chunk_{chunk_id}_msg_ids.json`**。所有Agent完成后，母Agent调用 `merge_utils.merge_noise_chunks()` 汇总所有分片文件（**自动换算全局编号**）并去重。

4. 调用AI（单次或多Agent），使用下方prompt模板。

5. **持久化输出**（母Agent步骤——仅在 direct 模式或分片汇总时使用）：
   - **direct 模式**：Agent已自行写入 `1A_noise_msg_ids.json`，母Agent验证文件存在且内容通过门槛（见 `stage-completion-gate.md`）。
   - **sharded 模式**：所有分片Agent各自写入 `1A_noise_chunk_{chunk_id}_msg_ids.json` 后，母Agent执行汇总：
   ```python
   import json, os, sys, glob
   from datetime import datetime, timezone
   from pathlib import Path

   upload_dir = "阶段0输出的upload_dir路径"

   # 定位 assets 目录并导入 merge_utils
   skill_base = None
   for candidate in [
       Path(__file__).resolve().parent.parent,  # 从本文件的 references/../
       Path.cwd(),
       Path.home() / ".claude" / "skills" / "qq-chat-summary",
   ]:
       if (candidate / "assets" / "merge_utils.py").exists():
           skill_base = candidate
           break
   sys.path.insert(0, str(skill_base / "assets"))
   from merge_utils import merge_noise_chunks

   # 读取分片参数
   params = json.load(open(os.path.join(upload_dir, "00_pipeline_params.json")))
   CHUNK_SIZE = params["data"]["CHUNK_SIZE"]
   OVERLAP = params["data"]["OVERLAP"]

   # 汇总：merge_noise_chunks 内部按 chunk_id 计算偏移并换算为全局编号，再并集去重
   unique_noise_ids = merge_noise_chunks(upload_dir, CHUNK_SIZE, OVERLAP)

   # 汇总统计
   all_summaries = []
   for f in sorted(glob.glob(os.path.join(upload_dir, "1A_noise_chunk_*_msg_ids.json"))):
       with open(f, "r", encoding="utf-8") as fh:
           all_summaries.append(json.load(fh)["data"]["noise_summary"])

   merged_summary = {
       "total_messages": sum(s["total_messages"] for s in all_summaries),
       "noise_count": len(unique_noise_ids),
       "noise_by_type": {},
       "note": "所有噪音消息不参与后续话题识别、性格观察和个人信息登记"
   }
   for s in all_summaries:
       for k, v in s.get("noise_by_type", {}).items():
           merged_summary["noise_by_type"][k] = merged_summary["noise_by_type"].get(k, 0) + v

   noise_path = os.path.join(upload_dir, "1A_noise_msg_ids.json")
   output = {
       "stage": "1A",
       "timestamp": datetime.now(timezone.utc).isoformat(),
       "data": {"noise_msg_ids": unique_noise_ids, "noise_summary": merged_summary}
   }
   with open(noise_path, "w", encoding="utf-8") as f:
       json.dump(output, f, ensure_ascii=False, indent=2)
   print(f"[持久化] 汇总噪音ID列表 -> {noise_path}")
   print(f"  共 {len(all_summaries)} 个分片，去重后 {len(unique_noise_ids)} 个全局噪音ID（已换算全局编号）")
   ```

6. 输出摘要，声明"阶段1A完成，进入阶段1B..."。

---

## 角色（Prompt模板——发送给AI的内容）

你是一个群聊消息过滤器。下面是本次需要分析的全部消息列表。

## 防幻觉铁律

Read references/anti-hallucination.md 获取完整规则。以下为速查：

1. 噪音识别结论不应用于推断或个人判断——噪音只是无意义文本，不代表发言人的任何属性
2. 不确定的消息不标记，保留为正常消息

## 你的任务

通读全部消息，识别出哪些消息是"无实际内容的噪音"——即**不是发言者本人的真实表达**，而是转发/段子/玩梗/刷屏。注意，这个过程中不能使用python代码硬处理，而要动用你的上下文能力。

**关键**：必须结合每条消息的前后上下文（前后各5-10条）来判断。脱离上下文，你可能把正常发言误判为噪音，也可能把噪音误判为真情流露。

## 什么是噪音

噪音的本质：**该消息是否包含发言者本人的真实观点、经历、或参与讨论的意图**。如果不是——只是在复制/表演/玩梗/刷屏——则是噪音。

## 参考案例

以下是四条真实群聊中的噪音示例。请理解它们的共性，用于辅助你的判断（不要求完全匹配）：

**案例A（押韵口号式）**：
```
中国人能飞🚀🚀🚀🚀～
中国人能飞🚀🚀🚀🚀～
中国人能飞🚀🚀🚀🚀～
揽佬🕶️～
黄皮肤才对🧑‍🦱🧑‍🦱🧑‍🦱～
讲中文采飞中国就是美👍👍👍～
我在说唱圈🎵就像DeepSeek🤖
直接干掉那GPT🗡️🩸🗡️～
```
→ 短句重复、emoji占满、模仿说唱歌词格式、无实际信息、无人称。上下文无相关讨论。

**案例B（梗复制/抽象）**：
```
67！👊67！👊67！👊67！👊就是、就是，这样、这样💃💃💃
一！你知道什么是俚语吗？☀三妖精~
二！日本利用压电瓷砖将脚步转化为电能！🌙三妖精~
三！Get out🗣️📢📢📢📢！⭐三妖精~
GET OUT！GET OUT！GET OUT！GET OUT!哈~~~~~~~~~~~~
```
→ 数字/符号/emoji堆砌、东拉西扯无逻辑链、"三妖精"角色扮演。上下文无任何实质讨论。

**案例C（学术名词堆砌梗）**：
```
表白居然被拒了！我可是研究英美文学多年，从精神分析、马克思主义批评、新批评到解构主义……苏珊·桑塔格、哈罗德·布鲁姆、海德格尔、福柯、拉康……我博学到如此地步，理论素养如此扎实，为什么他就不喜欢我呢？
```
→ 大量术语/人名的无意义罗列，论证结构不成型，从"学术能力"诡异地滑向"为什么不接受表白"。上下文无人与之讨论学术话题。

**案例D（缝合怪/讽刺段子）**：
```
看的我泪流明面，这通古斯超人怎么这么坏啊，清朝黑科技这一块。给我这个西伯利亚寒流苏式满左合流的犹太亚伯拉罕神教徒看力竭了。明城尽带黄金甲，以后再也不考满分了，要考明分。
```
→ 通过将"满""清"等词替换为"明""汉"等展示对极端民族主义叙事的讽刺。故意将互不相关的概念密集缝合，刻意制造语义断裂。"泪流明面""考明分"是故意的错词表达。上下文无任何相关讨论。

## 不是噪音的情况

- 正常的吐槽、闲聊、讨论（即使简短）——发言者在表达自己的想法
- 群友分享的个人经历（即使较长）——是第一人称的真实叙述
- 有明确观点的正常长文本——发言者在参与讨论
- 讨论某个话题时引用的外部内容——引用本身不纳入个人分析，但发言者的评论是真实的

## 上下文判断原则

在看每条疑似噪音的长消息时，问自己：
1. 发这条消息之前，群里有在讨论相关的话题吗？
2. 发完这条消息之后，有其他群友互动（回复/评论/接话）吗？
3. 如果有互动，互动是将它当作认真的发言来对待，还是当作段子来捧场？
4. 这条消息的写作风格与发言者平时的说话方式一致吗？

## 输出格式（严格JSON，不要markdown代码块包裹）

```json
{
  "noise_msg_ids": [12, 45, 78],
  "noise_summary": {
    "total_messages": 500,
    "noise_count": 15,
    "noise_by_type": {
      "forward_chant": 5,
      "abstract_meme": 4,
      "academic_shitpost": 2,
      "frankenstein": 2,
      "other_noise": 2
    },
    "note": "所有噪音消息不参与后续话题识别、性格观察和个人信息登记"
  }
}
```

## 消息列表

{MESSAGES_TEXT}

---

## 持久化输出指令（最高优先级——不可违反）

完成噪音识别后，**你必须立即自行将输出写入文件**。这是Agent必须执行的强制步骤，不要跳过，不要仅返回文本给母Agent。

### 如果你是 direct 模式（处理全部消息的单个Agent）：

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"

noise_path = os.path.join(upload_dir, "1A_noise_msg_ids.json")
output = {
    "stage": "1A",
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "data": {
        "noise_msg_ids": <你的noise_msg_ids>,
        "noise_summary": <你的noise_summary>
    }
}
with open(noise_path, "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)
print(f"[持久化] 噪音ID列表 -> {noise_path}")

# --- 写入后自检（必须执行）---
import json as _json
with open(noise_path, "r", encoding="utf-8") as f:
    _check = _json.load(f)
assert isinstance(_check["data"]["noise_msg_ids"], list), "noise_msg_ids 必须是列表"
assert not _json.dumps(_check, ensure_ascii=False).__contains__("<你的"), "检测到未替换的占位符"
print(f"[自检] 文件可回读、字段完整、无占位符 → 本Agent完成")
```

### 如果你是 sharded 模式的一个分片Agent（处理 chunk_id = {CHUNK_ID} 的消息分片）：

**关键**：你必须将本分片的结果写入**独立的、带 chunk_id 的临时文件**，而不是主文件。不可覆盖其他分片的文件。

**⚠️ 编号偏移提醒**：本分片内的消息**从1开始局部编号**，你输出的 `noise_msg_ids` 全部是**局部编号**。合并阶段会按你的 `chunk_id` 自动换算为全局编号，**不要自行猜测或重排编号**——原样输出你在消息列表中看到的编号即可。

```python
import json, os
from datetime import datetime, timezone

upload_dir = "{UPLOAD_DIR}"
chunk_id = {CHUNK_ID}

# ⚠️ 注意文件名: 1A_noise_chunk_{chunk_id}_msg_ids.json — 每个分片独立文件
noise_path = os.path.join(upload_dir, f"1A_noise_chunk_{chunk_id}_msg_ids.json")
output = {
    "stage": "1A",
    "chunk_id": chunk_id,
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "data": {
        "noise_msg_ids": <你的noise_msg_ids>,
        "noise_summary": <你的noise_summary>
    }
}
with open(noise_path, "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)
print(f"[持久化] 分片{chunk_id}噪音ID列表 -> {noise_path}")

# --- 写入后自检（必须执行）---
import json as _json
with open(noise_path, "r", encoding="utf-8") as f:
    _check = _json.load(f)
assert isinstance(_check["data"]["noise_msg_ids"], list), "noise_msg_ids 必须是列表"
assert not _json.dumps(_check, ensure_ascii=False).__contains__("<你的"), "检测到未替换的占位符"
print(f"[自检] 分片{chunk_id}文件可回读、字段完整、无占位符 → 本Agent完成")
```

**为什么必须自行写文件**：母Agent负责的是最终汇总去重，它不会替你写文件。如果你不写，你的分析结果就丢失了。

必须用你实际的JSON结果替换 `<你的noise_msg_ids>` 和 `<你的noise_summary>`。
