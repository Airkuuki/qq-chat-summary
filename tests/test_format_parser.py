import importlib.util
import json
import os
import sys
import tempfile
import typing
import unittest
import zipfile
from datetime import datetime
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent.parent / "qq-chat-summary" / "assets"
if str(ASSETS_DIR) not in sys.path:
    sys.path.insert(0, str(ASSETS_DIR))

import format_parser as fp  # noqa: E402


class TestFormatParser(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_format_messages_annotation_uses_typing_callable(self):
        hints = typing.get_type_hints(fp.format_messages)
        ann = hints["index_of"]
        self.assertNotIn("<built-in function callable>", repr(ann))

    def test_json_monolithic_preserves_context_tz_and_recalled_policy(self):
        data = {
            "chatInfo": {"name": "测试群", "type": "group"},
            "messages": [
                {
                    "id": "m1",
                    "time": "2026-07-27T08:00:00+08:00",
                    "sender": {"uid": "u1", "uin": "100", "name": "[管理] 甲"},
                    "type": "text",
                    "content": {
                        "text": "早上好",
                        "mentions": [{"name": "乙"}],
                        "elements": [{"type": "reply", "senderName": "丙", "content": "昨天那件事"}],
                        "resources": [{"type": "image", "filename": "a.png", "url": ""}],
                    },
                },
                {
                    "id": "m2",
                    "time": "2026-07-27T08:01:00+08:00",
                    "sender": {"uid": "u2", "uin": "200", "name": "乙"},
                    "recalled": True,
                    "type": "text",
                    "content": {"text": "发错了"},
                },
                {
                    "id": "m3",
                    "time": "2026-07-27T23:59:59+08:00",
                    "sender": {"uid": "u2", "uin": "200", "name": "乙"},
                    "type": "text",
                    "content": {"text": "夜猫子"},
                },
            ],
        }
        p = self.dir / "chat.json"
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        res = fp.detect_and_parse(str(p))
        self.assertEqual(res.total_messages, 2)
        self.assertEqual(res.recalled_count, 1)
        self.assertEqual([m.global_id for m in res.messages], [1, 2])
        # 保留原消息 +08:00 偏移，不随机器时区改变
        self.assertEqual(res.messages[0].timestamp_local, "2026-07-27 08:00:00")
        self.assertEqual(res.messages[1].timestamp_local, "2026-07-27 23:59:59")

        rendered = fp.format_messages(res.messages, index_of=lambda m: m.global_id)
        self.assertIn("[回复 丙: 昨天那件事]", rendered)
        self.assertIn("[提及 @乙]", rendered)
        self.assertIn("[image: a.png]", rendered)

        # include_recalled=True 保留并打标签
        res_rec = fp.detect_and_parse(str(p), include_recalled=True)
        self.assertEqual(res_rec.total_messages, 3)
        self.assertEqual(res_rec.recalled_count, 1)
        rendered_rec = fp.format_messages(res_rec.messages, index_of=lambda m: m.global_id)
        self.assertIn("[已撤回]", rendered_rec)

        # 仅日期的 time_end 必须包含当天 23:59:59
        res_day = fp.detect_and_parse(str(p), time_start="2026-07-27", time_end="2026-07-27")
        self.assertEqual(res_day.total_messages, 2)

    def test_jsonl_chunked_millisecond_ordering_and_missing_end_ts(self):
        cdir = self.dir / "jsonl_export"
        (cdir / "chunks").mkdir(parents=True)
        manifest = {
            "chatInfo": {"name": "分片群", "type": "group"},
            "chunked": {
                "chunks": [
                    {"relativePath": "chunks/c1.jsonl"},
                ]
            },
        }
        (cdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        lines = [
            json.dumps({
                "id": "b",
                "time": "2026-07-27T10:00:00.800+08:00",
                "sender": {"uid": "u1", "name": "甲"},
                "content": {"text": "后发"},
            }),
            json.dumps({
                "id": "a",
                "time": "2026-07-27T10:00:00.200+08:00",
                "sender": {"uid": "u1", "name": "甲"},
                "content": {"text": "先发"},
            }),
        ]
        (cdir / "chunks" / "c1.jsonl").write_text("\n".join(lines), encoding="utf-8")

        res = fp.detect_and_parse(str(cdir), time_start="2026-07-27")
        self.assertEqual([m.content_text for m in res.messages], ["先发", "后发"])
        self.assertEqual([m.global_id for m in res.messages], [1, 2])

    def test_txt_multiline_colon_in_body_and_global_id(self):
        txt = """导出标题: 测试聊天
甲:
时间: 2026-07-27 12:00:00
回复: 20260727 11:59 乙 - 怎么安排？
提及: 乙, 丙
内容: 我觉得应该这样:
  第一条先确认范围
  第二条再分工

乙:
时间: 2026-07-27 12:01:00
内容: [图片: demo.png] 收到啦

丙:
时间: 2026-07-27 12:02:00
已撤回: 是
内容: 错别字
"""
        p = self.dir / "chat.txt"
        p.write_text(txt, encoding="utf-8")

        res = fp.detect_and_parse(str(p))
        self.assertEqual(res.total_messages, 2)
        self.assertEqual(res.recalled_count, 1)
        self.assertEqual([m.global_id for m in res.messages], [1, 2])
        self.assertIn("我觉得应该这样:", res.messages[0].content_text)
        self.assertIn("第一条先确认范围", res.messages[0].content_text)
        self.assertIn("第二条再分工", res.messages[0].content_text)
        self.assertEqual(res.messages[0].reply_to, "乙: 怎么安排？")
        self.assertEqual(res.messages[1].content_text, "收到啦")
        self.assertEqual(res.messages[1].content_type, "image")
        self.assertEqual(len(res.participants), 2)

        # 时间过滤同样生效
        res_f = fp.detect_and_parse(str(p), time_start="2026-07-27 12:01:00")
        self.assertEqual(res_f.total_messages, 1)
        self.assertEqual(res_f.messages[0].global_id, 1)

    def test_html_zip_and_standalone_ignores_literal_messages_key_in_text(self):
        chunk_msgs = [
            {
                "id": "1",
                "ts": 1753588800000,
                "date": "2026-07-27 12:00:00",
                "uid": "u1",
                "name": "甲",
                "text": "调试代码里写了 messages:[1,2]",
            },
            {
                "id": "2",
                "ts": 1753588860000,
                "date": "2026-07-27 12:01:00",
                "uid": "u2",
                "name": "乙",
                "recalled": True,
                "text": "撤回测试",
            },
        ]
        html = (
            '<!-- QCE_METADATA: {"chatName": "HTML测试群"} -->'
            "<script>window.__QCE_CHUNK__ && window.__QCE_CHUNK__("
            '{id:"c000001",messages: ' + json.dumps(chunk_msgs, ensure_ascii=False) + "})</script>"
        )
        html_path = self.dir / "export.html"
        html_path.write_text(html, encoding="utf-8")

        res_html = fp.detect_and_parse(str(html_path))
        self.assertEqual(res_html.chat_name, "HTML测试群")
        self.assertEqual(res_html.total_messages, 1)
        self.assertEqual(res_html.recalled_count, 1)
        self.assertEqual(res_html.messages[0].content_text, "调试代码里写了 messages:[1,2]")

        zip_path = self.dir / "export.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("chat.html", html)
        res_zip = fp.detect_and_parse(str(zip_path))
        self.assertEqual(res_zip.total_messages, 1)
        self.assertEqual(res_zip.messages[0].global_id, 1)

    @unittest.skipUnless(importlib.util.find_spec("openpyxl"), "openpyxl not installed")
    def test_xlsx_without_stats_sheet_still_tracks_participants_and_time_filter(self):
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "聊天记录"
        ws.append(["序号", "时间", "发送者", "UIN", "类型", "内容", "已撤回"])
        ws.append([1, datetime(2026, 7, 27, 9, 0, 0), "甲", None, "text", "你好", "否"])
        ws.append([2, datetime(2026, 7, 27, 9, 5, 0), "乙", None, "text", "撤回我", "是"])
        ws.append([3, datetime(2026, 7, 28, 10, 0, 0), "丙", None, "text", "第二天", "否"])
        xlsx_path = self.dir / "chat.xlsx"
        wb.save(xlsx_path)

        res = fp.detect_and_parse(str(xlsx_path), time_end="2026-07-27")
        self.assertEqual(res.total_messages, 1)
        self.assertEqual(res.recalled_count, 1)
        self.assertEqual(len(res.participants), 1)
        self.assertEqual(res.messages[0].global_id, 1)

    def test_format_messages_compact_date_headers_repeat_folding_and_speaker_fold(self):
        msgs = [
            fp.NormalizedMessage(
                global_id=1,
                timestamp_local="2026-07-27 14:32:10",
                sender_name="张三",
                content_text="哈哈哈哈哈哈哈哈哈哈哈哈",  # 12 个哈 → 折叠
                reply_to="李四: " + "这是一段很长的引用内容" * 5,
            ),
            fp.NormalizedMessage(
                global_id=2,
                timestamp_local="2026-07-27 14:32:25",
                sender_name="张三",
                content_text="重复行\n重复行\n重复行\n重复行\n结尾",
            ),
            # 跳号（模拟中间 global_id=3 被噪音剔除），绝不能折叠发言人
            fp.NormalizedMessage(
                global_id=4,
                timestamp_local="2026-07-27 14:33:01",
                sender_name="张三",
                content_text="跳号后",
            ),
            # 跨天重置日期头、分钟与发言人
            fp.NormalizedMessage(
                global_id=5,
                timestamp_local="2026-07-28 14:33:05",
                sender_name="张三",
                content_text="第二天",
            ),
        ]
        out = fp.format_messages(msgs, compact=True, index_of=lambda m: m.global_id)
        self.assertIn("=== 2026-07-27 ===", out)
        self.assertIn("=== 2026-07-28 ===", out)
        self.assertIn("1. [14:32] 张三:", out)
        self.assertIn("哈哈哈哈[×12]", out)
        self.assertIn("...", out)  # reply 截断到 50 字符
        self.assertIn("2. ↳", out)  # 连续编号 + 同分钟 + 同发言人折叠
        self.assertIn("[同上行重复×4]", out)
        self.assertIn("4. [14:33] 张三: 跳号后", out)  # 跳号不折叠发言人
        self.assertIn("5. [14:33] 张三: 第二天", out)  # 跨天不折叠发言人
        self.assertNotIn("14:32:10", out)  # 省略秒


if __name__ == "__main__":
    unittest.main()
