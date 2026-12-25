"""
话题合并、登记表 Delta 合并与分片编号工具
"""
import copy
import glob
import json
import os
import re
from datetime import datetime
from typing import Optional


# ── 时间与编号辅助 ──────────────────────────────────────

_CHUNK_FILE_RE = re.compile(r"chunk_(\d+)")
_TOPIC_FILE_RE = re.compile(r"topic_(\d+)")
_FLEX_TIME_RE = re.compile(
    r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[ T](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?$"
)


def extract_chunk_id(path: str) -> int:
    m = _CHUNK_FILE_RE.search(os.path.basename(path))
    return int(m.group(1)) if m else 0


def extract_topic_id(path: str) -> int:
    m = _TOPIC_FILE_RE.search(os.path.basename(path))
    return int(m.group(1)) if m else 0


def _parse_time_point(raw: str) -> tuple[int, str]:
    """将时间字符串解析为可比较的 (有效性标记, 归一化键)。"""
    s = (raw or "").strip()
    if not s:
        return (1, "")
    iso_s = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso_s)
        return (0, dt.strftime("%Y-%m-%d %H:%M:%S"))
    except ValueError:
        pass
    m = _FLEX_TIME_RE.match(s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4) or 0)
        mm = int(m.group(5) or 0)
        ss = int(m.group(6) or 0)
        return (0, f"{y:04d}-{mo:02d}-{d:02d} {hh:02d}:{mm:02d}:{ss:02d}")
    return (1, s)


def _split_time_range(time_range: str) -> tuple[str, str]:
    tr = (time_range or "").strip()
    if "~" in tr:
        parts = tr.split("~", 1)
        return parts[0].strip(), parts[1].strip()
    return tr, tr


def _topic_start_sort_key(topic: dict) -> tuple:
    start_str, _ = _split_time_range(topic.get("time_range", ""))
    return (*_parse_time_point(start_str), int(topic.get("topic_id", 0) or 0))


def _merge_msg_ids(group: list[dict]) -> Optional[list[int]]:
    ids: set[int] = set()
    has_any = False
    for t in group:
        raw_ids = t.get("msg_ids")
        if isinstance(raw_ids, list) and raw_ids:
            has_any = True
            for x in raw_ids:
                ids.add(int(x))
    return sorted(ids) if has_any else None


def _merge_msg_ranges(group: list[dict]) -> Optional[list[list[int]]]:
    intervals: list[list[int]] = []
    for t in group:
        raw_ranges = t.get("msg_ranges")
        if isinstance(raw_ranges, list):
            for r in raw_ranges:
                if isinstance(r, (list, tuple)) and len(r) == 2:
                    a, b = int(r[0]), int(r[1])
                    if a > b:
                        a, b = b, a
                    intervals.append([a, b])
    if not intervals:
        return None
    intervals.sort()
    merged = [intervals[0]]
    for a, b in intervals[1:]:
        if a <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


# ── 分片话题 ID 重映射 ──────────────────────────────────

def remap_chunk_topic_ids(
    chunk_topics: list[dict],
    start_tid: int,
    chunk_id: Optional[int] = None,
) -> tuple[list[dict], int]:
    """为单个分片内的话题分配全局唯一 topic_id，并同步重映射片内 related_to。

    返回: (remapped_topics, next_tid)
    """
    copied = [copy.deepcopy(t) for t in chunk_topics]
    local_to_global: dict = {}
    next_tid = start_tid

    for t in copied:
        old_id = t.get("topic_id")
        t["chunk_topic_id"] = old_id
        if chunk_id is not None:
            t["chunk_id"] = chunk_id
        t["topic_id"] = next_tid
        if old_id is not None:
            local_to_global[old_id] = next_tid
        next_tid += 1

    for t in copied:
        rel = t.get("related_to")
        if rel is None:
            continue
        if rel in local_to_global and local_to_global[rel] != t["topic_id"]:
            t["related_to"] = local_to_global[rel]
        else:
            t["unmapped_related_to"] = rel
            t["related_to"] = None
            t["relation_type"] = None

    return copied, next_tid


# ── 话题合并（阶段1.5） ─────────────────────────────────

def merge_related_topics(
    topics: list,
    *,
    max_ai_weight_gap: int = 30,
) -> tuple[list, dict]:
    """合并被打断后又恢复的 continuation 话题，按时间排序并重映射 related_to。

    输入: topics[] (阶段1B 输出的所有话题)
    输出: (merged_topics, summary)
    """
    copied = [copy.deepcopy(t) for t in topics]
    index = {t["topic_id"]: t for t in copied if "topic_id" in t}

    merge_groups: list[list[dict]] = []
    root_group_map: dict = {}
    merge_log: list[dict] = []

    # 第一遍：收集所有非 continuation 根话题
    for t in copied:
        if t.get("related_to") is None or t.get("relation_type") != "continuation":
            grp = [t]
            merge_groups.append(grp)
            root_group_map[t["topic_id"]] = grp

    # 第二遍：沿 related_to 链把 continuation 归入其根所在组
    # 孤儿引用与循环引用均保留为独立话题，绝不静默丢弃
    for topic in copied:
        if topic.get("relation_type") != "continuation" or topic.get("related_to") is None:
            continue

        tid = topic["topic_id"]
        orig_rel = topic["related_to"]
        cur = orig_rel
        seen = {tid}
        found_root = None
        reason = None

        while cur is not None:
            if cur in seen:
                reason = "cycle"
                break
            seen.add(cur)
            parent = index.get(cur)
            if parent is None:
                reason = "orphan"
                break
            if parent.get("related_to") is None or parent.get("relation_type") != "continuation":
                found_root = cur
                break
            cur = parent.get("related_to")

        if found_root is not None and found_root in root_group_map:
            grp = root_group_map[found_root]
            if tid not in [t["topic_id"] for t in grp]:
                grp.append(topic)
        else:
            # 孤儿或成环：保留为独立话题
            standalone = copy.deepcopy(topic)
            standalone["related_to"] = None
            standalone["relation_type"] = None
            grp = [standalone]
            merge_groups.append(grp)
            root_group_map[tid] = grp
            if reason == "cycle":
                merge_log.append({
                    "group": [tid],
                    "decision": "cycle_broken",
                    "reason": f"检测到 continuation 循环引用（related_to={orig_rel}），保留为独立话题",
                })
            else:
                merge_log.append({
                    "group": [tid],
                    "decision": "orphan_kept",
                    "reason": f"related_to={orig_rel} 不存在，保留为独立话题",
                })

    # 合并判定 + 合并计算
    merged_topics: list[dict] = []
    # 记录“原 topic_id -> 合并后所在临时主 topic_id”，用于最终重映射 related_to
    old_to_primary: dict = {}

    for group in merge_groups:
        if len(group) == 1:
            single = group[0]
            merged_topics.append(single)
            old_to_primary[single["topic_id"]] = single["topic_id"]
            continue

        group.sort(key=_topic_start_sort_key)
        primary = group[0]
        continuations = group[1:]

        primary_weight = primary.get("ai_weight", 0) or 0
        should_merge = all(
            abs((c.get("ai_weight", 0) or 0) - primary_weight) <= max_ai_weight_gap
            for c in continuations
        )

        if not should_merge:
            for item in group:
                merged_topics.append(item)
                old_to_primary[item["topic_id"]] = item["topic_id"]
            merge_log.append({
                "group": [t["topic_id"] for t in group],
                "decision": "kept_separate",
                "reason": f"ai_weight差距超过 {max_ai_weight_gap}",
            })
            continue

        all_participants = list(dict.fromkeys(
            p for t in group for p in t.get("participants", [])
        ))
        all_persons = list(dict.fromkeys(
            p for t in group for p in t.get("related_persons", [])
        ))

        time_points = []
        for t in group:
            s0, s1 = _split_time_range(t.get("time_range", ""))
            if s0:
                time_points.append((_parse_time_point(s0), s0))
            if s1:
                time_points.append((_parse_time_point(s1), s1))
        if time_points:
            min_time = min(time_points, key=lambda x: x[0])[1]
            max_time = max(time_points, key=lambda x: x[0])[1]
            merged_time_range = f"{min_time} ~ {max_time}"
        else:
            merged_time_range = primary.get("time_range", "")

        total_msg = sum(t.get("msg_count", 0) or 0 for t in group)
        if total_msg > 0:
            weighted_heat = sum(
                (t.get("heat_score", 0) or 0) * (t.get("msg_count", 0) or 0)
                for t in group
            ) / total_msg
        else:
            weighted_heat = primary.get("heat_score", 0) or 0

        max_ai = max(t.get("ai_weight", 0) or 0 for t in group)
        unique_keys = list(dict.fromkeys(
            k for t in group for k in t.get("key_message_ids", [])
        ))[:5]

        merged = {
            "topic_id": primary["topic_id"],
            "topic_name": primary.get("topic_name", ""),
            "time_range": merged_time_range,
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
        merged_msg_ids = _merge_msg_ids(group)
        if merged_msg_ids is not None:
            merged["msg_ids"] = merged_msg_ids
        merged_msg_ranges = _merge_msg_ranges(group)
        if merged_msg_ranges is not None:
            merged["msg_ranges"] = merged_msg_ranges

        merged_topics.append(merged)
        for t in group:
            old_to_primary[t["topic_id"]] = primary["topic_id"]
        merge_log.append({
            "group": [t["topic_id"] for t in group],
            "decision": "merged",
            "reason": "continuation同话题合并",
        })

    # 按时间顺序排序后再重新分配 topic_id（1..N）
    merged_topics.sort(key=_topic_start_sort_key)
    primary_to_new: dict = {}
    for idx, topic in enumerate(merged_topics, 1):
        old_id = topic.get("topic_id")
        topic["original_topic_id"] = old_id
        topic["topic_id"] = idx
        primary_to_new[old_id] = idx

    # 重映射所有未合并话题（如 branch、kept_separate continuation）的 related_to
    for topic in merged_topics:
        rel = topic.get("related_to")
        if rel is None:
            continue
        target_primary = old_to_primary.get(rel)
        target_new = primary_to_new.get(target_primary) if target_primary is not None else None
        if target_new is not None and target_new != topic["topic_id"]:
            topic["related_to"] = target_new
        else:
            merge_log.append({
                "group": [topic["topic_id"]],
                "decision": "related_to_cleared",
                "reason": f"原 related_to={rel} 无法映射到合并后话题",
            })
            topic["related_to"] = None
            topic["relation_type"] = None

    summary = {
        "total_topics_before": len(topics),
        "total_topics_after": len(merged_topics),
        "merge_log": merge_log,
    }
    return merged_topics, summary


# ── 登记表 Delta 合并（阶段2后） ─────────────────────────

def _norm_key(person, field) -> tuple[str, str]:
    return (str(person or "").strip(), str(field or "").strip())


def _norm_val(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _append_note(entry: dict, text: str) -> None:
    existing = (entry.get("notes") or "").strip()
    entry["notes"] = f"{existing} | {text}" if existing else text


def merge_ledger_deltas(ledger_v1: list, all_deltas: list) -> tuple[list, dict]:
    """合并所有阶段2输出的 ledger_delta 到登记表中。

    输入: ledger_v1 (阶段1 person_ledger), all_deltas[] (所有阶段2的 ledger_delta)
    输出: (ledger_v2, stats)
    """
    ledger = copy.deepcopy(ledger_v1)
    v1_keys = {_norm_key(e.get("person"), e.get("field")) for e in ledger}
    touched_v1_keys: set[tuple[str, str]] = set()

    stats = {
        "entries_unchanged": 0,
        "entries_confirmed": 0,
        "entries_added": 0,
        "entries_add_merged": 0,
        "entries_add_disputed": 0,
        "entries_corrected": 0,
        "entries_disputed": 0,
        "unmatched_deltas": [],
    }

    def find_entry(person, field) -> Optional[dict]:
        target = _norm_key(person, field)
        for e in ledger:
            if _norm_key(e.get("person"), e.get("field")) == target:
                return e
        return None

    for delta in all_deltas:
        if not delta:
            continue

        # additions
        for add in delta.get("additions", []):
            key = _norm_key(add.get("person"), add.get("field"))
            match = find_entry(add.get("person"), add.get("field"))
            if match is not None:
                match.setdefault("source_msg_ids", [])
                match["source_msg_ids"] = list(dict.fromkeys(
                    match["source_msg_ids"] + list(add.get("source_msg_ids", []))
                ))
                match["last_updated_stage"] = "stage2"
                if key in v1_keys:
                    touched_v1_keys.add(key)

                existing_val = _norm_val(match.get("value"))
                new_val = _norm_val(add.get("value"))
                if new_val and existing_val and new_val != existing_val:
                    match.setdefault("disputed_versions", [])
                    add_ids = add.get("source_msg_ids", [])
                    match["disputed_versions"].append({
                        "value": add.get("value", ""),
                        "source_msg_id": add_ids[0] if add_ids else None,
                        "reported_in": "stage2_addition",
                    })
                    match["status"] = "disputed"
                    stats["entries_add_disputed"] += 1
                else:
                    stats["entries_add_merged"] += 1
            else:
                new_entry = copy.deepcopy(add)
                new_entry.setdefault("source_msg_ids", [])
                new_entry.setdefault("status", "unverified")
                new_entry.setdefault("first_seen_stage", "stage2")
                new_entry.setdefault("last_updated_stage", "stage2")
                new_entry.setdefault("notes", "")
                ledger.append(new_entry)
                stats["entries_added"] += 1

        # confirmations
        for conf in delta.get("confirmed", []):
            key = _norm_key(conf.get("person"), conf.get("field"))
            entry = find_entry(conf.get("person"), conf.get("field"))
            if entry is None:
                stats["unmatched_deltas"].append({
                    "type": "confirmed",
                    "person": conf.get("person"),
                    "field": conf.get("field"),
                })
                continue
            entry.setdefault("source_msg_ids", [])
            mid = conf.get("match_source_msg_id")
            if mid is not None and mid not in entry["source_msg_ids"]:
                entry["source_msg_ids"].append(mid)
            entry["last_updated_stage"] = "stage2"
            if entry.get("status") == "unverified":
                entry["status"] = "confirmed"
            if key in v1_keys:
                touched_v1_keys.add(key)
            stats["entries_confirmed"] += 1

        # corrections
        for corr in delta.get("corrections", []):
            key = _norm_key(corr.get("person"), corr.get("field"))
            entry = find_entry(corr.get("person"), corr.get("field"))
            if entry is None or "new_value" not in corr:
                stats["unmatched_deltas"].append({
                    "type": "correction",
                    "person": corr.get("person"),
                    "field": corr.get("field"),
                    "reason": "entry_not_found" if entry is None else "missing_new_value",
                })
                continue

            prev_val = entry.get("value", "")
            old_val_label = corr.get("old_value", prev_val)
            new_val = corr["new_value"]
            mid = corr.get("correction_source_msg_id")

            entry.setdefault("source_msg_ids", [])
            if mid is not None and mid not in entry["source_msg_ids"]:
                entry["source_msg_ids"].append(mid)
            entry["last_updated_stage"] = "stage2"

            # 若条目已处于 disputed，保留 disputed 状态交由阶段 2.5 裁决，不直接覆盖
            if entry.get("status") == "disputed":
                entry.setdefault("disputed_versions", [])
                entry["disputed_versions"].append({
                    "value": new_val,
                    "source_msg_id": mid,
                    "reported_in": "stage2_correction",
                })
                _append_note(
                    entry,
                    f"阶段2修正候选（原条目存疑未覆盖）: {old_val_label} → {new_val}，原因：{corr.get('reason', '')}",
                )
            else:
                entry.setdefault("old_values", [])
                entry["old_values"].append({
                    "old_value": prev_val,
                    "corrected_by": "stage2",
                })
                entry["value"] = new_val
                entry["status"] = "confirmed"
                _append_note(
                    entry,
                    f"阶段2修正: {old_val_label} → {new_val}，原因：{corr.get('reason', '')}",
                )

            if key in v1_keys:
                touched_v1_keys.add(key)
            stats["entries_corrected"] += 1

        # disputes
        for disp in delta.get("disputes", []):
            key = _norm_key(disp.get("person"), disp.get("field"))
            entry = find_entry(disp.get("person"), disp.get("field"))
            if entry is None:
                stats["unmatched_deltas"].append({
                    "type": "dispute",
                    "person": disp.get("person"),
                    "field": disp.get("field"),
                })
                continue
            entry.setdefault("disputed_versions", [])
            dv = {
                "value": disp.get("conflicting_value", ""),
                "source_msg_id": disp.get("conflicting_source_msg_id"),
                "reported_in": "stage2",
            }
            if disp.get("analysis"):
                dv["analysis"] = disp["analysis"]
            entry["disputed_versions"].append(dv)
            entry["status"] = "disputed"
            entry["last_updated_stage"] = "stage2"
            if key in v1_keys:
                touched_v1_keys.add(key)
            stats["entries_disputed"] += 1

    stats["total"] = len(ledger)
    stats["entries_unchanged"] = len(v1_keys - touched_v1_keys)
    return ledger, stats


# ── 分片边界与噪音汇总 ──────────────────────────────────

def compute_chunk_ranges(
    total_messages: int,
    chunk_size: int,
    overlap: int,
) -> list[tuple[int, int]]:
    """返回覆盖 [0, total_messages) 的 0-based 左闭右开分片区间列表。"""
    if total_messages <= 0:
        return []
    if chunk_size <= 0:
        raise ValueError("chunk_size 必须大于 0")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap 必须满足 0 <= overlap < chunk_size")

    step = chunk_size - overlap
    ranges: list[tuple[int, int]] = []
    start = 0
    while start < total_messages:
        end = min(start + chunk_size, total_messages)
        ranges.append((start, end))
        if end >= total_messages:
            break
        start += step
    return ranges


def compute_chunk_offsets(chunk_size: int, overlap: int, num_chunks: int) -> list[int]:
    """返回每个分片的全局起始偏移量（0-based），长度 = num_chunks。"""
    if chunk_size <= 0:
        raise ValueError("chunk_size 必须大于 0")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap 必须满足 0 <= overlap < chunk_size")
    step = chunk_size - overlap
    return [(k - 1) * step for k in range(1, num_chunks + 1)]


def merge_noise_chunks(upload_dir: str) -> list[int]:
    """读取全部 1A_noise_chunk_*_msg_ids.json（按整数 chunk_id 排序），返回去重升序 global_id 列表。"""
    chunk_files = sorted(
        glob.glob(os.path.join(upload_dir, "1A_noise_chunk_*_msg_ids.json")),
        key=extract_chunk_id,
    )
    if not chunk_files:
        return []

    unique_ids: set[int] = set()
    for f in chunk_files:
        with open(f, "r", encoding="utf-8") as fh:
            chunk_data = json.load(fh)
        noise = chunk_data["data"]["noise_msg_ids"]
        for item in noise:
            unique_ids.add(int(item))

    return sorted(unique_ids)
