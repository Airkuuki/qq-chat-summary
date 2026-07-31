"""
话题合并后处理工具
基于阶段1输出的 related_to + relation_type 合并被打断后又恢复的话题
"""
import json
import os


def merge_related_topics(topics: list) -> tuple[list, dict]:
    """
    输入: topics[] (阶段1输出的所有话题，按topic_id排序)
    输出: (merged_topics, merge_log)
    """
    # 索引: topic_id -> topic
    index = {t["topic_id"]: t for t in topics}

    # 1. 建立合并组（两遍法，避免 continuation 排在根之前时根被重复加入多个组）
    #    第一遍: 找出所有根话题（非 continuation）
    roots = [
        t for t in topics
        if t.get("related_to") is None or t.get("relation_type") != "continuation"
    ]
    merge_groups = [[root] for root in roots]  # list of list of topics

    #    第二遍: 沿 related_to 链把 continuation 归入其根所在组
    for topic in topics:
        if topic.get("relation_type") != "continuation" or topic.get("related_to") is None:
            continue
        # 回溯到根
        cur = topic["related_to"]
        seen = set()
        while cur is not None and cur not in seen:
            seen.add(cur)
            parent = index.get(cur)
            if parent is None:
                break
            if (parent.get("related_to") is None
                    or parent.get("relation_type") != "continuation"):
                break  # 找到根
            cur = parent.get("related_to")
        # 把 topic 加入根组
        for group in merge_groups:
            if group[0]["topic_id"] == cur:
                if topic["topic_id"] not in [t["topic_id"] for t in group]:
                    group.append(topic)
                break

    # 2. 合并判定 + 合并计算
    merged_topics = []
    merge_log = []

    for group in merge_groups:
        if len(group) == 1:
            merged_topics.append(group[0])
            continue

        # 按时间排序组内话题
        group.sort(key=lambda t: t["time_range"].split("~")[0].strip())

        primary = group[0]
        continuations = group[1:]

        # 判定：ai_weight差距≤30 才合并
        should_merge = all(
            abs(c["ai_weight"] - primary["ai_weight"]) <= 30
            for c in continuations
        )

        if not should_merge:
            merged_topics.append(primary)
            for c in continuations:
                merged_topics.append(c)
            merge_log.append({
                "group": [t["topic_id"] for t in group],
                "decision": "kept_separate",
                "reason": "ai_weight差距过大"
            })
            continue

        # 合并
        all_participants = list(set(
            p for t in group for p in t.get("participants", [])
        ))
        all_times = []
        for t in group:
            tr = t["time_range"]
            if "~" in tr:
                all_times.extend(tr.split("~"))
            else:
                all_times.append(tr)
        all_times = [t.strip() for t in all_times]

        total_msg = sum(t["msg_count"] for t in group)
        # 加权平均 heat_score
        weighted_heat = sum(
            t["heat_score"] * t["msg_count"] for t in group
        ) / total_msg if total_msg > 0 else primary["heat_score"]

        # ai_weight 取最高值
        max_ai = max(t["ai_weight"] for t in group)

        # key_message_ids 去重取前5
        all_keys = []
        for t in group:
            all_keys.extend(t.get("key_message_ids", []))
        unique_keys = list(dict.fromkeys(all_keys))[:5]

        # related_persons 去重
        all_persons = list(set(
            p for t in group for p in t.get("related_persons", [])
        ))

        merged = {
            "topic_id": primary["topic_id"],
            "topic_name": primary["topic_name"],
            "time_range": f"{min(all_times)} ~ {max(all_times)}",
            "msg_count": total_msg,
            "participants": all_participants,
            "heat_score": round(weighted_heat),
            "ai_weight": max_ai,
            "key_message_ids": unique_keys,
            "summary_hint": primary.get("summary_hint", ""),
            "related_to": None,
            "relation_type": None,
            "merged_from": [t["topic_id"] for t in group],
            "related_persons": all_persons,
        }
        merged_topics.append(merged)
        merge_log.append({
            "group": [t["topic_id"] for t in group],
            "decision": "merged",
            "reason": "continuation同话题合并"
        })

    # 对最终合并结果重新按时间顺序分配 topic_id
    for idx, topic in enumerate(merged_topics, 1):
        topic["original_topic_id"] = topic.get("topic_id")
        topic["topic_id"] = idx

    summary = {
        "total_topics_before": len(topics),
        "total_topics_after": len(merged_topics),
        "merge_log": merge_log,
    }

    return merged_topics, summary


def merge_ledger_deltas(ledger_v1: list, all_deltas: list) -> tuple[list, dict]:
    """
    合并所有阶段2输出的ledger_delta到登记表中
    输入: ledger_v1 (阶段1 person_ledger), all_deltas[] (所有阶段2的ledger_delta)
    输出: (ledger_v2, stats)
    """
    import copy
    ledger = copy.deepcopy(ledger_v1)

    stats = {
        "entries_unchanged": 0,
        "entries_confirmed": 0,
        "entries_added": 0,
        "entries_corrected": 0,
        "entries_disputed": 0,
    }

    def find_entry(ledger, person, field):
        for e in ledger:
            if e["person"] == person and e["field"] == field:
                return e
        return None

    for delta in all_deltas:
        if delta is None:
            continue

        # additions
        for add in delta.get("additions", []):
            match = find_entry(ledger, add["person"], add["field"])
            if match:
                match.setdefault("source_msg_ids", [])
                match["source_msg_ids"].extend(add.get("source_msg_ids", []))
                match["source_msg_ids"] = list(set(match["source_msg_ids"]))
                match["last_updated_stage"] = "stage2"
            else:
                ledger.append(add)
                stats["entries_added"] += 1

        # confirmations
        for conf in delta.get("confirmed", []):
            entry = find_entry(ledger, conf["person"], conf["field"])
            if entry:
                entry.setdefault("source_msg_ids", [])
                mid = conf.get("match_source_msg_id")
                if mid and mid not in entry["source_msg_ids"]:
                    entry["source_msg_ids"].append(mid)
                entry["last_updated_stage"] = "stage2"
                if entry.get("status") == "unverified":
                    entry["status"] = "confirmed"
                stats["entries_confirmed"] += 1

        # corrections
        for corr in delta.get("corrections", []):
            entry = find_entry(ledger, corr["person"], corr["field"])
            if entry:
                entry.setdefault("old_values", [])
                entry["old_values"].append({
                    "old_value": entry["value"],
                    "corrected_by": "stage2",
                })
                entry["value"] = corr["new_value"]
                mid = corr.get("correction_source_msg_id")
                if mid and mid not in entry.get("source_msg_ids", []):
                    entry.setdefault("source_msg_ids", [])
                    entry["source_msg_ids"].append(mid)
                entry["status"] = "confirmed"
                entry["last_updated_stage"] = "stage2"
                entry.setdefault("notes", "")
                entry["notes"] += (
                    f" | 阶段2修正: {corr['old_value']} → "
                    f"{corr['new_value']}，原因：{corr.get('reason', '')}"
                )
                stats["entries_corrected"] += 1

        # disputes
        for disp in delta.get("disputes", []):
            entry = find_entry(ledger, disp["person"], disp["field"])
            if entry:
                entry.setdefault("disputed_versions", [])
                entry["disputed_versions"].append({
                    "value": disp["conflicting_value"],
                    "source_msg_id": disp.get("conflicting_source_msg_id"),
                    "reported_in": "stage2",
                })
                entry["status"] = "disputed"
                entry["last_updated_stage"] = "stage2"
                stats["entries_disputed"] += 1

    stats["total"] = len(ledger)
    # unchanged = 未被任何delta触碰过的条目数（按条目标识去重，避免同一条目被多种delta
    # 触碰时重复计数导致负数）
    touched = {
        (e["person"], e["field"]) for e in ledger
        if e.get("last_updated_stage") == "stage2"
    }
    stats["entries_unchanged"] = max(0, len(ledger) - len(touched))

    return ledger, stats


# ── 分片消息编号换算 ──────────────────────────────────

# 分片模式下，每个分片的消息从1开始局部编号（local_id）。
# 合并时必须把局部编号换算回全局编号，否则重叠区消息会重复/冲突。
# 切片约定: 分片 k（从1起）覆盖全局消息
#   [ (k-1)*step + 1 , (k-1)*step + CHUNK_SIZE ]，step = CHUNK_SIZE - OVERLAP
# 换算公式: 局部编号 i ↔ 全局编号 (k-1)*step + i

# 所有需要换算的编号类字段名
_MSG_ID_FIELDS = (
    "msg_id",
    "source_msg_id",
    "source_msg_ids",
    "key_message_ids",
    "noise_msg_ids",
    "evidence_msg_ids",
    "match_source_msg_id",
    "correction_source_msg_id",
    "conflicting_source_msg_id",
)


def compute_chunk_offsets(chunk_size: int, overlap: int, num_chunks: int) -> list:
    """返回每个分片的全局偏移量，长度 = num_chunks。

    offset_k = (k-1) * (chunk_size - overlap)，分片编号从1起。
    """
    step = chunk_size - overlap
    return [(k - 1) * step for k in range(1, num_chunks + 1)]


def rebase_msg_ids(obj, offset: int):
    """递归遍历 dict/list，对全部编号类字段统一加 offset。

    - 单值字段 (msg_id, source_msg_id, ...): int 直接加，str 则数字字符串加
    - 列表字段 (source_msg_ids, key_message_ids, noise_msg_ids, ...): 逐个加
    原地修改并返回 obj。
    """
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in _MSG_ID_FIELDS:
                obj[key] = _add_offset(value, offset)
            else:
                rebase_msg_ids(value, offset)
    elif isinstance(obj, list):
        for item in obj:
            rebase_msg_ids(item, offset)
    return obj


def _add_offset(value, offset: int):
    if isinstance(value, int):
        return value + offset
    if isinstance(value, str):
        if value.isdigit():
            # 保持前导零宽度，如 "0003" + 900 -> "0903"
            return str(int(value) + offset).zfill(len(value))
        if value:
            # 非纯数字ID（如 HTML 分片的 "c000001"）无法换算，警告并跳过
            import warnings
            warnings.warn(
                f"无法换算非数字消息ID: {value!r}（分片偏移 {offset} 未应用）",
                RuntimeWarning,
            )
        return value
    if isinstance(value, list):
        return [_add_offset(v, offset) for v in value]
    return value


def merge_noise_chunks(upload_dir: str, chunk_size: int, overlap: int) -> list:
    """读取全部 1A_noise_chunk_*_msg_ids.json，换算全局编号后并集去重。

    输入: upload_dir, 分片参数
    输出: 全局去重后的 noise_msg_ids 列表（int，升序）
    """
    import glob

    chunk_files = sorted(glob.glob(
        os.path.join(upload_dir, "1A_noise_chunk_*_msg_ids.json")
    ))
    if not chunk_files:
        return []

    # 解析 chunk_id，按 id 排序计算偏移
    chunk_ids = []
    for f in chunk_files:
        name = os.path.basename(f)
        cid = int(name.split("_")[3])  # 1A_noise_chunk_{id}_msg_ids.json
        chunk_ids.append(cid)
    max_chunk = max(chunk_ids)
    offsets = compute_chunk_offsets(chunk_size, overlap, max_chunk)

    all_ids = []
    for f in chunk_files:
        with open(f, "r", encoding="utf-8") as fh:
            chunk_data = json.load(fh)
        cid = chunk_data.get("chunk_id")
        if cid is None:
            name = os.path.basename(f)
            cid = int(name.split("_")[3])
        offset = offsets[cid - 1]
        noise = chunk_data["data"]["noise_msg_ids"]
        all_ids.extend(_add_offset(noise, offset))

    # 去重（列表内元素可能混 int/str，统一转 int）
    unique = sorted({int(i) for i in all_ids})
    return unique
