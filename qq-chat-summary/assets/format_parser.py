"""
QQChatExporter 多格式适配器 — 阶段0

自动检测并归一化 QQChatExporter 的5种导出格式：
  1. JSON 单体 (.json)
  2. JSONL 分片 (目录: manifest.json + chunks/*.jsonl) 或单文件 (.jsonl)
  3. TXT 纯文本 (.txt)
  4. XLSX 表格 (.xlsx，需要可选依赖 openpyxl)
  5. HTML 分片 (.zip 或独立 .html)

用法:
    from format_parser import detect_and_parse, format_messages, format_messages_compact

    result = detect_and_parse("path/to/export.json")
    text = format_messages(result.messages, index_of=lambda m: m.global_id)
"""

import json
import os
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Optional


@dataclass
class NormalizedMessage:
    msg_id: str = ""
    global_id: int = 0              # 过滤排序后分配的全局连续编号（1..N）
    timestamp: str = ""             # ISO 8601 或原始时间字符串
    timestamp_local: str = ""       # YYYY-MM-DD HH:mm:ss（保留原消息时区偏移）
    sender_uid: str = ""
    sender_uin: str = ""
    sender_name: str = ""
    content_text: str = ""
    content_type: str = "text"
    is_recalled: bool = False
    is_system: bool = False
    mentions: list[str] = field(default_factory=list)
    reply_to: Optional[str] = None
    resources: list[dict] = field(default_factory=list)


@dataclass
class ExtractionResult:
    messages: list[NormalizedMessage]
    chat_name: str
    chat_type: str
    total_messages: int
    time_range: tuple[str, str]
    participants: dict[str, str]
    source_format: str
    parse_warnings: list[str] = field(default_factory=list)
    recalled_count: int = 0


class UnsupportedFormatError(Exception):
    pass


# ── utils ──────────────────────────────────────────────

_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_MIN_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}$")
_DATE_SEC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}$")


def _parse_datetime(raw: str) -> Optional[datetime]:
    """解析常见时间字符串（ISO 8601 或本地裸时间）。"""
    s = (raw or "").strip()
    if not s:
        return None
    normalized = s.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y/%m/%d",
    ):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _parse_bound(bound: Optional[str], *, is_end: bool) -> Optional[datetime]:
    """解析时间过滤边界。仅日期的 time_end 自动补齐到 23:59:59.999999。"""
    if not bound:
        return None
    s = bound.strip()
    if not s:
        return None
    dt = _parse_datetime(s)
    if dt is None:
        return None
    if _DATE_ONLY_RE.match(s):
        if is_end:
            return dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        return dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if _DATE_MIN_RE.match(s):
        if is_end:
            return dt.replace(second=59, microsecond=999999)
        return dt.replace(second=0, microsecond=0)
    if _DATE_SEC_RE.match(s) and is_end:
        return dt.replace(microsecond=999999)
    return dt


def _compare_datetimes(a: datetime, b: datetime) -> int:
    """比较两个 datetime（兼容 aware/naive 混用）。"""
    if a.tzinfo is not None and b.tzinfo is None:
        b = b.replace(tzinfo=a.tzinfo)
    elif a.tzinfo is None and b.tzinfo is not None:
        a = a.replace(tzinfo=b.tzinfo)
    if a < b:
        return -1
    if a > b:
        return 1
    return 0


def _in_time_range(
    raw_time: str,
    local_time: str,
    start_dt: Optional[datetime],
    end_dt: Optional[datetime],
) -> bool:
    if start_dt is None and end_dt is None:
        return True
    msg_dt = _parse_datetime(raw_time) or _parse_datetime(local_time)
    if msg_dt is None:
        return True
    if start_dt is not None and _compare_datetimes(msg_dt, start_dt) < 0:
        return False
    if end_dt is not None and _compare_datetimes(msg_dt, end_dt) > 0:
        return False
    return True


def _ms_to_local(ts_ms: int) -> str:
    dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _ms_to_iso(ts_ms: int) -> str:
    dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    return dt.isoformat()


def _iso_to_local(iso_str: str) -> str:
    """时间字符串 → YYYY-MM-DD HH:mm:ss。

    保留原消息自带的时区偏移（不随运行机器的本地时区漂移）；
    无时区的裸时间（如 XLSX 导出）原样规范化返回。
    """
    s = (iso_str or "").strip()
    if not s:
        return ""
    dt = _parse_datetime(s)
    if dt is None:
        return s
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _local_to_ms(local_str: str, *, is_end: bool = False) -> int:
    dt = _parse_bound(local_str, is_end=is_end)
    if dt is None:
        return 0
    return int(dt.timestamp() * 1000)


def _message_sort_key(msg: NormalizedMessage, orig_idx: int) -> tuple:
    """按精确时间戳（含毫秒）排序，相同时间保留原顺序，无法解析的排在末尾。"""
    dt = _parse_datetime(msg.timestamp) or _parse_datetime(msg.timestamp_local)
    if dt is None:
        return (1, 0.0, orig_idx)
    if dt.tzinfo is not None:
        return (0, dt.timestamp(), orig_idx)
    # 裸时间按本地时区换算 epoch，确保同文件内顺序一致
    return (0, dt.timestamp(), orig_idx)


def _is_truthy(val) -> bool:
    if val is None or isinstance(val, bool):
        return bool(val)
    return str(val).strip().lower() in ("是", "true", "1", "yes")


def _strip_badges(name: str) -> str:
    return re.sub(r"\[.*?\]\s*", "", name or "").strip()


def _build_reply_text(sender_name: str, content: str) -> Optional[str]:
    if not content:
        return None
    return f"{sender_name}: {content}" if sender_name else content


def _register_participant(participants: dict[str, str], uid: str, name: str) -> None:
    key = uid or name
    if key and key not in participants:
        participants[key] = name or key


def _finalize_result(
    messages: list[NormalizedMessage],
    *,
    chat_name: str,
    chat_type: str,
    participants: dict[str, str],
    source_format: str,
    parse_warnings: Optional[list[str]] = None,
    recalled_count: int = 0,
    sort_messages: bool = False,
) -> ExtractionResult:
    """可选排序并分配全局连续编号 global_id（1..N）。"""
    if sort_messages:
        indexed = list(enumerate(messages))
        indexed.sort(key=lambda pair: _message_sort_key(pair[1], pair[0]))
        messages = [m for _, m in indexed]

    for idx, msg in enumerate(messages, 1):
        msg.global_id = idx

    t0 = messages[0].timestamp_local if messages else ""
    t1 = messages[-1].timestamp_local if messages else ""

    return ExtractionResult(
        messages=messages,
        chat_name=chat_name,
        chat_type=chat_type,
        total_messages=len(messages),
        time_range=(t0, t1),
        participants=participants,
        source_format=source_format,
        parse_warnings=parse_warnings or [],
        recalled_count=recalled_count,
    )


def _should_keep_message(
    msg: NormalizedMessage,
    *,
    include_recalled: bool,
    start_dt: Optional[datetime],
    end_dt: Optional[datetime],
) -> tuple[bool, bool]:
    """返回 (是否保留, 是否计入撤回统计)。"""
    if not _in_time_range(msg.timestamp, msg.timestamp_local, start_dt, end_dt):
        return False, False
    if msg.is_recalled:
        return include_recalled, True
    return True, False


# ── shared: message dict -> NormalizedMessage ──────────

def _convert_json_message(
    msg: dict,
    participants: dict,
    *,
    start_dt: Optional[datetime] = None,
    end_dt: Optional[datetime] = None,
    include_recalled: bool = False,
    recalled_tracker: Optional[list[int]] = None,
) -> Optional[NormalizedMessage]:
    """JSON系列格式（monolithic / jsonl）共用消息转换。"""
    if msg.get("system", False):
        return None

    sender = msg.get("sender", {}) or {}
    content = msg.get("content", {}) or {}
    sender_name = _strip_badges(sender.get("name") or sender.get("nickname", ""))

    iso_time = str(msg.get("time", "") or "")
    local_time = _iso_to_local(iso_time) if iso_time else ""
    is_recalled = _is_truthy(msg.get("recalled", False))

    if not _in_time_range(iso_time, local_time, start_dt, end_dt):
        return None

    if is_recalled:
        if recalled_tracker is not None:
            recalled_tracker[0] += 1
        if not include_recalled:
            return None

    uid = str(sender.get("uid", "") or "")
    uin = str(sender.get("uin", "") or "")
    _register_participant(participants, uid, sender_name)

    text = str(content.get("text", "") or "")
    mentions = [
        m.get("name", "") for m in content.get("mentions", []) if isinstance(m, dict) and m.get("name")
    ]

    reply_to = None
    for el in content.get("elements", []):
        if isinstance(el, dict) and el.get("type") == "reply":
            reply_to = _build_reply_text(
                str(el.get("senderName", "") or ""), str(el.get("content", "") or "")
            )
            break

    resources_normalized = [
        {
            "type": str(r.get("type", "") or ""),
            "filename": str(r.get("filename", "") or ""),
            "url": str(r.get("url", "") or ""),
        }
        for r in content.get("resources", [])
        if isinstance(r, dict)
    ]

    return NormalizedMessage(
        msg_id=str(msg.get("id", "")),
        timestamp=iso_time,
        timestamp_local=local_time,
        sender_uid=uid,
        sender_uin=uin,
        sender_name=sender_name,
        content_text=text,
        content_type=str(msg.get("type", "text") or "text"),
        is_recalled=is_recalled,
        is_system=False,
        mentions=mentions,
        reply_to=reply_to,
        resources=resources_normalized,
    )


def _convert_html_message(
    msg: dict,
    participants: dict,
    *,
    start_dt: Optional[datetime] = None,
    end_dt: Optional[datetime] = None,
    include_recalled: bool = False,
    recalled_tracker: Optional[list[int]] = None,
) -> Optional[NormalizedMessage]:
    """HTML分片格式消息转换（扁平化schema）。"""
    if msg.get("system", False):
        return None

    uid = str(msg.get("uid", "") or "")
    sender_name = _strip_badges(str(msg.get("name", "") or ""))

    ts_ms = msg.get("ts", 0) or 0
    raw_date = str(msg.get("date", "") or "").strip()
    iso_time = _ms_to_iso(ts_ms)
    if raw_date and ":" in raw_date:
        local_time = _iso_to_local(raw_date)
    else:
        local_time = _ms_to_local(ts_ms)

    is_recalled = _is_truthy(msg.get("recalled", False))

    if not _in_time_range(raw_date if (raw_date and ":" in raw_date) else iso_time, local_time, start_dt, end_dt):
        return None

    if is_recalled:
        if recalled_tracker is not None:
            recalled_tracker[0] += 1
        if not include_recalled:
            return None

    _register_participant(participants, uid, sender_name)

    return NormalizedMessage(
        msg_id=str(msg.get("id", "")),
        timestamp=iso_time,
        timestamp_local=local_time,
        sender_uid=uid,
        sender_uin="",
        sender_name=sender_name,
        content_text=str(msg.get("text", "") or ""),
        content_type="text",
        is_recalled=is_recalled,
    )


# ── format detection ───────────────────────────────────

def detect_and_parse(
    path: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
    include_recalled: bool = False,
) -> ExtractionResult:
    """自动检测格式并解析。"""
    if os.path.isdir(path):
        return parse_jsonl_chunked(
            path,
            time_start=time_start,
            time_end=time_end,
            include_recalled=include_recalled,
        )

    ext = os.path.splitext(path)[1].lower()

    if ext == ".json":
        return parse_json_monolithic(
            path,
            time_start=time_start,
            time_end=time_end,
            include_recalled=include_recalled,
        )
    elif ext == ".jsonl":
        return parse_jsonl_single(
            path,
            time_start=time_start,
            time_end=time_end,
            include_recalled=include_recalled,
        )
    elif ext == ".txt":
        return parse_txt_format(
            path,
            time_start=time_start,
            time_end=time_end,
            include_recalled=include_recalled,
        )
    elif ext == ".xlsx":
        return parse_xlsx_format(
            path,
            time_start=time_start,
            time_end=time_end,
            include_recalled=include_recalled,
        )
    elif ext in (".zip", ".html", ".htm"):
        return parse_html_chunked(
            path,
            time_start=time_start,
            time_end=time_end,
            include_recalled=include_recalled,
        )
    else:
        raise UnsupportedFormatError(f"不支持的格式: {ext}")


# ── 1. JSON 单体 ────────────────────────────────────────

def parse_json_monolithic(
    filepath: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
    include_recalled: bool = False,
) -> ExtractionResult:
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)

    chat_info = data.get("chatInfo", {}) or {}
    messages: list[NormalizedMessage] = []
    participants: dict[str, str] = {}
    recalled_tracker = [0]
    start_dt = _parse_bound(time_start, is_end=False)
    end_dt = _parse_bound(time_end, is_end=True)

    for msg in data.get("messages", []):
        result = _convert_json_message(
            msg,
            participants,
            start_dt=start_dt,
            end_dt=end_dt,
            include_recalled=include_recalled,
            recalled_tracker=recalled_tracker,
        )
        if result is not None:
            messages.append(result)

    return _finalize_result(
        messages,
        chat_name=chat_info.get("name", ""),
        chat_type=chat_info.get("type", "group"),
        participants=participants,
        source_format="json_monolithic",
        recalled_count=recalled_tracker[0],
        sort_messages=False,
    )


# ── 2. JSONL 分片系列 ───────────────────────────────────

def parse_jsonl_chunked(
    dirpath: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
    include_recalled: bool = False,
) -> ExtractionResult:
    manifest_path = os.path.join(dirpath, "manifest.json")
    if not os.path.exists(manifest_path):
        raise UnsupportedFormatError("目录中未找到 manifest.json")

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    chat_info = manifest.get("chatInfo", {}) or {}
    chunks_info = (manifest.get("chunked", {}) or {}).get("chunks", [])

    all_messages: list[NormalizedMessage] = []
    participants: dict[str, str] = {}
    parse_warnings: list[str] = []
    recalled_tracker = [0]
    start_dt = _parse_bound(time_start, is_end=False)
    end_dt = _parse_bound(time_end, is_end=True)
    start_ms = _local_to_ms(time_start, is_end=False) if time_start else None
    end_ms = _local_to_ms(time_end, is_end=True) if time_end else None

    for chunk_info in chunks_info:
        chunk_start = chunk_info.get("startTsMs")
        chunk_end = chunk_info.get("endTsMs")
        if end_ms is not None and chunk_start is not None and chunk_start > end_ms:
            continue
        if start_ms is not None and chunk_end is not None and chunk_end < start_ms:
            continue

        chunk_path = os.path.join(dirpath, chunk_info.get("relativePath", ""))
        if not os.path.exists(chunk_path):
            parse_warnings.append(f"分片文件不存在: {chunk_path}")
            continue

        with open(chunk_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    parse_warnings.append(f"JSONL解析错误: {line[:80]}...")
                    continue
                result = _convert_json_message(
                    msg,
                    participants,
                    start_dt=start_dt,
                    end_dt=end_dt,
                    include_recalled=include_recalled,
                    recalled_tracker=recalled_tracker,
                )
                if result is not None:
                    all_messages.append(result)

    return _finalize_result(
        all_messages,
        chat_name=chat_info.get("name", ""),
        chat_type=chat_info.get("type", "group"),
        participants=participants,
        source_format="jsonl_chunked",
        parse_warnings=parse_warnings,
        recalled_count=recalled_tracker[0],
        sort_messages=True,
    )


def parse_jsonl_single(
    filepath: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
    include_recalled: bool = False,
) -> ExtractionResult:
    all_messages: list[NormalizedMessage] = []
    participants: dict[str, str] = {}
    parse_warnings: list[str] = []
    recalled_tracker = [0]
    start_dt = _parse_bound(time_start, is_end=False)
    end_dt = _parse_bound(time_end, is_end=True)

    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                parse_warnings.append(f"JSONL解析错误: {line[:80]}...")
                continue
            result = _convert_json_message(
                msg,
                participants,
                start_dt=start_dt,
                end_dt=end_dt,
                include_recalled=include_recalled,
                recalled_tracker=recalled_tracker,
            )
            if result is not None:
                all_messages.append(result)

    return _finalize_result(
        all_messages,
        chat_name="",
        chat_type="group",
        participants=participants,
        source_format="jsonl_single",
        parse_warnings=parse_warnings,
        recalled_count=recalled_tracker[0],
        sort_messages=True,
    )


# ── 3. TXT 纯文本 ────────────────────────────────────────

_TXT_SPEAKER_RE = re.compile(r"^[^\s].{0,50}:$")
_TXT_TIME_RE = re.compile(r"^时间:\s*(.+)$")
_TXT_CONTENT_RE = re.compile(r"^内容:\s*(.*)")
_TXT_REPLY_RE = re.compile(r"^回复:\s*(.{14})\s+(.+?)\s*[-–—]\s*(.*)")
_TXT_MENTION_RE = re.compile(r"^提及:\s*(.*)")
_TXT_RECALLED_RE = re.compile(r"^已撤回:\s*(.*)")

_TXT_TYPE_MAP = [
    ("[回复消息]", "reply"),
    ("[图片", "image"),
    ("[JSON消息]", "json"),
    ("[文件:", "file"),
    ("[内联键盘]", "json"),
    ("[Markdown消息]", "json"),
]


def _next_nonempty_line(lines: list[str], idx: int) -> Optional[str]:
    for j in range(idx + 1, len(lines)):
        s = lines[j].strip()
        if s:
            return s
    return None


def _is_txt_speaker_header(lines: list[str], idx: int) -> bool:
    """只有当前行形如 `昵称:` 且下一非空行以 `时间:` 开头时，才视为新消息头。"""
    stripped = lines[idx].strip()
    if not stripped or not _TXT_SPEAKER_RE.match(stripped):
        return False
    if stripped.startswith(("时间:", "内容:", "回复:", "提及:", "已撤回:", "附件:", "资源:")):
        return False
    nxt = _next_nonempty_line(lines, idx)
    return nxt is not None and nxt.startswith("时间:")


def parse_txt_format(
    filepath: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
    include_recalled: bool = False,
) -> ExtractionResult:
    with open(filepath, "r", encoding="utf-8") as f:
        lines = [ln.rstrip("\r\n") for ln in f]

    block_starts: list[tuple[str, int]] = []
    for i in range(len(lines)):
        if _is_txt_speaker_header(lines, i):
            block_starts.append((lines[i].strip()[:-1], i))

    messages: list[NormalizedMessage] = []
    participants: dict[str, str] = {}
    recalled_count = 0
    start_dt = _parse_bound(time_start, is_end=False)
    end_dt = _parse_bound(time_end, is_end=True)

    for b_idx, (speaker, start) in enumerate(block_starts):
        end = block_starts[b_idx + 1][1] if b_idx + 1 < len(block_starts) else len(lines)
        ts = ""
        content_lines: list[str] = []
        in_content = False
        reply_to = None
        mentioned: list[str] = []
        resources: list[dict] = []
        is_recalled = False

        for j in range(start + 1, end):
            raw_line = lines[j]
            line = raw_line.strip()
            if not line:
                if in_content:
                    content_lines.append("")
                continue

            tm = _TXT_TIME_RE.match(line)
            if tm and not ts:
                ts = tm.group(1).strip()
                continue

            rm = _TXT_REPLY_RE.match(line)
            if rm and not in_content:
                reply_to = _build_reply_text(rm.group(2).strip(), rm.group(3).strip())
                continue

            mm = _TXT_MENTION_RE.match(line)
            if mm and not in_content:
                mentioned = [n.strip() for n in mm.group(1).split(",") if n.strip()]
                continue

            rcm = _TXT_RECALLED_RE.match(line)
            if rcm and not in_content:
                is_recalled = _is_truthy(rcm.group(1))
                continue

            if raw_line.startswith("  - "):
                in_content = False
                parts = raw_line[4:].split(": ", 1)
                if len(parts) == 2:
                    resources.append({"type": parts[0].strip(), "filename": parts[1].strip(), "url": ""})
                continue

            cm = _TXT_CONTENT_RE.match(line)
            if cm and not in_content:
                in_content = True
                content_lines.append(cm.group(1))
                continue

            if in_content:
                content_lines.append(raw_line)

        # 去掉末尾多余空行
        while content_lines and content_lines[-1] == "":
            content_lines.pop()
        content = "\n".join(content_lines)

        msg_type = "text"
        text = content
        if content.strip() == "[已撤回]":
            is_recalled = True
        else:
            for prefix, ptype in _TXT_TYPE_MAP:
                if content.startswith(prefix):
                    msg_type = ptype
                    if ptype == "reply":
                        text = content[len(prefix):].strip()
                    elif ptype == "image":
                        close_idx = content.find("]")
                        text = content[close_idx + 1:].strip() if close_idx != -1 else ""
                    else:
                        text = content
                    break

        local_time = _iso_to_local(ts) if ts else ""
        msg = NormalizedMessage(
            msg_id="",
            timestamp=ts,
            timestamp_local=local_time,
            sender_uid="",
            sender_uin="",
            sender_name=_strip_badges(speaker),
            content_text=text,
            content_type=msg_type,
            is_recalled=is_recalled,
            mentions=mentioned,
            reply_to=reply_to,
            resources=resources,
        )

        keep, is_rec = _should_keep_message(
            msg, include_recalled=include_recalled, start_dt=start_dt, end_dt=end_dt
        )
        if is_rec:
            recalled_count += 1
        if not keep:
            continue

        _register_participant(participants, "", msg.sender_name)
        messages.append(msg)

    return _finalize_result(
        messages,
        chat_name="",
        chat_type="group",
        participants=participants,
        source_format="txt",
        recalled_count=recalled_count,
        sort_messages=False,
    )


# ── 4. XLSX 表格 ─────────────────────────────────────────

def parse_xlsx_format(
    filepath: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
    include_recalled: bool = False,
) -> ExtractionResult:
    try:
        import openpyxl
    except ImportError:
        raise ImportError("解析XLSX需要安装 openpyxl: pip install openpyxl")

    wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
    parse_warnings: list[str] = []

    sender_map: dict[str, tuple[str, str]] = {}
    if "发送者统计" in wb.sheetnames:
        ws_s = wb["发送者统计"]
        for row in ws_s.iter_rows(min_row=2, values_only=True):
            if not row:
                continue
            name = row[1] if len(row) > 1 else None
            uin = row[2] if len(row) > 2 else None
            uid = row[3] if len(row) > 3 else None
            if uin is not None:
                sender_map[str(uin)] = (str(uid or ""), str(name or ""))

    if "聊天记录" not in wb.sheetnames:
        wb.close()
        raise UnsupportedFormatError("XLSX中未找到 '聊天记录' sheet")

    ws = wb["聊天记录"]
    messages: list[NormalizedMessage] = []
    participants: dict[str, str] = {}
    recalled_count = 0
    start_dt = _parse_bound(time_start, is_end=False)
    end_dt = _parse_bound(time_end, is_end=True)

    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or len(row) < 6:
            continue
        seq, time_val, sender_name, uin = row[0], row[1], row[2], row[3]
        msg_type = row[4] if len(row) > 4 else None
        content = row[5] if len(row) > 5 else None
        recalled = row[6] if len(row) > 6 else None

        is_recalled = _is_truthy(recalled)
        uin_str = str(uin) if uin is not None else ""
        uid, _ = sender_map.get(uin_str, ("", str(sender_name or "")))
        sender_display = _strip_badges(str(sender_name or ""))

        if isinstance(time_val, datetime):
            time_str = time_val.strftime("%Y-%m-%d %H:%M:%S")
        else:
            time_str = str(time_val) if time_val else ""
        local_time = _iso_to_local(time_str) if time_str else ""

        msg = NormalizedMessage(
            msg_id=str(seq) if seq is not None else "",
            timestamp=time_str,
            timestamp_local=local_time,
            sender_uid=uid or "",
            sender_uin=uin_str,
            sender_name=sender_display,
            content_text=str(content) if content is not None else "",
            content_type=str(msg_type or "text"),
            is_recalled=is_recalled,
        )

        keep, is_rec = _should_keep_message(
            msg, include_recalled=include_recalled, start_dt=start_dt, end_dt=end_dt
        )
        if is_rec:
            recalled_count += 1
        if not keep:
            continue

        _register_participant(participants, uid or uin_str, sender_display)
        messages.append(msg)

    wb.close()

    return _finalize_result(
        messages,
        chat_name="",
        chat_type="group",
        participants=participants,
        source_format="xlsx",
        parse_warnings=parse_warnings,
        recalled_count=recalled_count,
        sort_messages=False,
    )


# ── 5. HTML 分片 (ZIP 或独立 HTML) ─────────────────────────

_HTML_MESSAGES_KEY_RE = re.compile(r'messages\s*:\s*\[')


def _find_html_message_array_starts(html_content: str) -> list[int]:
    """定位 HTML 中消息数组的 `[` 位置，优先限定在 __QCE_CHUNK__ 调用内。"""
    starts: list[int] = []
    qce_pos = html_content.find("__QCE_CHUNK__")
    if qce_pos != -1:
        cursor = 0
        while True:
            call_pos = html_content.find("__QCE_CHUNK__(", cursor)
            if call_pos == -1:
                break
            m = _HTML_MESSAGES_KEY_RE.search(html_content, call_pos, call_pos + 256)
            if m:
                starts.append(m.end() - 1)
                cursor = m.end()
            else:
                cursor = call_pos + len("__QCE_CHUNK__(")
    if not starts:
        for m in _HTML_MESSAGES_KEY_RE.finditer(html_content):
            starts.append(m.end() - 1)
    return starts


def parse_html_chunked(
    filepath: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
    include_recalled: bool = False,
) -> ExtractionResult:
    """解析 ZIP 内的 HTML 分片格式或独立 HTML 文件。"""
    ext = os.path.splitext(filepath)[1].lower()
    if ext in (".html", ".htm"):
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            html_content = f.read()
    else:
        with zipfile.ZipFile(filepath, "r") as zf:
            html_files = [
                n for n in zf.namelist()
                if n.endswith(".html") and "/" not in n
            ]
            if not html_files:
                html_files = [n for n in zf.namelist() if n.endswith(".html")]
            if not html_files:
                raise UnsupportedFormatError("ZIP中未找到HTML文件")
            html_content = zf.read(html_files[0]).decode("utf-8", errors="replace")

    chat_name = ""
    meta_match = re.search(r"<!--\s*QCE_METADATA:\s*({.*?})\s*-->", html_content)
    if meta_match:
        try:
            chat_name = json.loads(meta_match.group(1)).get("chatName", "")
        except json.JSONDecodeError:
            pass

    all_messages: list[NormalizedMessage] = []
    participants: dict[str, str] = {}
    parse_warnings: list[str] = []
    recalled_tracker = [0]
    start_dt = _parse_bound(time_start, is_end=False)
    end_dt = _parse_bound(time_end, is_end=True)

    last_consumed = -1
    for bracket_start in _find_html_message_array_starts(html_content):
        if bracket_start < last_consumed:
            continue

        depth = 0
        pos = bracket_start
        in_string = False
        escape_next = False
        closed = False

        while pos < len(html_content):
            c = html_content[pos]
            if escape_next:
                escape_next = False
                pos += 1
                continue
            if c == "\\":
                escape_next = True
                pos += 1
                continue
            if c == '"':
                in_string = not in_string
                pos += 1
                continue
            if in_string:
                pos += 1
                continue
            if c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0:
                    closed = True
                    try:
                        maybe_messages = json.loads(html_content[bracket_start:pos + 1])
                    except json.JSONDecodeError:
                        parse_warnings.append(
                            f"HTML分片JSON解析错误 @ {bracket_start}（已跳过非消息数组）"
                        )
                        last_consumed = pos + 1
                        break

                    if (
                        isinstance(maybe_messages, list)
                        and maybe_messages
                        and isinstance(maybe_messages[0], dict)
                        and {"id", "ts", "uid"} <= maybe_messages[0].keys()
                    ):
                        for msg in maybe_messages:
                            result = _convert_html_message(
                                msg,
                                participants,
                                start_dt=start_dt,
                                end_dt=end_dt,
                                include_recalled=include_recalled,
                                recalled_tracker=recalled_tracker,
                            )
                            if result is not None:
                                all_messages.append(result)
                    last_consumed = pos + 1
                    break
            pos += 1

        if not closed:
            parse_warnings.append(
                f"HTML分片数组未闭合 @ {bracket_start}（已跳过该数组）"
            )
            last_consumed = bracket_start + 1

    return _finalize_result(
        all_messages,
        chat_name=chat_name,
        chat_type="group",
        participants=participants,
        source_format="html_chunked",
        parse_warnings=parse_warnings,
        recalled_count=recalled_tracker[0],
        sort_messages=True,
    )


# ── formatting ───────────────────────────────────────────

_CHAR_REPEAT_RE = re.compile(r"(\S)\1{9,}")
_COMPACT_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})(?::\d{2})?$")


def _collapse_repeated_text(text: str) -> str:
    """折叠单条消息内的刷屏重复字符（≥10连发）与重复行（≥4连行）。"""
    if not text:
        return text
    collapsed_chars = _CHAR_REPEAT_RE.sub(
        lambda m: f"{m.group(1) * 4}[×{len(m.group(0))}]",
        text,
    )
    if "\n" not in collapsed_chars:
        return collapsed_chars

    raw_lines = collapsed_chars.split("\n")
    out: list[str] = []
    i = 0
    while i < len(raw_lines):
        line = raw_lines[i]
        j = i + 1
        while j < len(raw_lines) and raw_lines[j] == line:
            j += 1
        count = j - i
        if line.strip() and count >= 4:
            out.append(line)
            out.append(line)
            out.append(f"[同上行重复×{count}]")
        else:
            out.extend(raw_lines[i:j])
        i = j
    return "\n".join(out)


def _format_reply_snippet(reply_to: str, max_len: int = 50) -> str:
    flat = re.sub(r"\s+", " ", reply_to).strip()
    if len(flat) > max_len:
        flat = flat[:max_len].rstrip() + "..."
    return flat


def _format_resource_tags(resources: list[dict], content_text: str) -> str:
    tags = []
    for r in resources:
        rtype = (r.get("type") or "资源").strip()
        filename = (r.get("filename") or "").strip()
        tag = f"[{rtype}: {filename}]" if filename else f"[{rtype}]"
        if tag not in content_text:
            tags.append(tag)
    return " ".join(tags)


def format_messages(
    messages: list[NormalizedMessage],
    *,
    include_ids: bool = True,
    include_time: bool = True,
    include_reply: bool = True,
    include_mentions: bool = True,
    include_resources: bool = True,
    include_recalled_tag: bool = True,
    compact: bool = False,
    collapse_repeats: bool = False,
    reply_max_len: int = 50,
    start_idx: int = 1,
    index_of: Optional[Callable[[NormalizedMessage], int]] = None,
) -> str:
    """将归一化消息列表格式化为供AI读取的文本。

    - start_idx: 线性枚举时的起始编号（默认1）。
    - index_of: 可选回调 `index_of(msg) -> int`，返回每条消息的显示编号。
      剔除噪音/切片场景推荐传入 `lambda m: m.global_id`，保留跳号不重排。
      提供 index_of 时忽略 start_idx。
    - compact: 为 True 时启用省 token 模式（日期头 `=== YYYY-MM-DD ===`、
      仅在分钟变化时输出 `[HH:MM]`、连续编号同发言人折叠为 `↳`、并默认折叠刷屏重复）。
    """
    do_collapse = collapse_repeats or compact
    lines: list[str] = []
    last_date: Optional[str] = None
    last_hm: Optional[str] = None
    last_speaker: Optional[str] = None
    last_display_idx: Optional[int] = None

    for idx, msg in enumerate(messages, start_idx):
        display_idx = index_of(msg) if index_of is not None else idx
        ts = msg.timestamp_local or msg.timestamp or ""
        speaker = msg.sender_name or "未知"
        content = msg.content_text or ""
        if do_collapse:
            content = _collapse_repeated_text(content)

        prefix = f"{display_idx}. " if include_ids else ""
        time_part = ""
        speaker_display = speaker

        if compact:
            m = _COMPACT_TS_RE.match(ts) if ts else None
            if m:
                cur_date, cur_hm = m.group(1), m.group(2)
                if cur_date != last_date:
                    lines.append(f"=== {cur_date} ===")
                    last_date = cur_date
                    last_hm = None
                    last_speaker = None
                    last_display_idx = None
                if include_time and cur_hm != last_hm:
                    time_part = f"[{cur_hm}] "
                    last_hm = cur_hm
            elif include_time and ts:
                time_part = f"[{ts}] "

            if (
                last_speaker is not None
                and speaker == last_speaker
                and last_display_idx is not None
                and display_idx == last_display_idx + 1
            ):
                speaker_display = "↳"
            else:
                speaker_display = speaker
            last_speaker = speaker
            last_display_idx = display_idx
        else:
            time_part = f"[{ts}] " if (include_time and ts) else ""

        recalled_part = "[已撤回] " if (include_recalled_tag and msg.is_recalled) else ""

        extras: list[str] = []
        if include_reply and msg.reply_to:
            extras.append(f"[回复 {_format_reply_snippet(msg.reply_to, max_len=reply_max_len)}]")
        if include_mentions and msg.mentions:
            missing_mentions = [
                f"@{m}" for m in msg.mentions if m and f"@{m}" not in content
            ]
            if missing_mentions:
                extras.append(f"[提及 {' '.join(missing_mentions)}]")
        if include_resources and msg.resources:
            res_tag = _format_resource_tags(msg.resources, content)
            if res_tag:
                extras.append(res_tag)

        extra_prefix = (" ".join(extras) + " ") if extras else ""
        head_sep = f"{speaker_display} " if speaker_display == "↳" else f"{speaker_display}: "

        if "\n" in content:
            lines.append(f"{prefix}{time_part}{head_sep}{recalled_part}{extra_prefix}".rstrip())
            for cl in content.split("\n"):
                lines.append(f"  {cl}")
        else:
            body = f"{recalled_part}{extra_prefix}{content}".rstrip()
            if body:
                lines.append(f"{prefix}{time_part}{head_sep}{body}")
            else:
                lines.append(f"{prefix}{time_part}{head_sep}".rstrip())
    return "\n".join(lines)


def format_messages_compact(
    messages: list[NormalizedMessage],
    *,
    index_of: Optional[Callable[[NormalizedMessage], int]] = None,
) -> str:
    """紧凑格式：每条一行，适合超长上下文。"""
    lines = []
    for idx, msg in enumerate(messages, 1):
        display_idx = index_of(msg) if index_of is not None else idx
        speaker = msg.sender_name or "?"
        content = (msg.content_text or "").replace("\n", " ")
        if msg.reply_to:
            content = f"[回复 {_format_reply_snippet(msg.reply_to, 60)}] {content}"
        lines.append(f"{display_idx}. {speaker}: {content}".rstrip())
    return "\n".join(lines)


def get_stats(messages: list[NormalizedMessage]) -> dict:
    """获取基本统计信息。"""
    speakers = {m.sender_name for m in messages if m.sender_name}
    return {
        "total_messages": len(messages),
        "unique_speakers": len(speakers),
        "speakers": sorted(speakers),
        "time_range": (
            f"{messages[0].timestamp_local} ~ {messages[-1].timestamp_local}"
            if messages else "N/A"
        ),
    }
