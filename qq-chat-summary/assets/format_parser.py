"""
QQChatExporter 多格式适配器 — 阶段0

自动检测并归一化 QQChatExporter 的5种导出格式：
  1. JSON 单体 (.json)
  2. JSONL 分片 (目录: manifest.json + chunks/*.jsonl)
  3. TXT 纯文本 (.txt)
  4. XLSX 表格 (.xlsx)
  5. HTML 分片 (.zip -> .html)

用法:
    from format_parser import detect_and_parse, format_messages, format_messages_compact

    result = detect_and_parse("path/to/export.json")
    text = format_messages(result.messages)
"""

import json
import os
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


@dataclass
class NormalizedMessage:
    msg_id: str = ""
    timestamp: str = ""             # ISO 8601
    timestamp_local: str = ""       # YYYY-MM-DD HH:mm:ss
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


class UnsupportedFormatError(Exception):
    pass


# ── utils ──────────────────────────────────────────────

def _ms_to_local(ts_ms: int) -> str:
    dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _ms_to_iso(ts_ms: int) -> str:
    dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    return dt.isoformat()


def _iso_to_local(iso_str: str) -> str:
    """ISO时间字符串 → 本地时间字符串。

    带时区（如 "2026-07-27T00:01:00+08:00" 或 Z）→ 转本地时区；
    无时区（如 XLSX 导出的裸 "2026-07-27 00:01:00"）→ 视为本地时间原样保留。
    """
    s = iso_str.strip()
    if not s:
        return ""
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        # 无时区的本地时间字符串，原样返回
        return s
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _local_to_ms(local_str: str) -> int:
    try:
        dt = datetime.strptime(local_str, "%Y-%m-%d %H:%M:%S")
        return int(dt.timestamp() * 1000)
    except ValueError:
        return 0


def _strip_badges(name: str) -> str:
    return re.sub(r"\[.*?\]\s*", "", name or "").strip()


def _build_reply_text(sender_name: str, content: str) -> Optional[str]:
    if not content:
        return None
    return f"{sender_name}: {content}" if sender_name else content


# ── shared: message dict -> NormalizedMessage ──────────

def _convert_json_message(
    msg: dict,
    participants: dict,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
) -> Optional[NormalizedMessage]:
    """JSON系列格式（monolithic / jsonl）共用消息转换"""
    if msg.get("system", False):
        return None

    sender = msg.get("sender", {})
    content = msg.get("content", {})
    sender_name = _strip_badges(sender.get("name") or sender.get("nickname", ""))

    iso_time = msg.get("time", "")
    local_time = _iso_to_local(iso_time) if iso_time else ""
    if time_start and local_time < time_start:
        return None
    if time_end and local_time > time_end:
        return None

    uid = sender.get("uid", "")
    uin = str(sender.get("uin", ""))
    if uid and uid not in participants:
        participants[uid] = sender_name

    text = content.get("text", "")
    mentions = [m.get("name", "") for m in content.get("mentions", []) if m.get("name")]

    reply_to = None
    for el in content.get("elements", []):
        if el.get("type") == "reply":
            reply_to = _build_reply_text(
                el.get("senderName", ""), el.get("content", "")
            )
            break

    resources_normalized = [
        {"type": r.get("type", ""), "filename": r.get("filename", ""), "url": r.get("url", "")}
        for r in content.get("resources", [])
    ]

    return NormalizedMessage(
        msg_id=str(msg.get("id", "")),
        timestamp=iso_time,
        timestamp_local=local_time,
        sender_uid=uid,
        sender_uin=uin,
        sender_name=sender_name,
        content_text=text,
        content_type=msg.get("type", "text"),
        is_recalled=msg.get("recalled", False),
        is_system=False,
        mentions=mentions,
        reply_to=reply_to,
        resources=resources_normalized,
    )


def _convert_html_message(
    msg: dict,
    participants: dict,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
) -> Optional[NormalizedMessage]:
    """HTML分片格式消息转换（扁平化schema）"""
    uid = msg.get("uid", "")
    sender_name = _strip_badges(msg.get("name", ""))

    iso_time = _ms_to_iso(msg.get("ts", 0))
    local_time = _ms_to_local(msg.get("ts", 0))
    if time_start and local_time < time_start:
        return None
    if time_end and local_time > time_end:
        return None

    if uid and uid not in participants:
        participants[uid] = sender_name

    return NormalizedMessage(
        msg_id=str(msg.get("id", "")),
        timestamp=iso_time,
        timestamp_local=local_time,
        sender_uid=uid,
        sender_uin="",
        sender_name=sender_name,
        content_text=msg.get("text", ""),
        content_type="text",
        is_recalled=False,
    )


# ── format detection ───────────────────────────────────

def detect_and_parse(
    path: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
) -> ExtractionResult:
    """自动检测格式并解析"""
    if os.path.isdir(path):
        return parse_jsonl_chunked(path, time_start=time_start, time_end=time_end)

    ext = os.path.splitext(path)[1].lower()

    if ext == ".json":
        return parse_json_monolithic(path, time_start=time_start, time_end=time_end)
    elif ext == ".jsonl":
        return parse_jsonl_single(path, time_start=time_start, time_end=time_end)
    elif ext == ".txt":
        return parse_txt_format(path)
    elif ext == ".xlsx":
        return parse_xlsx_format(path)
    elif ext == ".zip":
        return parse_html_chunked(path, time_start=time_start, time_end=time_end)
    else:
        raise UnsupportedFormatError(f"不支持的格式: {ext}")


# ── 1. JSON 单体 ────────────────────────────────────────

def parse_json_monolithic(
    filepath: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
) -> ExtractionResult:
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)

    chat_info = data.get("chatInfo", {})
    messages = []
    participants = {}

    for msg in data.get("messages", []):
        result = _convert_json_message(
            msg, participants, time_start=time_start, time_end=time_end
        )
        if result is not None:
            messages.append(result)

    t0 = messages[0].timestamp_local if messages else ""
    t1 = messages[-1].timestamp_local if messages else ""

    return ExtractionResult(
        messages=messages,
        chat_name=chat_info.get("name", ""),
        chat_type=chat_info.get("type", "group"),
        total_messages=len(messages),
        time_range=(t0, t1),
        participants=participants,
        source_format="json_monolithic",
    )


# ── 2. JSONL 分片系列 ───────────────────────────────────

def parse_jsonl_chunked(
    dirpath: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
) -> ExtractionResult:
    manifest_path = os.path.join(dirpath, "manifest.json")
    if not os.path.exists(manifest_path):
        raise UnsupportedFormatError("目录中未找到 manifest.json")

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    chat_info = manifest.get("chatInfo", {})
    chunks_info = manifest.get("chunked", {}).get("chunks", [])

    all_messages = []
    participants = {}
    parse_warnings = []

    for chunk_info in chunks_info:
        if time_end and chunk_info.get("startTsMs", 0) > _local_to_ms(time_end):
            continue
        if time_start and chunk_info.get("endTsMs", 0) < _local_to_ms(time_start):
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
                    msg, participants, time_start=time_start, time_end=time_end
                )
                if result is not None:
                    all_messages.append(result)

    all_messages.sort(key=lambda m: m.timestamp_local)

    t0 = all_messages[0].timestamp_local if all_messages else ""
    t1 = all_messages[-1].timestamp_local if all_messages else ""

    return ExtractionResult(
        messages=all_messages,
        chat_name=chat_info.get("name", ""),
        chat_type=chat_info.get("type", "group"),
        total_messages=len(all_messages),
        time_range=(t0, t1),
        participants=participants,
        source_format="jsonl_chunked",
        parse_warnings=parse_warnings,
    )


def parse_jsonl_single(
    filepath: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
) -> ExtractionResult:
    all_messages = []
    participants = {}
    parse_warnings = []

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
                msg, participants, time_start=time_start, time_end=time_end
            )
            if result is not None:
                all_messages.append(result)

    all_messages.sort(key=lambda m: m.timestamp_local)

    t0 = all_messages[0].timestamp_local if all_messages else ""
    t1 = all_messages[-1].timestamp_local if all_messages else ""

    return ExtractionResult(
        messages=all_messages,
        chat_name="",
        chat_type="group",
        total_messages=len(all_messages),
        time_range=(t0, t1),
        participants=participants,
        source_format="jsonl_single",
        parse_warnings=parse_warnings,
    )


# ── 3. TXT 纯文本 ────────────────────────────────────────

_TXT_SPEAKER_RE = re.compile(r"^[^\s].{1,50}:$")
_TXT_TIME_RE = re.compile(r"^时间:\s*(.{19})$")
_TXT_CONTENT_RE = re.compile(r"^内容:\s*(.*)")
_TXT_REPLY_RE = re.compile(r"^回复:\s*(.{14})\s+(.+?)\s*[-–—]\s*(.*)")
_TXT_MENTION_RE = re.compile(r"^提及:\s*(.*)")

_TXT_TYPE_MAP = [
    ("[回复消息]", "reply"),
    ("[图片",       "image"),
    ("[JSON消息]",  "json"),
    ("[文件:",       "file"),
    ("[内联键盘]",  "json"),
    ("[Markdown消息]", "json"),
]


def parse_txt_format(filepath: str) -> ExtractionResult:
    with open(filepath, "r", encoding="utf-8") as f:
        lines = f.readlines()

    header_end = 0
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped and _TXT_SPEAKER_RE.match(stripped):
            if i + 1 < len(lines):
                if lines[i + 1].strip().startswith("时间:"):
                    header_end = i
                    break

    blocks = []
    current_speaker = None
    current_start = None
    for i in range(header_end, len(lines)):
        stripped = lines[i].strip()
        if not stripped:
            continue
        if _TXT_SPEAKER_RE.match(stripped):
            if current_speaker is not None and current_start is not None:
                blocks.append((current_speaker, current_start, i))
            current_speaker = stripped.rstrip(":")
            current_start = i
    if current_speaker is not None and current_start is not None:
        blocks.append((current_speaker, current_start, len(lines)))

    messages = []
    participants = {}

    for speaker, start, end in blocks:
        ts = ""
        content = ""
        reply_to = None
        mentioned = []
        resources = []

        for j in range(start, end):
            line = lines[j].strip()
            if not line:
                continue

            tm = _TXT_TIME_RE.match(line)
            if tm:
                ts = tm.group(1); continue

            cm = _TXT_CONTENT_RE.match(line)
            if cm:
                content = cm.group(1); continue

            rm = _TXT_REPLY_RE.match(line)
            if rm:
                reply_to = _build_reply_text(rm.group(2).strip(), rm.group(3).strip()); continue

            mm = _TXT_MENTION_RE.match(line)
            if mm:
                mentioned = [n.strip() for n in mm.group(1).split(",") if n.strip()]; continue

            if line.startswith("  - "):
                parts = line[4:].split(": ", 1)
                if len(parts) == 2:
                    resources.append({"type": parts[0], "filename": parts[1], "url": ""})

        msg_type = "text"
        text = content
        for prefix, ptype in _TXT_TYPE_MAP:
            if content.startswith(prefix):
                msg_type = ptype
                text = content[len(prefix):].strip() if ptype == "reply" else ""
                break

        speaker_display = _strip_badges(speaker)
        if speaker_display not in participants:
            participants[speaker_display] = speaker_display

        messages.append(NormalizedMessage(
            msg_id="", timestamp=ts, timestamp_local=ts,
            sender_uid="", sender_uin="", sender_name=speaker_display,
            content_text=text, content_type=msg_type,
            mentions=mentioned, reply_to=reply_to, resources=resources,
        ))

    t0 = messages[0].timestamp_local if messages else ""
    t1 = messages[-1].timestamp_local if messages else ""

    return ExtractionResult(
        messages=messages, chat_name="", chat_type="group",
        total_messages=len(messages), time_range=(t0, t1),
        participants={v: k for k, v in participants.items()},
        source_format="txt",
    )


# ── 4. XLSX 表格 ─────────────────────────────────────────

def parse_xlsx_format(filepath: str) -> ExtractionResult:
    try:
        import openpyxl
    except ImportError:
        raise ImportError("解析XLSX需要安装 openpyxl: pip install openpyxl")

    wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
    parse_warnings = []

    sender_map = {}
    if "发送者统计" in wb.sheetnames:
        ws_s = wb["发送者统计"]
        for row in ws_s.iter_rows(min_row=2, values_only=True):
            # 防御性解包：行可能少于6列，缺列补 None
            if not row:
                continue
            name = row[1] if len(row) > 1 else None
            uin = row[2] if len(row) > 2 else None
            uid = row[3] if len(row) > 3 else None
            if uin is not None:
                sender_map[str(uin)] = (uid or "", name or "")

    if "聊天记录" not in wb.sheetnames:
        wb.close()
        raise UnsupportedFormatError("XLSX中未找到 '聊天记录' sheet")

    ws = wb["聊天记录"]
    messages = []
    participants = {}

    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or len(row) < 6:
            continue
        seq, time_val, sender_name, uin = row[0], row[1], row[2], row[3]
        msg_type = row[4] if len(row) > 4 else None
        content = row[5] if len(row) > 5 else None
        recalled = row[6] if len(row) > 6 else None

        # recalled 判定：兼容 "是"/True/1/"TRUE" 等变体
        if recalled is not None and str(recalled).strip().lower() in (
            "是", "true", "1", "yes",
        ):
            continue

        uin_str = str(uin) if uin is not None else ""
        uid, _ = sender_map.get(uin_str, ("", sender_name or ""))
        sender_display = _strip_badges(str(sender_name or ""))
        if uid and uid not in participants:
            participants[uid] = sender_display

        time_str = str(time_val) if time_val else ""
        local_time = _iso_to_local(time_str) if time_str else ""

        messages.append(NormalizedMessage(
            msg_id=str(seq) if seq is not None else "",
            timestamp=time_str, timestamp_local=local_time,
            sender_uid=uid or "", sender_uin=uin_str,
            sender_name=sender_display,
            content_text=str(content) if content else "",
            content_type=str(msg_type or "text"),
        ))

    wb.close()

    t0 = messages[0].timestamp_local if messages else ""
    t1 = messages[-1].timestamp_local if messages else ""

    return ExtractionResult(
        messages=messages, chat_name="", chat_type="group",
        total_messages=len(messages), time_range=(t0, t1),
        participants=participants, source_format="xlsx",
        parse_warnings=parse_warnings,
    )


# ── 5. HTML 分片 (ZIP) ───────────────────────────────────

def parse_html_chunked(
    filepath: str,
    *,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
) -> ExtractionResult:
    """
    解析ZIP内的HTML分片格式。

    HTML分片是自包含的离线聊天记录查看器。ZIP内含一个 .html 文件（含渲染UI
    和内嵌消息JSON）及 resources/ 目录。消息通过JS函数调用嵌入:
      window.__QCE_CHUNK__ && window.__QCE_CHUNK__({id:"c000001",messages:[...]})
    消息schema是扁平化的: {id, ts, date, uid, name, nameLower, text, html}
    """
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

    # 1. 元数据
    chat_name = ""
    meta_match = re.search(r"<!--\s*QCE_METADATA:\s*({.*?})\s*-->", html_content)
    if meta_match:
        try:
            chat_name = json.loads(meta_match.group(1)).get("chatName", "")
        except json.JSONDecodeError:
            pass

    # 2. 提取消息
    #    HTML分片中的JS调用使用对象字面量: {id:"c000001",messages:[...]}
    #    messages 是未加引号的JS key（不是合法JSON），所以搜索 "messages:["。
    all_messages = []
    participants = {}
    parse_warnings = []

    search_start = 0
    while True:
        bracket_start = html_content.find('messages:[', search_start)
        if bracket_start == -1:
            break
        bracket_start = html_content.find("[", bracket_start)

        depth = 0
        pos = bracket_start
        in_string = False
        escape_next = False
        scan_error = False
        closed = False  # 该数组的 [ 是否闭合到 depth==0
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
                        # 括号匹配错位/数组截断：跳过该数组，继续扫描后续 messages:[
                        parse_warnings.append(
                            f"HTML分片JSON解析错误 @ {bracket_start}（已跳过非消息数组）"
                        )
                        scan_error = True
                        break

                    if maybe_messages and isinstance(maybe_messages[0], dict):
                        first = maybe_messages[0]
                        if {"id", "ts", "uid"} <= first.keys():
                            for msg in maybe_messages:
                                result = _convert_html_message(
                                    msg, participants,
                                    time_start=time_start, time_end=time_end,
                                )
                                if result is not None:
                                    all_messages.append(result)
                    break
            pos += 1

        if not closed:
            # 数组未闭合（深度始终未归零）：记警告，从当前 messages:[ 之后继续找下一个
            parse_warnings.append(
                f"HTML分片数组未闭合 @ {bracket_start}（已跳过该数组）"
            )
            search_start = bracket_start + 1
        elif scan_error:
            search_start = pos + 1 if pos < len(html_content) else len(html_content)
        else:
            search_start = pos + 1

    all_messages.sort(key=lambda m: m.timestamp_local)

    t0 = all_messages[0].timestamp_local if all_messages else ""
    t1 = all_messages[-1].timestamp_local if all_messages else ""

    return ExtractionResult(
        messages=all_messages,
        chat_name=chat_name,
        chat_type="group",
        total_messages=len(all_messages),
        time_range=(t0, t1),
        participants=participants,
        source_format="html_chunked",
        parse_warnings=parse_warnings,
    )


# ── formatting ───────────────────────────────────────────

def format_messages(
    messages: list[NormalizedMessage],
    *,
    include_ids: bool = True,
    include_time: bool = True,
    start_idx: int = 1,
    index_of: Optional[callable] = None,
) -> str:
    """将归一化消息列表格式化为供AI读取的文本。

    - start_idx: 线性枚举时的起始编号（默认1）。
    - index_of: 可选回调 `index_of(msg) -> int`，返回每条消息的显示编号。
      用于分片/剔除噪音场景：母Agent传入"消息 → 全局编号"映射，
      剔除噪音后剩余消息保留各自的全局编号（跳号，不重排）。
      提供 index_of 时忽略 start_idx。
    """
    lines = []
    for idx, msg in enumerate(messages, start_idx):
        display_idx = index_of(msg) if index_of is not None else idx
        ts = msg.timestamp_local or msg.timestamp or ""
        speaker = msg.sender_name or "未知"
        content = msg.content_text or ""

        prefix = f"{display_idx}. " if include_ids else ""
        time_part = f"[{ts}] " if (include_time and ts) else ""

        if "\n" in content:
            lines.append(f"{prefix}{time_part}{speaker}:")
            for cl in content.split("\n"):
                lines.append(f"  {cl}")
        else:
            lines.append(f"{prefix}{time_part}{speaker}: {content}")
    return "\n".join(lines)


def format_messages_compact(messages: list[NormalizedMessage]) -> str:
    """紧凑格式：每条一行，适合超长上下文"""
    lines = []
    for idx, msg in enumerate(messages, 1):
        speaker = msg.sender_name or "?"
        content = (msg.content_text or "").replace("\n", " ")
        lines.append(f"{idx}. {speaker}: {content}")
    return "\n".join(lines)


def get_stats(messages: list[NormalizedMessage]) -> dict:
    """获取基本统计信息"""
    speakers = set(m.sender_name for m in messages if m.sender_name)
    return {
        "total_messages": len(messages),
        "unique_speakers": len(speakers),
        "speakers": sorted(speakers),
        "time_range": (
            f"{messages[0].timestamp_local} ~ {messages[-1].timestamp_local}"
            if messages else "N/A"
        ),
    }
