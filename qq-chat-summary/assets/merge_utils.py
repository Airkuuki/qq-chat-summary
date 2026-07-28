"""
话题合并后处理工具
基于阶段1输出的 related_to + relation_type 合并被打断后又恢复的话题
"""
import json


def merge_related_topics(topics: list) -> tuple[list, dict]:
    """
    输入: topics[] (阶段1输出的所有话题，按topic_id排序)
    输出: (merged_topics, merge_log)
    """
    visited = set()
    merge_groups = []  # list of list of topics

    # 1. 建立合并组
    for i, topic in enumerate(topics):
        tid = topic["topic_id"]
        if tid in visited:
            continue

        if (topic.get("related_to") is None
                or topic.get("relation_type") != "continuation"):
            merge_groups.append([topic])
            visited.add(tid)
        else:
            # 沿related_to链回溯找根
            root_id = topic["related_to"]
            max_iters = len(topics)
            iters = 0
            while iters < max_iters:
                root_topic = next(
                    (t for t in topics if t["topic_id"] == root_id), None
                )
                if root_topic is None:
                    break
                if (root_topic.get("related_to") is None
                        or root_topic.get("related_to") == root_id):
                    break
                root_id = root_topic["related_to"]
                iters += 1

            # 找到包含 root_id 的 merge_group
            found = False
            for group in merge_groups:
                if any(t["topic_id"] == root_id for t in group):
                    group.append(topic)
                    found = True
                    break
            if not found:
                root_topic = next(
                    (t for t in topics if t["topic_id"] == root_id), None
                )
                if root_topic:
                    merge_groups.append([root_topic, topic])
                else:
                    merge_groups.append([topic])
            visited.add(tid)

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

    stats["entries_unchanged"] = len(ledger) - (
        stats["entries_added"]
        + stats["entries_confirmed"]
        + stats["entries_corrected"]
        + stats["entries_disputed"]
    )
    stats["total"] = len(ledger)

    return ledger, stats
