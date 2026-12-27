"""
qq-chat-summary 统一程序化流水线 CLI

集中管理所有确定性步骤（预处理、切片、去重汇总、话题合并、
阶段2切片、Bundle、Delta合并、第三部分确定性渲染、门槛验证、清理）。
仅使用 Python 标准库（.xlsx 解析依赖可选包 openpyxl）。

用法:
    python assets/pipeline.py preprocess --input chat.json [--chunk-spec 1000]
    python assets/pipeline.py prepare-1ab --upload-dir <dir>
    python assets/pipeline.py merge-1a --upload-dir <dir>
    python assets/pipeline.py merge-1b --upload-dir <dir>
    python assets/pipeline.py merge-topics --upload-dir <dir>
    python assets/pipeline.py prepare-2 --upload-dir <dir> [--batch-max-messages 2000]
    python assets/pipeline.py bundle-2 --upload-dir <dir>
    python assets/pipeline.py merge-deltas --upload-dir <dir>
    python assets/pipeline.py render-appendix --upload-dir <dir>
    python assets/pipeline.py verify --upload-dir <dir> --stage <stage>
    python assets/pipeline.py cleanup --upload-dir <dir> [--include-prompts]
    （兼容保留旧拆分命令 prepare-1a / prepare-1b）
"""

import argparse
import dataclasses
import glob
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

# 确保可导入同目录模块（作为独立脚本运行，__file__ 恒已定义）
ASSETS_DIR = Path(__file__).resolve().parent
if str(ASSETS_DIR) not in sys.path:
    sys.path.insert(0, str(ASSETS_DIR))

from format_parser import (  # noqa: E402
    NormalizedMessage,
    _parse_bound,
    _in_time_range,
    detect_and_parse,
    format_messages,
)
from merge_utils import (  # noqa: E402
    _split_time_range,
    _topic_start_sort_key,
    compute_chunk_ranges,
    extract_chunk_id,
    extract_topic_id,
    merge_ledger_deltas,
    merge_noise_chunks,
    merge_related_topics,
    remap_chunk_topic_ids,
)

APPENDIX_FILENAME = "APPENDIX_TOPICS.md"
PLACEHOLDER_TOKENS = ("<你的", "<...", "{TIMESTAMP}", "{UPLOAD_DIR}")


# ── JSON / 消息序列化工具 ─────────────────────────────────

class _MsgEncoder(json.JSONEncoder):
    def default(self, o):
        if dataclasses.is_dataclass(o):
            return dataclasses.asdict(o)
        return super().default(o)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: str | Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: str | Path, stage: str, data: Any, *, compact: bool = False, **extra) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(str(path))), exist_ok=True)
    payload: dict[str, Any] = {"stage": stage, "timestamp": _now_iso()}
    payload.update(extra)
    payload["data"] = data
    with open(path, "w", encoding="utf-8") as f:
        if compact:
            json.dump(payload, f, cls=_MsgEncoder, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(payload, f, cls=_MsgEncoder, ensure_ascii=False, indent=2)
    return str(path)


def _load_messages(upload_dir: str) -> tuple[list[NormalizedMessage], dict]:
    """从 00_extraction_result.json 还原 NormalizedMessage 列表与元数据。"""
    raw = _read_json(os.path.join(upload_dir, "00_extraction_result.json"))["data"]
    valid_fields = {f.name for f in dataclasses.fields(NormalizedMessage)}
    messages: list[NormalizedMessage] = []
    for idx, item in enumerate(raw.get("messages", []), 1):
        filtered = {k: v for k, v in item.items() if k in valid_fields}
        msg = NormalizedMessage(**filtered)
        if not msg.global_id:
            msg.global_id = idx
        messages.append(msg)
    return messages, raw


def _load_noise_set(upload_dir: str) -> set[int]:
    path = os.path.join(upload_dir, "1A_noise_msg_ids.json")
    if not os.path.exists(path):
        return set()
    data = _read_json(path)["data"]
    return {int(x) for x in data.get("noise_msg_ids", [])}


def _load_stage1b_ledger(upload_dir: str) -> list[dict]:
    """优先使用阶段 1B-3 审视产物中的登记表，否则回退至 1B_session_output.json。"""
    reviewed = os.path.join(upload_dir, "1B_3_reviewed_topics.json")
    if os.path.exists(reviewed):
        rdata = _read_json(reviewed).get("data", {})
        if isinstance(rdata.get("person_ledger"), list):
            return rdata["person_ledger"]
    base = _read_json(os.path.join(upload_dir, "1B_session_output.json"))["data"]
    return base.get("person_ledger", [])


def parse_chunk_param(
    spec: Optional[str],
    default_overlap_ratio: float = 0.1,
) -> tuple[Optional[int], Optional[int], Optional[str]]:
    """解析切片参数: 'direct' | '1000' | '1500/150' | None。"""
    s = (spec or "").strip().lower()
    if not s:
        return None, None, None
    if s == "direct":
        return None, None, "direct"
    if "/" in s:
        a, b = s.split("/", 1)
        chunk_size, overlap = int(a.strip()), int(b.strip())
    else:
        chunk_size = int(s)
        overlap = max(1, round(chunk_size * default_overlap_ratio))
    if chunk_size <= 0:
        raise ValueError("CHUNK_SIZE 必须大于 0")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("OVERLAP 必须满足 0 <= OVERLAP < CHUNK_SIZE")
    return chunk_size, overlap, "sharded"


# ── 子命令实现 ──────────────────────────────────────────

def cmd_preprocess(args: argparse.Namespace) -> int:
    input_path = os.path.abspath(args.input)
    upload_dir = os.path.abspath(args.upload_dir) if args.upload_dir else os.path.dirname(input_path)
    os.makedirs(upload_dir, exist_ok=True)

    result = detect_and_parse(
        input_path,
        time_start=args.time_start,
        time_end=args.time_end,
        include_recalled=args.include_recalled,
    )

    print(f"群名: {result.chat_name}")
    print(f"原始格式: {result.source_format}")
    print(f"消息总数: {result.total_messages}")
    print(f"撤回消息数: {result.recalled_count}（{'已保留' if args.include_recalled else '已跳过'}）")
    print(f"参与人数: {len(result.participants)}")
    print(f"时间范围: {result.time_range}")
    if result.parse_warnings:
        print(f"解析警告 ({len(result.parse_warnings)} 条):")
        for w in result.parse_warnings[:10]:
            print(f"  - {w}")

    formatted = format_messages(
        result.messages,
        include_ids=True,
        include_time=True,
        index_of=lambda m: m.global_id,
    )
    fmt_path = os.path.join(upload_dir, "00_chat_formatted.txt")
    with open(fmt_path, "w", encoding="utf-8") as f:
        f.write(formatted)
    print(f"[持久化] 格式化文本 -> {fmt_path}")

    res_path = _write_json(os.path.join(upload_dir, "00_extraction_result.json"), "00", result)
    print(f"[持久化] 解析结果 -> {res_path}")

    chunk_size, overlap, mode = parse_chunk_param(args.chunk_spec)
    if mode is None:
        if result.total_messages <= args.direct_threshold:
            mode = "direct"
            chunk_size, overlap = None, None
        else:
            mode = "pending_confirmation"
            chunk_size, overlap = None, None
            print(f"[等待确认] 检测到 {result.total_messages} 条消息（>{args.direct_threshold}），请询问用户选择处理模式：")
            print('  - 直接模式: "direct"')
            print('  - 默认推荐: "1000" (CHUNK_SIZE=1000, OVERLAP=100)')
            print('  - 大切片:   "2000" (CHUNK_SIZE=2000, OVERLAP=200)')
            print('  - 小切片:   "500"  (CHUNK_SIZE=500, OVERLAP=50)')
            print('  - 自定义:   "1500/150"')

    params = {
        "CHUNK_SIZE": chunk_size,
        "OVERLAP": overlap,
        "mode": mode,
        "total_messages": result.total_messages,
        "recalled_count": result.recalled_count,
        "include_recalled": args.include_recalled,
    }
    params_path = _write_json(os.path.join(upload_dir, "00_pipeline_params.json"), "00", params)
    print(f"[持久化] 流水线参数 -> {params_path}")
    print(f"[目录] upload_dir = {upload_dir}")
    return 0


def _write_raw_chunks_manifest(
    upload_dir: str,
    *,
    prefix: str,
    stage_tag: str,
    label: str,
) -> int:
    messages, _ = _load_messages(upload_dir)
    params = _read_json(os.path.join(upload_dir, "00_pipeline_params.json"))["data"]
    mode = params["mode"]
    if mode == "pending_confirmation":
        raise RuntimeError("00_pipeline_params.json 的 mode 为 pending_confirmation，请先确认切片参数并重跑 preprocess")

    prompts_dir = os.path.join(upload_dir, "tmp_prompts")
    os.makedirs(prompts_dir, exist_ok=True)

    if mode == "direct":
        ranges = [(0, len(messages))]
    else:
        ranges = compute_chunk_ranges(len(messages), int(params["CHUNK_SIZE"]), int(params["OVERLAP"]))

    chunks_meta = []
    for chunk_id, (start, end) in enumerate(ranges, 1):
        chunk_msgs = messages[start:end]
        out_txt = os.path.join(prompts_dir, f"{prefix}_chunk_{chunk_id}.txt")
        text = format_messages(
            chunk_msgs,
            include_ids=True,
            include_time=True,
            compact=True,
            index_of=lambda m: m.global_id,
        )
        with open(out_txt, "w", encoding="utf-8") as f:
            f.write(text)
        chunks_meta.append({
            "chunk_id": chunk_id,
            "start_global_id": chunk_msgs[0].global_id if chunk_msgs else 0,
            "end_global_id": chunk_msgs[-1].global_id if chunk_msgs else 0,
            "message_count": len(chunk_msgs),
            "path": out_txt,
        })

    manifest_path = _write_json(
        os.path.join(prompts_dir, f"{prefix}_manifest.json"),
        stage_tag,
        {"mode": mode, "total_chunks": len(chunks_meta), "chunks": chunks_meta},
        compact=True,
    )
    print(f"[{label}] mode={mode}, 分片数={len(chunks_meta)} -> {manifest_path}")
    return 0


def cmd_prepare_1ab(args: argparse.Namespace) -> int:
    return _write_raw_chunks_manifest(
        os.path.abspath(args.upload_dir),
        prefix="1AB",
        stage_tag="1AB_prep",
        label="阶段1AB准备（每片单代理复用）",
    )


def cmd_prepare_1a(args: argparse.Namespace) -> int:
    return _write_raw_chunks_manifest(
        os.path.abspath(args.upload_dir),
        prefix="1A",
        stage_tag="1A_prep",
        label="阶段1A准备",
    )


def cmd_merge_1a(args: argparse.Namespace) -> int:
    upload_dir = os.path.abspath(args.upload_dir)
    messages, _ = _load_messages(upload_dir)
    unique_noise_ids = merge_noise_chunks(upload_dir)

    chunk_files = sorted(
        glob.glob(os.path.join(upload_dir, "1A_noise_chunk_*_msg_ids.json")),
        key=extract_chunk_id,
    )
    if not chunk_files:
        raise FileNotFoundError("未找到任何 1A_noise_chunk_*_msg_ids.json")

    noise_by_type_raw: dict[str, int] = {}
    for cf in chunk_files:
        summary = _read_json(cf).get("data", {}).get("noise_summary", {})
        for k, v in (summary.get("noise_by_type") or {}).items():
            noise_by_type_raw[k] = noise_by_type_raw.get(k, 0) + int(v)

    merged_summary = {
        "total_messages": len(messages),
        "noise_count": len(unique_noise_ids),
        "noise_by_type": noise_by_type_raw,
        "noise_by_type_note": "分片模式下 noise_by_type 按分片直接求和，重叠区可能存在重复计数；total_messages 与 noise_count 为精确去重值",
        "note": "所有噪音消息不参与后续话题识别、性格观察和个人信息登记",
    }
    noise_path = _write_json(
        os.path.join(upload_dir, "1A_noise_msg_ids.json"),
        "1A",
        {"noise_msg_ids": unique_noise_ids, "noise_summary": merged_summary},
    )
    print(f"[持久化] 汇总噪音ID列表 -> {noise_path}")
    print(f"  共 {len(chunk_files)} 个分片，消息总数 {len(messages)}，去重后 {len(unique_noise_ids)} 个全局噪音ID")
    return 0


def cmd_prepare_1b(args: argparse.Namespace) -> int:
    upload_dir = os.path.abspath(args.upload_dir)
    messages, _ = _load_messages(upload_dir)
    params = _read_json(os.path.join(upload_dir, "00_pipeline_params.json"))["data"]
    noise_set = _load_noise_set(upload_dir)
    mode = params["mode"]
    if mode == "pending_confirmation":
        raise RuntimeError("00_pipeline_params.json 的 mode 为 pending_confirmation，请先确认切片参数")

    prompts_dir = os.path.join(upload_dir, "tmp_prompts")
    os.makedirs(prompts_dir, exist_ok=True)

    if mode == "direct":
        ranges = [(0, len(messages))]
    else:
        ranges = compute_chunk_ranges(len(messages), int(params["CHUNK_SIZE"]), int(params["OVERLAP"]))

    chunks_meta = []
    for chunk_id, (start, end) in enumerate(ranges, 1):
        raw_chunk = messages[start:end]
        clean_chunk = [m for m in raw_chunk if m.global_id not in noise_set]
        out_txt = os.path.join(prompts_dir, f"1B_chunk_{chunk_id}.txt")
        text = format_messages(
            clean_chunk,
            include_ids=True,
            include_time=True,
            compact=True,
            index_of=lambda m: m.global_id,
        )
        with open(out_txt, "w", encoding="utf-8") as f:
            f.write(text)
        chunks_meta.append({
            "chunk_id": chunk_id,
            "total_messages": len(raw_chunk),
            "noise_messages": len(raw_chunk) - len(clean_chunk),
            "clean_messages": len(clean_chunk),
            "start_global_id": clean_chunk[0].global_id if clean_chunk else 0,
            "end_global_id": clean_chunk[-1].global_id if clean_chunk else 0,
            "path": out_txt,
        })

    manifest_path = _write_json(
        os.path.join(prompts_dir, "1B_manifest.json"),
        "1B_prep",
        {"mode": mode, "total_chunks": len(chunks_meta), "chunks": chunks_meta},
        compact=True,
    )
    print(f"[阶段1B准备] mode={mode}, 分片数={len(chunks_meta)}, 全局噪音数={len(noise_set)} -> {manifest_path}")
    return 0


def cmd_merge_1b(args: argparse.Namespace) -> int:
    upload_dir = os.path.abspath(args.upload_dir)
    messages, extraction_data = _load_messages(upload_dir)
    noise_set = _load_noise_set(upload_dir)

    chunk_files = sorted(
        glob.glob(os.path.join(upload_dir, "1B_chunk_*_session.json")),
        key=extract_chunk_id,
    )
    if not chunk_files:
        raise FileNotFoundError("未找到任何 1B_chunk_*_session.json")

    all_topics: list[dict] = []
    all_ledger: list[dict] = []
    next_tid = 1

    for cf in chunk_files:
        chunk_data = _read_json(cf)
        chunk_id = chunk_data.get("chunk_id") or extract_chunk_id(cf)
        remapped, next_tid = remap_chunk_topic_ids(
            chunk_data["data"].get("topics", []),
            next_tid,
            chunk_id=chunk_id,
        )
        all_topics.extend(remapped)
        all_ledger.extend(chunk_data["data"].get("person_ledger", []))

    # person_ledger 并集去重（同人同 field 合并 source_msg_ids）
    ledger_map: dict[tuple[str, str], dict] = {}
    for entry in all_ledger:
        key = (str(entry.get("person", "")).strip(), str(entry.get("field", "")).strip())
        if key not in ledger_map:
            ledger_map[key] = dict(entry)
            ledger_map[key]["source_msg_ids"] = list(dict.fromkeys(entry.get("source_msg_ids", [])))
        else:
            exist = ledger_map[key]
            merged_ids = set(exist.get("source_msg_ids", [])) | set(entry.get("source_msg_ids", []))
            exist["source_msg_ids"] = sorted(int(x) for x in merged_ids)
            if (
                str(entry.get("value", "")).strip()
                and str(exist.get("value", "")).strip()
                and str(entry.get("value", "")).strip() != str(exist.get("value", "")).strip()
            ):
                exist.setdefault("disputed_versions", [])
                e_ids = entry.get("source_msg_ids", [])
                exist["disputed_versions"].append({
                    "value": entry.get("value", ""),
                    "source_msg_id": e_ids[0] if e_ids else None,
                    "reported_in": "stage1B_chunk_overlap",
                })
                exist["status"] = "disputed"

    # 跨分片 1A+1B 融合场景下，检查是否有相邻分片判为噪音的消息被当前分片引用
    overlap_noise_warnings: list[dict] = []
    if noise_set:
        for t in all_topics:
            key_hits = sorted({int(x) for x in t.get("key_message_ids", []) if int(x) in noise_set})
            msg_hits = sorted({int(x) for x in (t.get("msg_ids") or []) if int(x) in noise_set})
            if key_hits or msg_hits:
                overlap_noise_warnings.append({
                    "topic_id": t["topic_id"],
                    "topic_name": t.get("topic_name", ""),
                    "noise_key_message_ids": key_hits,
                    "noise_msg_ids": msg_hits,
                })
        for entry in ledger_map.values():
            src_ids = [int(x) for x in entry.get("source_msg_ids", [])]
            if src_ids and all(x in noise_set for x in src_ids):
                note_msg = "[跨片提醒] 全部 source_msg_ids 在 merge-1a 后被标记为噪音，请阶段1B-3/2.5核查"
                existing_note = (entry.get("notes") or "").strip()
                entry["notes"] = f"{existing_note} | {note_msg}" if existing_note else note_msg

    raw_tr = extraction_data.get("time_range", ["", ""])
    time_range_str = f"{raw_tr[0]} ~ {raw_tr[1]}" if isinstance(raw_tr, list) and len(raw_tr) == 2 else str(raw_tr)
    participants_count = len(extraction_data.get("participants", {})) or len({m.sender_name for m in messages if m.sender_name})

    session_meta: dict[str, Any] = {
        "total_messages": len(messages),
        "noise_messages": len(noise_set),
        "clean_messages": len(messages) - len(noise_set),
        "time_range": time_range_str,
        "total_participants": participants_count,
        "topic_count": len(all_topics),
    }
    if overlap_noise_warnings:
        session_meta["cross_chunk_noise_warnings"] = overlap_noise_warnings
        print(f"[提醒] 检测到 {len(overlap_noise_warnings)} 个话题引用了跨分片合并后的噪音 ID（已记录到 session_meta.cross_chunk_noise_warnings，阶段2会自动剔除）")

    out_path = _write_json(
        os.path.join(upload_dir, "1B_session_output.json"),
        "1B",
        {
            "session_meta": session_meta,
            "topics": all_topics,
            "person_ledger": list(ledger_map.values()),
        },
    )
    print(f"[持久化] 阶段1B汇总输出 -> {out_path}")
    print(f"  共 {len(chunk_files)} 个分片 → {len(all_topics)} 个话题, {len(ledger_map)} 条登记, {participants_count} 位参与者")
    return 0


def cmd_merge_topics(args: argparse.Namespace) -> int:
    upload_dir = os.path.abspath(args.upload_dir)
    if args.source:
        src_path = args.source if os.path.isabs(args.source) else os.path.join(upload_dir, args.source)
    else:
        reviewed = os.path.join(upload_dir, "1B_3_reviewed_topics.json")
        src_path = reviewed if os.path.exists(reviewed) else os.path.join(upload_dir, "1B_session_output.json")

    stage1b = _read_json(src_path)
    topics = stage1b["data"]["topics"]
    merged_topics, merge_summary = merge_related_topics(topics, max_ai_weight_gap=args.max_gap)
    merge_summary["source_file"] = os.path.basename(src_path)

    out_path = _write_json(
        os.path.join(upload_dir, "1_5_merged_topics.json"),
        "1.5",
        {"topics": merged_topics, "merge_summary": merge_summary},
    )
    print(f"[持久化] 合并后话题 (来源: {os.path.basename(src_path)}) -> {out_path}")
    print(f"  合并前 {merge_summary['total_topics_before']} 个话题 → 合并后 {merge_summary['total_topics_after']} 个")
    return 0


def _select_topic_messages(
    topic: dict,
    clean_messages: list[NormalizedMessage],
) -> tuple[list[NormalizedMessage], str]:
    """按优先级提取话题消息: msg_ids → msg_ranges → time_range 回退。"""
    msg_ids = topic.get("msg_ids")
    if isinstance(msg_ids, list) and msg_ids:
        target = {int(x) for x in msg_ids}
        return [m for m in clean_messages if m.global_id in target], "msg_ids"

    msg_ranges = topic.get("msg_ranges")
    if isinstance(msg_ranges, list) and msg_ranges:
        intervals = []
        for r in msg_ranges:
            if isinstance(r, (list, tuple)) and len(r) == 2:
                a, b = int(r[0]), int(r[1])
                intervals.append((min(a, b), max(a, b)))
        if intervals:
            return (
                [m for m in clean_messages if any(a <= m.global_id <= b for a, b in intervals)],
                "msg_ranges",
            )

    # 回退到 time_range（旧版话题数据没有 msg_ids / msg_ranges）
    s0, s1 = _split_time_range(topic.get("time_range", ""))
    start_dt = _parse_bound(s0, is_end=False)
    end_dt = _parse_bound(s1, is_end=True)
    if start_dt is not None or end_dt is not None:
        return (
            [m for m in clean_messages if _in_time_range(m.timestamp, m.timestamp_local, start_dt, end_dt)],
            "time_range_fallback",
        )

    return [], "empty"


def cmd_prepare_2(args: argparse.Namespace) -> int:
    upload_dir = os.path.abspath(args.upload_dir)
    messages, _ = _load_messages(upload_dir)
    noise_set = _load_noise_set(upload_dir)
    clean_messages = [m for m in messages if m.global_id not in noise_set]

    merged_topics = _read_json(os.path.join(upload_dir, "1_5_merged_topics.json"))["data"]["topics"]
    topic_by_id = {int(t["topic_id"]): t for t in merged_topics}
    ledger = _load_stage1b_ledger(upload_dir)

    prompts_dir = os.path.join(upload_dir, "tmp_prompts")
    os.makedirs(prompts_dir, exist_ok=True)
    # 清理上一次 prepare-2 生成的旧批次文件，避免调整 --batch-max-messages 后残留
    for old_batch in glob.glob(os.path.join(prompts_dir, "2_batch_*.json")):
        os.remove(old_batch)

    dispatched: list[int] = []
    skipped: list[int] = []
    items_meta: list[dict] = []

    for topic in merged_topics:
        tid = int(topic["topic_id"])
        ai_weight = topic.get("ai_weight", 0) or 0
        if ai_weight < args.low_threshold:
            skipped.append(tid)
            continue

        dispatched.append(tid)
        t_msgs, slice_mode = _select_topic_messages(topic, clean_messages)
        if slice_mode == "time_range_fallback":
            print(f"[警告] 话题 {tid} 缺少 msg_ids/msg_ranges，已回退至 time_range 切片（交错话题可能包含邻近消息）")

        parent_hint = ""
        if topic.get("relation_type") == "branch" and topic.get("related_to") is not None:
            parent = topic_by_id.get(int(topic["related_to"]))
            if parent:
                parent_hint = f"主话题「{parent.get('topic_name', '')}」（ID={parent['topic_id']}）：{parent.get('summary_hint', '')}"

        payload = {
            "topic_id": tid,
            "topic_name": topic.get("topic_name", ""),
            "time_range": topic.get("time_range", ""),
            "participant_count": len(topic.get("participants", [])),
            "ai_weight": ai_weight,
            "slice_mode": slice_mode,
            "message_count": len(t_msgs),
            "parent_topic_hint": parent_hint,
            "messages_text": format_messages(
                t_msgs,
                include_ids=True,
                include_time=True,
                compact=True,
                index_of=lambda m: m.global_id,
            ),
        }
        out_path = _write_json(
            os.path.join(prompts_dir, f"2_topic_{tid}.json"),
            "2_prep",
            payload,
            compact=True,
        )
        items_meta.append({
            "topic_id": tid,
            "topic_name": payload["topic_name"],
            "ai_weight": ai_weight,
            "slice_mode": slice_mode,
            "message_count": len(t_msgs),
            "path": out_path,
        })

    # 按总消息数自动将连续话题打包为批次（默认单子代理处理全部话题，超阈值时自动拆批）
    batch_max_messages = args.batch_max_messages
    batches_meta: list[dict] = []
    current_group: list[dict] = []
    current_msgs = 0

    def _flush_batch(group: list[dict], total_msgs: int) -> None:
        batch_id = len(batches_meta) + 1
        batch_topic_ids = [int(item["topic_id"]) for item in group]
        batch_participants: set[str] = set()
        for tid in batch_topic_ids:
            for p in topic_by_id[tid].get("participants", []):
                sp = str(p).strip()
                if sp:
                    batch_participants.add(sp)
        if args.full_ledger or not batch_participants:
            batch_ledger = ledger
        else:
            batch_ledger = [
                e for e in ledger
                if str(e.get("person", "")).strip() in batch_participants
            ]
        batch_file = _write_json(
            os.path.join(prompts_dir, f"2_batch_{batch_id}.json"),
            "2_batch_prep",
            {
                "batch_id": batch_id,
                "topic_ids": batch_topic_ids,
                "total_messages": total_msgs,
                "ledger_snapshot": batch_ledger,
                "topic_files": [item["path"] for item in group],
            },
            compact=True,
        )
        batches_meta.append({
            "batch_id": batch_id,
            "topic_ids": batch_topic_ids,
            "total_messages": total_msgs,
            "ledger_entries": len(batch_ledger),
            "path": batch_file,
        })

    for item in items_meta:
        msg_cnt = int(item["message_count"])
        if current_group and batch_max_messages > 0 and current_msgs + msg_cnt > batch_max_messages:
            _flush_batch(current_group, current_msgs)
            current_group = []
            current_msgs = 0
        current_group.append(item)
        current_msgs += msg_cnt
    if current_group:
        _flush_batch(current_group, current_msgs)

    manifest_path = _write_json(
        os.path.join(prompts_dir, "2_manifest.json"),
        "2_prep",
        {
            "low_threshold": args.low_threshold,
            "batch_max_messages": batch_max_messages,
            "total_batches": len(batches_meta),
            "dispatched_topic_ids": dispatched,
            "skipped_topic_ids": skipped,
            "batches": batches_meta,
            "topics": items_meta,
        },
        compact=True,
    )
    print(
        f"[阶段2准备] 需总结 {len(dispatched)} 个话题（拆分为 {len(batches_meta)} 批，阈值 {batch_max_messages} 条/批），"
        f"跳过 {len(skipped)} 个低权重话题 -> {manifest_path}"
    )
    return 0


def cmd_bundle_2(args: argparse.Namespace) -> int:
    upload_dir = os.path.abspath(args.upload_dir)
    topic_files = sorted(
        glob.glob(os.path.join(upload_dir, "2_topic_*_output.json")),
        key=extract_topic_id,
    )
    all_topics = [_read_json(f)["data"] for f in topic_files]
    bundle_path = _write_json(
        os.path.join(upload_dir, "2_all_topics_bundle.json"),
        "2",
        {"topics": all_topics},
    )
    print(f"[持久化] 全部话题总结汇总 -> {bundle_path}（{len(all_topics)} 个话题）")
    return 0


def cmd_merge_deltas(args: argparse.Namespace) -> int:
    upload_dir = os.path.abspath(args.upload_dir)
    ledger_v1 = _load_stage1b_ledger(upload_dir)
    topic_files = sorted(
        glob.glob(os.path.join(upload_dir, "2_topic_*_output.json")),
        key=extract_topic_id,
    )
    all_deltas = [_read_json(f)["data"].get("ledger_delta") for f in topic_files]

    ledger_v2, stats = merge_ledger_deltas(ledger_v1, all_deltas)
    out_path = _write_json(
        os.path.join(upload_dir, "2_post_ledger_v2.json"),
        "2post",
        {"ledger": ledger_v2, "merge_stats": stats},
    )
    print(f"[持久化] 登记表v2 -> {out_path}")
    print(
        f"  共 {stats['total']} 条: 未变 {stats['entries_unchanged']}, 确认 {stats['entries_confirmed']}, "
        f"新增 {stats['entries_added']}, 追加冲突 {stats['entries_add_disputed']}, "
        f"修正 {stats['entries_corrected']}, 冲突 {stats['entries_disputed']}"
    )
    if stats["unmatched_deltas"]:
        print(f"[警告] 有 {len(stats['unmatched_deltas'])} 条 delta 未匹配到登记表条目，已记录在 merge_stats.unmatched_deltas")
    return 0


def _build_evidence_contexts(
    ledger_v2: list[dict],
    messages: list[NormalizedMessage],
    window: int,
) -> list[dict]:
    """为 disputed/unverified/有修正或争议历史的登记条目抽取原文 ±window 行紧凑上下文（合并重叠区间避免重复）。"""
    if window < 0 or not messages:
        return []

    msg_by_gid = {m.global_id: m for m in messages}
    anchor_ids: set[int] = set()

    def _collect_id(val: Any) -> None:
        if val is None or isinstance(val, bool):
            return
        try:
            gid = int(val)
        except (TypeError, ValueError):
            return
        if gid in msg_by_gid:
            anchor_ids.add(gid)

    for e in ledger_v2:
        needs_ctx = (
            e.get("status") in ("disputed", "unverified")
            or bool(e.get("disputed_versions"))
            or bool(e.get("old_values"))
        )
        if not needs_ctx:
            continue
        for mid in e.get("source_msg_ids") or []:
            _collect_id(mid)
        for dv in e.get("disputed_versions") or []:
            if isinstance(dv, dict):
                _collect_id(dv.get("source_msg_id"))
                for mid in dv.get("source_msg_ids") or []:
                    _collect_id(mid)

    if not anchor_ids:
        return []

    raw_intervals = sorted((gid - window, gid + window) for gid in anchor_ids)
    merged: list[list[int]] = [[raw_intervals[0][0], raw_intervals[0][1]]]
    for a, b in raw_intervals[1:]:
        if a <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])

    snippets: list[dict] = []
    for a, b in merged:
        slice_msgs = [m for m in messages if a <= m.global_id <= b]
        if not slice_msgs:
            continue
        slice_anchors = sorted(gid for gid in anchor_ids if a <= gid <= b)
        snippets.append({
            "range": [slice_msgs[0].global_id, slice_msgs[-1].global_id],
            "anchor_msg_ids": slice_anchors,
            "text": format_messages(
                slice_msgs,
                include_ids=True,
                include_time=True,
                compact=True,
                index_of=lambda m: m.global_id,
            ),
        })
    return snippets


def cmd_prepare_25(args: argparse.Namespace) -> int:
    """为阶段 2.5 生成裁剪且紧凑的输入 JSON；若无争议且无性格观察则直接直通跳过 AI 调用。"""
    upload_dir = os.path.abspath(args.upload_dir)
    ledger_v2 = _read_json(os.path.join(upload_dir, "2_post_ledger_v2.json"))["data"].get("ledger", [])
    bundle_path = os.path.join(upload_dir, "2_all_topics_bundle.json")
    bundle_topics = _read_json(bundle_path)["data"].get("topics", []) if os.path.exists(bundle_path) else []

    projected_obs = [
        {"topic_id": t.get("topic_id"), "observations": t.get("personality_observations") or []}
        for t in bundle_topics
        if t.get("personality_observations")
    ]
    has_pending_ledger = any(
        e.get("status") in ("disputed", "unverified")
        or bool(e.get("disputed_versions"))
        or bool(e.get("old_values"))
        for e in ledger_v2
    )

    if not has_pending_ledger and not projected_obs:
        # 无需交叉验证：直接直通生成阶段 2.5 产物，省去一次 AI 调用
        cv_path = _write_json(
            os.path.join(upload_dir, "2_5_cross_validation.json"),
            "2.5",
            {
                "adjudications": [],
                "verified_consistent": [],
                "personality_audit": {
                    "consistent_traits": [],
                    "conflicting_traits": [],
                    "single_observation_traits": [],
                    "invalid_observations": [],
                },
                "discarded": [],
                "needs_human_review": [],
                "skipped_ai": True,
                "skip_reason": "无 disputed/unverified 登记条目且无性格观察记录",
            },
        )
        conf_dist = {"high": 0, "medium": 0, "low": 0, "unreliable": 0}
        for e in ledger_v2:
            lvl = e.get("context_confidence", "low")
            if lvl in conf_dist:
                conf_dist[lvl] += 1
        v3_path = _write_json(
            os.path.join(upload_dir, "2_5_ledger_v3.json"),
            "2.5",
            {
                "ledger_v3": ledger_v2,
                "ledger_v3_summary": {
                    "total_verified": len(ledger_v2),
                    "total_discarded": 0,
                    "total_needs_human_review": 0,
                    "confidence_distribution": conf_dist,
                    "skipped_ai": True,
                },
            },
        )
        print(f"[阶段2.5跳过] 无待裁决条目且无性格观察，已程序化直通 -> {cv_path}, {v3_path}")
        return 0

    extraction_path = os.path.join(upload_dir, "00_extraction_result.json")
    messages = _load_messages(upload_dir)[0] if os.path.exists(extraction_path) else []
    evidence_contexts = _build_evidence_contexts(ledger_v2, messages, args.context_window)

    prompts_dir = os.path.join(upload_dir, "tmp_prompts")
    os.makedirs(prompts_dir, exist_ok=True)
    input_path = _write_json(
        os.path.join(prompts_dir, "2_5_input.json"),
        "2.5_prep",
        {
            "ledger_v2": ledger_v2,
            "personality_observations": projected_obs,
            "evidence_contexts": evidence_contexts,
        },
        compact=True,
    )
    print(
        f"[阶段2.5准备] 需要AI交叉验证（登记 {len(ledger_v2)} 条，含性格观察话题 {len(projected_obs)} 个，"
        f"原文上下文片段 {len(evidence_contexts)} 段，窗口 ±{args.context_window} 行），"
        f"已生成精简紧凑输入 -> {input_path}"
    )
    return 0


def _topic_tier_badge(ai_weight: int | float) -> str:
    if ai_weight >= 70:
        return "★ 重点"
    if ai_weight >= 40:
        return "● 标准"
    return "- 轻量"


def _render_appendix_markdown(
    merged_topics: list[dict],
    bundle_topics: list[dict],
    *,
    chat_name: str = "",
    time_range: str = "",
    low_threshold: int = 40,
) -> str:
    """确定性渲染独立溯源附录 APPENDIX_TOPICS.md。"""
    bundle_by_id = {int(t["topic_id"]): t for t in bundle_topics if "topic_id" in t}
    ordered_topics = sorted(merged_topics, key=_topic_start_sort_key)

    title = f"# {chat_name} — 完整话题总结档案（附录）" if chat_name else "# 完整话题总结档案（附录）"
    lines: list[str] = [title, ""]
    meta_parts = []
    if time_range:
        meta_parts.append(f"**时间范围**：{time_range}")
    meta_parts.append(f"**话题总数**：{len(ordered_topics)}")
    meta_parts.append(f"**详细/标准总结**：{len(bundle_topics)}")
    lines.append(f"> {' | '.join(meta_parts)} | 主报告：[FINAL_SUMMARY.md](FINAL_SUMMARY.md)")
    lines.append("")

    if not ordered_topics:
        lines.append("（无话题数据）")
        return "\n".join(lines) + "\n"

    # 目录索引表
    lines.append("## 目录索引")
    lines.append("")
    lines.append("| 编号 | 级别 | 话题 | 时间 | 热度 | 权重 |")
    lines.append("|------|------|------|------|------|------|")
    for t in ordered_topics:
        tid = int(t["topic_id"])
        name = str(t.get("topic_name", f"话题{tid}")).replace("|", "\\|")
        tr = str(t.get("time_range", "未提及")).replace("|", "\\|")
        w = t.get("ai_weight", 0) or 0
        lines.append(f"| {tid} | {_topic_tier_badge(w)} | {name} | {tr} | {t.get('heat_score', 0)} | {w} |")
    lines.append("")

    for t in ordered_topics:
        tid = int(t["topic_id"])
        name = t.get("topic_name", f"话题{tid}")
        time_range_t = t.get("time_range", "未提及")
        ai_weight = t.get("ai_weight", 0) or 0
        participants = "、".join(t.get("participants") or []) or "未提及"

        lines.append("---")
        lines.append("")
        lines.append(f"## 话题 {tid}：{name}")
        lines.append("")
        detail = bundle_by_id.get(tid)
        if detail is None:
            reason = f"ai_weight < {low_threshold}，跳过阶段 2 独立总结" if ai_weight < low_threshold else "无阶段 2 总结产物"
            lines.append(f"- **时间**：{time_range_t} | **级别**：{_topic_tier_badge(ai_weight)} | **热度**：{t.get('heat_score', 0)} | **权重**：{ai_weight}")
            lines.append(f"- **参与者**：{participants}")
            lines.append(f"- **说明**（{reason}）：{t.get('summary_hint') or '未提及'}")
            lines.append("")
            continue

        lines.append(
            f"- **时间**：{time_range_t} | **级别**：{_topic_tier_badge(ai_weight)}（{detail.get('summary_level', 'standard')}） "
            f"| **热度**：{t.get('heat_score', 0)} | **权重**：{ai_weight}"
        )
        lines.append(f"- **参与者**：{participants}")
        lines.append("")

        lines.append("### 讨论脉络")
        lines.append("")
        lines.append(detail.get("discussion_flow") or "未提及")
        lines.append("")

        lines.append("### 各方观点")
        lines.append("")
        key_points = detail.get("key_points") or []
        if key_points:
            for kp in key_points:
                held_by = kp.get("held_by", "[发言人待确认]")
                src_ids = kp.get("source_msg_ids") or []
                id_str = ", ".join(str(x) for x in src_ids) if src_ids else "未标注"
                lines.append(f"- **{held_by}**（消息 {id_str}）：{kp.get('point', '')}")
        else:
            lines.append("- 未提及")
        lines.append("")

        lines.append("### 结论与决议")
        lines.append("")
        lines.append(detail.get("conclusion") or "未提及")
        lines.append("")

        lines.append("### 待办事项")
        lines.append("")
        action_items = detail.get("action_items") or []
        if action_items:
            for item in action_items:
                lines.append(f"- {item}")
        else:
            lines.append("- 无")
        lines.append("")

        lines.append("### 精彩发言")
        lines.append("")
        quotes = detail.get("standout_quotes") or []
        if quotes:
            for q in quotes:
                by = q.get("by", "[发言人待确认]")
                mid = q.get("source_msg_id", "未标注")
                lines.append(f"> 「{q.get('quote', '')}」—— {by}（消息 {mid}）")
        else:
            lines.append("- 无")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def cmd_render_appendix(args: argparse.Namespace) -> int:
    upload_dir = os.path.abspath(args.upload_dir)
    merged_topics = _read_json(os.path.join(upload_dir, "1_5_merged_topics.json"))["data"]["topics"]
    bundle_path = os.path.join(upload_dir, "2_all_topics_bundle.json")
    bundle_topics = _read_json(bundle_path)["data"].get("topics", []) if os.path.exists(bundle_path) else []

    chat_name = ""
    time_range = ""
    ext_path = os.path.join(upload_dir, "00_extraction_result.json")
    if os.path.exists(ext_path):
        ext_data = _read_json(ext_path).get("data", {})
        chat_name = str(ext_data.get("chat_name", "") or "")
        raw_tr = ext_data.get("time_range", [])
        if isinstance(raw_tr, list) and len(raw_tr) == 2 and any(raw_tr):
            time_range = f"{raw_tr[0]} ~ {raw_tr[1]}"

    rendered = _render_appendix_markdown(
        merged_topics,
        bundle_topics,
        chat_name=chat_name,
        time_range=time_range,
        low_threshold=args.low_threshold,
    )
    out_path = os.path.abspath(args.output) if args.output else os.path.join(upload_dir, APPENDIX_FILENAME)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(rendered)
    print(f"[持久化] 完整话题总结附录 -> {out_path}")
    return 0


def _check_json_file(path: str, required_nonempty: list[str], required_present: list[str], failed: list[str]) -> Optional[dict]:
    name = os.path.basename(path)
    if not os.path.exists(path):
        failed.append(f"{name}: 文件缺失")
        return None
    if os.path.getsize(path) == 0:
        failed.append(f"{name}: 文件为空")
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text)
    except Exception as exc:
        failed.append(f"{name}: JSON损坏或编码错误 ({exc})")
        return None

    for tok in PLACEHOLDER_TOKENS:
        if tok in text:
            failed.append(f"{name}: 残留占位符 {tok}")
            break

    def _lookup(obj, dotted: str):
        cur = obj
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return False, None
            cur = cur[part]
        return True, cur

    for field in required_present:
        ok, _ = _lookup(data, field)
        if not ok:
            failed.append(f"{name}: 缺少必需字段 {field}")

    for field in required_nonempty:
        ok, val = _lookup(data, field)
        if not ok or val in (None, "", [], {}):
            failed.append(f"{name}: 字段 {field} 缺失或为空")
    return data


def _parse_expected_ids(raw: Optional[str]) -> Optional[set[int]]:
    if raw is None or raw.strip() == "":
        return None
    return {int(x.strip()) for x in raw.split(",") if x.strip()}


def cmd_verify(args: argparse.Namespace) -> int:
    upload_dir = os.path.abspath(args.upload_dir)
    stage = args.stage
    expected_ids = _parse_expected_ids(args.expected_ids)
    failed: list[str] = []

    if stage == "0":
        txt = os.path.join(upload_dir, "00_chat_formatted.txt")
        if not os.path.exists(txt) or os.path.getsize(txt) == 0:
            failed.append("00_chat_formatted.txt: 缺失或为空")
        _check_json_file(os.path.join(upload_dir, "00_extraction_result.json"), ["data.messages"], ["data.total_messages"], failed)
        p = _check_json_file(
            os.path.join(upload_dir, "00_pipeline_params.json"),
            ["data.mode"],
            ["data.CHUNK_SIZE", "data.OVERLAP"],
            failed,
        )
        if p and p.get("data", {}).get("mode") == "pending_confirmation":
            failed.append("00_pipeline_params.json: mode 仍为 pending_confirmation，等待用户确认切片参数")

    elif stage == "1A":
        params = _read_json(os.path.join(upload_dir, "00_pipeline_params.json"))["data"]
        if params.get("mode") == "sharded":
            chunk_files = sorted(glob.glob(os.path.join(upload_dir, "1A_noise_chunk_*_msg_ids.json")), key=extract_chunk_id)
            if not chunk_files:
                failed.append("未找到任何 1A_noise_chunk_*_msg_ids.json")
            found_ids = set()
            for cf in chunk_files:
                found_ids.add(extract_chunk_id(cf))
                _check_json_file(cf, [], ["data.noise_msg_ids"], failed)
            if expected_ids is not None and found_ids != expected_ids:
                failed.append(f"1A 分片不齐: 期望 {sorted(expected_ids)}, 实际 {sorted(found_ids)}")
        else:
            _check_json_file(os.path.join(upload_dir, "1A_noise_msg_ids.json"), [], ["data.noise_msg_ids"], failed)

    elif stage == "1B":
        if expected_ids is not None:
            chunk_files = sorted(glob.glob(os.path.join(upload_dir, "1B_chunk_*_session.json")), key=extract_chunk_id)
            found_ids = {extract_chunk_id(cf) for cf in chunk_files}
            if found_ids != expected_ids:
                failed.append(f"1B 分片不齐: 期望 {sorted(expected_ids)}, 实际 {sorted(found_ids)}")
            for cf in chunk_files:
                _check_json_file(cf, ["data.topics"], ["data.person_ledger"], failed)
        _check_json_file(os.path.join(upload_dir, "1B_session_output.json"), ["data.topics"], ["data.person_ledger"], failed)

    elif stage == "1AB":
        params = _read_json(os.path.join(upload_dir, "00_pipeline_params.json"))["data"]
        if params.get("mode") == "sharded":
            manifest_path = os.path.join(upload_dir, "tmp_prompts", "1AB_manifest.json")
            if expected_ids is None and os.path.exists(manifest_path):
                expected_ids = {
                    int(c["chunk_id"])
                    for c in _read_json(manifest_path)["data"].get("chunks", [])
                }
            noise_chunks = sorted(glob.glob(os.path.join(upload_dir, "1A_noise_chunk_*_msg_ids.json")), key=extract_chunk_id)
            topic_chunks = sorted(glob.glob(os.path.join(upload_dir, "1B_chunk_*_session.json")), key=extract_chunk_id)
            found_a = {extract_chunk_id(cf) for cf in noise_chunks}
            found_b = {extract_chunk_id(cf) for cf in topic_chunks}
            if not noise_chunks:
                failed.append("未找到任何 1A_noise_chunk_*_msg_ids.json")
            if not topic_chunks:
                failed.append("未找到任何 1B_chunk_*_session.json")
            if expected_ids is not None and found_a != expected_ids:
                failed.append(f"1A 分片不齐: 期望 {sorted(expected_ids)}, 实际 {sorted(found_a)}")
            if expected_ids is not None and found_b != expected_ids:
                failed.append(f"1B 分片不齐: 期望 {sorted(expected_ids)}, 实际 {sorted(found_b)}")
            for cf in noise_chunks:
                _check_json_file(cf, [], ["data.noise_msg_ids"], failed)
            for cf in topic_chunks:
                _check_json_file(cf, ["data.topics"], ["data.person_ledger"], failed)
        _check_json_file(os.path.join(upload_dir, "1A_noise_msg_ids.json"), [], ["data.noise_msg_ids"], failed)
        _check_json_file(os.path.join(upload_dir, "1B_session_output.json"), ["data.topics"], ["data.person_ledger"], failed)

    elif stage == "1B3":
        _check_json_file(
            os.path.join(upload_dir, "1B_3_reviewed_topics.json"),
            ["data.topics"],
            ["data.person_ledger", "data.review_summary"],
            failed,
        )

    elif stage == "1.5":
        _check_json_file(
            os.path.join(upload_dir, "1_5_merged_topics.json"),
            ["data.topics"],
            ["data.merge_summary"],
            failed,
        )

    elif stage == "2":
        manifest_path = os.path.join(upload_dir, "tmp_prompts", "2_manifest.json")
        if expected_ids is None and os.path.exists(manifest_path):
            expected_ids = {int(x) for x in _read_json(manifest_path)["data"].get("dispatched_topic_ids", [])}

        topic_files = sorted(glob.glob(os.path.join(upload_dir, "2_topic_*_output.json")), key=extract_topic_id)
        found_ids = {extract_topic_id(tf) for tf in topic_files}
        for tf in topic_files:
            _check_json_file(tf, ["data.discussion_flow"], ["data.topic_id", "data.ledger_delta"], failed)

        if expected_ids is not None and found_ids != expected_ids:
            failed.append(f"阶段2话题文件不齐: 期望 {sorted(expected_ids)}, 实际 {sorted(found_ids)}")

        bundle = _check_json_file(os.path.join(upload_dir, "2_all_topics_bundle.json"), [], ["data.topics"], failed)
        if bundle is not None:
            b_topics = bundle.get("data", {}).get("topics", [])
            if expected_ids is not None and len(b_topics) != len(expected_ids):
                failed.append(f"2_all_topics_bundle.json 话题数不匹配: 期望 {len(expected_ids)}, 实际 {len(b_topics)}")
            elif expected_ids is None and len(b_topics) == 0:
                failed.append("2_all_topics_bundle.json: data.topics 为空")

    elif stage == "2post":
        _check_json_file(os.path.join(upload_dir, "2_post_ledger_v2.json"), [], ["data.ledger", "data.merge_stats"], failed)

    elif stage == "2.5":
        _check_json_file(
            os.path.join(upload_dir, "2_5_cross_validation.json"),
            [],
            ["data.adjudications", "data.personality_audit", "data.needs_human_review"],
            failed,
        )
        _check_json_file(
            os.path.join(upload_dir, "2_5_ledger_v3.json"),
            [],
            ["data.ledger_v3", "data.ledger_v3_summary"],
            failed,
        )

    elif stage == "3":
        final_path = os.path.join(upload_dir, "FINAL_SUMMARY.md")
        appendix_path = os.path.join(upload_dir, APPENDIX_FILENAME)
        if not os.path.exists(appendix_path) or os.path.getsize(appendix_path) == 0:
            failed.append(f"{APPENDIX_FILENAME}: 缺失或为空，请先执行 render-appendix")
        if not os.path.exists(final_path) or os.path.getsize(final_path) == 0:
            failed.append("FINAL_SUMMARY.md: 缺失或为空")
        else:
            with open(final_path, "r", encoding="utf-8") as f:
                text = f.read()
            if not text.lstrip().startswith("# "):
                failed.append("FINAL_SUMMARY.md: 缺少一级标题 `# ...`")
            for section_title in (
                "一、讨论总览",
                "二、待办与决议",
                "三、话题精选与概览",
                "四、群友画像",
                "五、群友信息速查",
                "六、待人工复核",
            ):
                if section_title not in text:
                    failed.append(f"FINAL_SUMMARY.md: 缺少章节「{section_title}」")
            if APPENDIX_FILENAME not in text:
                failed.append(f"FINAL_SUMMARY.md: 缺少附录链接 {APPENDIX_FILENAME}")
    else:
        raise ValueError(f"未知阶段: {stage}")

    if failed:
        print(f"❌ 阶段 {stage} 验证失败:")
        for item in failed:
            print(f"  - {item}")
        return 1

    print(f"✅ 阶段 {stage} 文件与内容验证通过")
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    upload_dir = os.path.abspath(args.upload_dir)
    patterns = [
        os.path.join(upload_dir, "1A_noise_chunk_*_msg_ids.json"),
        os.path.join(upload_dir, "1B_chunk_*_session.json"),
    ]
    removed = []
    for pat in patterns:
        for f in glob.glob(pat):
            os.remove(f)
            removed.append(os.path.basename(f))

    if args.include_prompts:
        prompts_dir = os.path.join(upload_dir, "tmp_prompts")
        if os.path.isdir(prompts_dir):
            shutil.rmtree(prompts_dir)
            removed.append("tmp_prompts/")

    print(f"[清理] 删除临时产物 {len(removed)} 项:")
    for name in removed:
        print(f"  - {name}")
    return 0


# ── CLI 入口 ───────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="qq-chat-summary 程序化流水线工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p0 = sub.add_parser("preprocess", help="阶段0: 解析并归一化聊天记录")
    p0.add_argument("--input", required=True, help="聊天记录文件路径或 JSONL 目录")
    p0.add_argument("--upload-dir", help="产物输出目录（默认输入文件同目录）")
    p0.add_argument("--chunk-spec", help='切片参数: "direct" | "1000" | "1500/150"')
    p0.add_argument("--direct-threshold", type=int, default=1000, help="自动直接模式阈值（默认1000）")
    p0.add_argument("--time-start", help="起始时间过滤")
    p0.add_argument("--time-end", help="结束时间过滤")
    p0.add_argument("--include-recalled", action="store_true", help="保留撤回消息并标 [已撤回]")
    p0.set_defaults(func=cmd_preprocess)

    p1abp = sub.add_parser("prepare-1ab", help="阶段1A+1B前: 生成供单分片子代理复用的分片文件")
    p1abp.add_argument("--upload-dir", required=True)
    p1abp.set_defaults(func=cmd_prepare_1ab)

    p1ap = sub.add_parser("prepare-1a", help="（兼容保留）阶段1A前: 生成分片消息文件")
    p1ap.add_argument("--upload-dir", required=True)
    p1ap.set_defaults(func=cmd_prepare_1a)

    p1am = sub.add_parser("merge-1a", help="阶段1A后: 汇总分片噪音ID")
    p1am.add_argument("--upload-dir", required=True)
    p1am.set_defaults(func=cmd_merge_1a)

    p1bp = sub.add_parser("prepare-1b", help="（兼容保留）阶段1B前: 剔除噪音并生成分片消息文件")
    p1bp.add_argument("--upload-dir", required=True)
    p1bp.set_defaults(func=cmd_prepare_1b)

    p1bm = sub.add_parser("merge-1b", help="阶段1B后: 汇总分片话题与登记表")
    p1bm.add_argument("--upload-dir", required=True)
    p1bm.set_defaults(func=cmd_merge_1b)

    p15 = sub.add_parser("merge-topics", help="阶段1.5: 合并 continuation 话题")
    p15.add_argument("--upload-dir", required=True)
    p15.add_argument("--source", help="源话题JSON（默认优先 1B_3_reviewed_topics.json，否则 1B_session_output.json）")
    p15.add_argument("--max-gap", type=int, default=30, help="ai_weight 最大允许差距（默认30）")
    p15.set_defaults(func=cmd_merge_topics)

    p2p = sub.add_parser("prepare-2", help="阶段2前: 切分各话题消息并按总消息数自动打包为批次")
    p2p.add_argument("--upload-dir", required=True)
    p2p.add_argument("--low-threshold", type=int, default=40, help="跳过阶段2的 ai_weight 阈值（默认40）")
    p2p.add_argument("--batch-max-messages", type=int, default=2000, help="单批最大总消息数（默认2000；0 表示强制单代理不拆批）")
    p2p.add_argument("--full-ledger", action="store_true", help="传入全量登记表而非按参与者裁剪")
    p2p.set_defaults(func=cmd_prepare_2)

    p2b = sub.add_parser("bundle-2", help="阶段2后: 按整数 topic_id 汇总话题总结")
    p2b.add_argument("--upload-dir", required=True)
    p2b.set_defaults(func=cmd_bundle_2)

    p2d = sub.add_parser("merge-deltas", help="阶段2后: 合并 ledger_delta")
    p2d.add_argument("--upload-dir", required=True)
    p2d.set_defaults(func=cmd_merge_deltas)

    p25p = sub.add_parser("prepare-25", help="阶段2.5前: 裁剪紧凑输入 JSON 并附带争议条目原文上下文，空/无争议时直通跳过 AI")
    p25p.add_argument("--upload-dir", required=True)
    p25p.add_argument("--context-window", type=int, default=2, help="争议/未验证条目源消息前后保留的行数（默认2，即 ±2 行）")
    p25p.set_defaults(func=cmd_prepare_25)

    p3a = sub.add_parser("render-appendix", help="阶段3: 确定性生成独立溯源附录 APPENDIX_TOPICS.md")
    p3a.add_argument("--upload-dir", required=True)
    p3a.add_argument("--low-threshold", type=int, default=40)
    p3a.add_argument("--output", help=f"输出 Markdown 文件路径（默认 <upload_dir>/{APPENDIX_FILENAME}）")
    p3a.set_defaults(func=cmd_render_appendix)

    pv = sub.add_parser("verify", help="阶段完成门槛校验")
    pv.add_argument("--upload-dir", required=True)
    pv.add_argument("--stage", required=True, choices=["0", "1A", "1B", "1AB", "1B3", "1.5", "2", "2post", "2.5", "3"])
    pv.add_argument("--expected-ids", help="逗号分隔的期望分片/话题编号，如 1,2,3")
    pv.set_defaults(func=cmd_verify)

    pc = sub.add_parser("cleanup", help="阶段3后: 清理分片临时文件")
    pc.add_argument("--upload-dir", required=True)
    pc.add_argument("--include-prompts", action="store_true", help="同时删除 tmp_prompts/ 目录")
    pc.set_defaults(func=cmd_cleanup)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
