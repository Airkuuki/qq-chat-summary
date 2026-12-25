import json
import sys
import tempfile
import unittest
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent.parent / "qq-chat-summary" / "assets"
if str(ASSETS_DIR) not in sys.path:
    sys.path.insert(0, str(ASSETS_DIR))

import pipeline  # noqa: E402


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class TestPipelineEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_sharded_pipeline_full_flow(self):
        # 1. 生成 1200 条合成消息
        messages = []
        for i in range(1, 1201):
            minute = (i - 1) // 60
            sec = (i - 1) % 60
            speaker = f"群友{(i % 3) + 1}"
            messages.append({
                "id": f"id_{i}",
                "time": f"2026-07-27T{minute:02d}:{sec:02d}:00+08:00",
                "sender": {"uid": f"u{i % 3}", "name": speaker},
                "type": "text",
                "content": {"text": f"合成测试消息 {i}"},
            })
        src = self.dir / "chat.json"
        _write_json(src, {"chatInfo": {"name": "合成群", "type": "group"}, "messages": messages})

        # 未指定切片参数时 >1000 条应进入 pending_confirmation，verify --stage 0 应返回 1
        self.assertEqual(pipeline.main(["preprocess", "--input", str(src)]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "0"]), 1)

        # 指定切片参数后通过
        self.assertEqual(pipeline.main(["preprocess", "--input", str(src), "--chunk-spec", "1000/100"]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "0"]), 0)

        # 阶段 1A: 2 个分片（1..1000 与 901..1200），重叠区含相同噪音 ID 950
        self.assertEqual(pipeline.main(["prepare-1a", "--upload-dir", str(self.dir)]), 0)
        _write_json(
            self.dir / "1A_noise_chunk_1_msg_ids.json",
            {
                "stage": "1A",
                "chunk_id": 1,
                "timestamp": "2026-07-27T00:00:00+00:00",
                "data": {"noise_msg_ids": [5, 950], "noise_summary": {"total_messages": 1000, "noise_count": 2, "noise_by_type": {"abstract_meme": 2}}},
            },
        )
        _write_json(
            self.dir / "1A_noise_chunk_2_msg_ids.json",
            {
                "stage": "1A",
                "chunk_id": 2,
                "timestamp": "2026-07-27T00:00:00+00:00",
                "data": {"noise_msg_ids": [950, 1100], "noise_summary": {"total_messages": 300, "noise_count": 2, "noise_by_type": {"abstract_meme": 2}}},
            },
        )
        self.assertEqual(pipeline.main(["merge-1a", "--upload-dir", str(self.dir)]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "1A", "--expected-ids", "1,2"]), 0)

        noise_merged = json.loads((self.dir / "1A_noise_msg_ids.json").read_text(encoding="utf-8"))["data"]
        self.assertEqual(noise_merged["noise_msg_ids"], [5, 950, 1100])
        # total_messages 与 noise_count 精确去重，不重复计算重叠区
        self.assertEqual(noise_merged["noise_summary"]["total_messages"], 1200)
        self.assertEqual(noise_merged["noise_summary"]["noise_count"], 3)

        # 阶段 1B: 跳号验证 + 片内 related_to 重映射 + 冲突保留
        self.assertEqual(pipeline.main(["prepare-1b", "--upload-dir", str(self.dir)]), 0)
        c1_txt = (self.dir / "tmp_prompts" / "1B_chunk_1.txt").read_text(encoding="utf-8")
        self.assertNotIn("\n5. ", c1_txt)
        self.assertIn("\n6. ", c1_txt)

        c1_topics = [
            {
                "topic_id": i,
                "topic_name": f"话题{i}",
                "time_range": f"2026-07-27 00:{i:02d}:00 ~ 2026-07-27 00:{i:02d}:30",
                "msg_ranges": [[(i - 1) * 10 + 1, i * 10]],
                "msg_count": 10,
                "participants": ["群友1", "群友2"],
                "heat_score": 50 + i,
                "ai_weight": 75 if i in (1, 10) else (25 if i == 2 else 55),
                "key_message_ids": [(i - 1) * 10 + 1],
                "summary_hint": f"话题{i}简介",
                "related_to": 1 if i == 10 else None,
                "relation_type": "branch" if i == 10 else None,
            }
            for i in range(1, 11)
        ]
        _write_json(
            self.dir / "1B_chunk_1_session.json",
            {
                "stage": "1B",
                "chunk_id": 1,
                "timestamp": "2026-07-27T00:00:00+00:00",
                "data": {
                    "session_meta": {"total_messages": 1000},
                    "topics": c1_topics,
                    "person_ledger": [{"person": "群友1", "field": "学校", "value": "A大", "source_msg_ids": [1], "status": "unverified"}],
                },
            },
        )
        _write_json(
            self.dir / "1B_chunk_2_session.json",
            {
                "stage": "1B",
                "chunk_id": 2,
                "timestamp": "2026-07-27T00:00:00+00:00",
                "data": {
                    "session_meta": {"total_messages": 300},
                    "topics": [
                        {
                            "topic_id": 1,
                            "topic_name": "分片2主话题",
                            "time_range": "2026-07-27 18:00:00 ~ 2026-07-27 18:10:00",
                            "msg_ranges": [[1080, 1090]],
                            "msg_count": 11,
                            "participants": ["群友2"],
                            "heat_score": 60,
                            "ai_weight": 72,
                            "key_message_ids": [1085],
                            "summary_hint": "分片2话题",
                            "related_to": None,
                            "relation_type": None,
                        },
                        {
                            "topic_id": 2,
                            "topic_name": "分片2分支",
                            "time_range": "2026-07-27 18:11:00 ~ 2026-07-27 18:15:00",
                            "msg_ranges": [[1091, 1105]],
                            "msg_count": 14,
                            "participants": ["群友2", "群友3"],
                            "heat_score": 55,
                            "ai_weight": 60,
                            "key_message_ids": [1095],
                            "summary_hint": "分片2分支简介",
                            "related_to": 1,  # 必须重映射到 11 而非分片1的 1
                            "relation_type": "branch",
                        },
                    ],
                    "person_ledger": [{"person": "群友1", "field": "学校", "value": "B大", "source_msg_ids": [1081], "status": "unverified"}],
                },
            },
        )
        self.assertEqual(pipeline.main(["merge-1b", "--upload-dir", str(self.dir)]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "1B", "--expected-ids", "1,2"]), 0)

        merged_1b = json.loads((self.dir / "1B_session_output.json").read_text(encoding="utf-8"))["data"]
        self.assertEqual(merged_1b["session_meta"]["total_messages"], 1200)
        self.assertEqual(merged_1b["session_meta"]["noise_messages"], 3)
        self.assertEqual(merged_1b["session_meta"]["total_participants"], 3)
        self.assertEqual(merged_1b["topics"][11]["related_to"], 11)
        self.assertEqual(merged_1b["person_ledger"][0]["status"], "disputed")

        # 阶段 1B-3 与 1.5
        _write_json(
            self.dir / "1B_3_reviewed_topics.json",
            {
                "stage": "1B3",
                "timestamp": "2026-07-27T00:00:00+00:00",
                "data": {**merged_1b, "review_summary": {"topics_before": 12, "topics_after": 12}},
            },
        )
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "1B3"]), 0)
        self.assertEqual(pipeline.main(["merge-topics", "--upload-dir", str(self.dir)]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "1.5"]), 0)

        # 阶段 2: 话题 2 (ai_weight=25) 应被跳过；话题 12 应携带 branch parent_topic_hint 且按参与者裁剪登记表
        self.assertEqual(pipeline.main(["prepare-2", "--upload-dir", str(self.dir)]), 0)
        manifest_2 = json.loads((self.dir / "tmp_prompts" / "2_manifest.json").read_text(encoding="utf-8"))["data"]
        self.assertEqual(manifest_2["skipped_topic_ids"], [2])
        self.assertEqual(len(manifest_2["dispatched_topic_ids"]), 11)

        t12_prep = json.loads((self.dir / "tmp_prompts" / "2_topic_12.json").read_text(encoding="utf-8"))["data"]
        self.assertIn("分片2主话题", t12_prep["parent_topic_hint"])
        self.assertEqual(t12_prep["ledger_snapshot"], [])  # 群友1 不在话题12参与者中
        self.assertNotIn("1100. ", t12_prep["messages_text"])  # 噪音 1100 已剔除

        for tid in manifest_2["dispatched_topic_ids"]:
            _write_json(
                self.dir / f"2_topic_{tid}_output.json",
                {
                    "stage": "2",
                    "topic_id": tid,
                    "timestamp": "2026-07-27T00:00:00+00:00",
                    "data": {
                        "topic_id": tid,
                        "topic_name": f"话题{tid}",
                        "summary_level": "standard",
                        "discussion_flow": f"第{tid}个话题讨论过程",
                        "key_points": [{"point": f"观点{tid}", "held_by": "群友2", "source_msg_ids": [1]}],
                        "conclusion": "无",
                        "action_items": [],
                        "standout_quotes": [],
                        "personality_observations": [],
                        "ledger_delta": {"confirmed": [], "corrections": [], "additions": [], "disputes": []},
                    },
                },
            )
        self.assertEqual(pipeline.main(["bundle-2", "--upload-dir", str(self.dir)]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "2"]), 0)
        bundle = json.loads((self.dir / "2_all_topics_bundle.json").read_text(encoding="utf-8"))["data"]["topics"]
        # 确认按整数排序（topic_10 在 topic_9 之后而非 topic_1 之后）
        self.assertEqual([t["topic_id"] for t in bundle], sorted(manifest_2["dispatched_topic_ids"]))

        # 阶段 2 后 + 2.5
        self.assertEqual(pipeline.main(["merge-deltas", "--upload-dir", str(self.dir)]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "2post"]), 0)
        _write_json(
            self.dir / "2_5_cross_validation.json",
            {
                "stage": "2.5",
                "timestamp": "2026-07-27T00:00:00+00:00",
                "data": {"adjudications": [], "personality_audit": {}, "needs_human_review": []},
            },
        )
        _write_json(
            self.dir / "2_5_ledger_v3.json",
            {
                "stage": "2.5",
                "timestamp": "2026-07-27T00:00:00+00:00",
                "data": {"ledger_v3": [], "ledger_v3_summary": {}},
            },
        )
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "2.5"]), 0)

        # 阶段 3: 确定性回填第三部分并校验
        final_md = self.dir / "FINAL_SUMMARY.md"
        final_md.write_text(
            "### 第一部分：讨论总览\n概览\n\n"
            "### 第二部分：话题详述\n详述\n\n"
            f"{pipeline.AUTO_PART3_PLACEHOLDER}\n\n"
            "### 第四部分：待办与决议\n无\n\n"
            "### 第五部分：群友性格分析\n无\n\n"
            "### 第六部分：群友信息速查\n无\n\n"
            "### 第七部分：待人工复核\n无\n",
            encoding="utf-8",
        )
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "3"]), 1)
        self.assertEqual(pipeline.main(["render-appendix", "--upload-dir", str(self.dir), "--inject"]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "3"]), 0)

        rendered = final_md.read_text(encoding="utf-8")
        self.assertIn("### 第三部分：话题总结文档完整版", rendered)
        self.assertIn("话题2简介", rendered)  # <40 跳过话题也包含 summary_hint
        self.assertIn("第12个话题讨论过程", rendered)

        # 清理
        self.assertEqual(pipeline.main(["cleanup", "--upload-dir", str(self.dir), "--include-prompts"]), 0)
        self.assertFalse((self.dir / "1A_noise_chunk_1_msg_ids.json").exists())
        self.assertFalse((self.dir / "1B_chunk_1_session.json").exists())
        self.assertFalse((self.dir / "tmp_prompts").exists())


if __name__ == "__main__":
    unittest.main()
