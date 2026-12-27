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

        # 阶段 1A+1B 融合准备: 2 个分片（1..1000 与 901..1200），重叠区含相同噪音 ID 950
        self.assertEqual(pipeline.main(["prepare-1ab", "--upload-dir", str(self.dir)]), 0)
        m1ab = json.loads((self.dir / "tmp_prompts" / "1AB_manifest.json").read_text(encoding="utf-8"))["data"]
        self.assertEqual(m1ab["total_chunks"], 2)
        self.assertTrue((self.dir / "tmp_prompts" / "1AB_chunk_1.txt").exists())
        self.assertTrue((self.dir / "tmp_prompts" / "1AB_chunk_2.txt").exists())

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

        # 兼容性检查：旧 prepare-1b 仍可生成跳号文件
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
                            "key_message_ids": [1095, 1100],  # 模拟分片1/2重叠噪音判定不一致
                            "summary_hint": "分片2分支简介",
                            "related_to": 1,  # 必须重映射到 11 而非分片1的 1
                            "relation_type": "branch",
                        },
                    ],
                    "person_ledger": [
                        {"person": "群友1", "field": "学校", "value": "B大", "source_msg_ids": [1081], "status": "unverified"},
                        {"person": "群友3", "field": "地域", "value": "广州", "source_msg_ids": [1100], "status": "unverified"},
                    ],
                },
            },
        )
        self.assertEqual(pipeline.main(["merge-1b", "--upload-dir", str(self.dir)]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "1AB"]), 0)

        merged_1b = json.loads((self.dir / "1B_session_output.json").read_text(encoding="utf-8"))["data"]
        self.assertEqual(merged_1b["session_meta"]["total_messages"], 1200)
        self.assertEqual(merged_1b["session_meta"]["noise_messages"], 3)
        self.assertEqual(merged_1b["session_meta"]["total_participants"], 3)
        self.assertEqual(merged_1b["topics"][11]["related_to"], 11)
        self.assertEqual(merged_1b["person_ledger"][0]["status"], "disputed")
        # 跨片噪音交集提醒已记录，且全部来源都是噪音的登记条目带 notes 警告
        self.assertEqual(len(merged_1b["session_meta"]["cross_chunk_noise_warnings"]), 1)
        self.assertEqual(merged_1b["session_meta"]["cross_chunk_noise_warnings"][0]["noise_key_message_ids"], [1100])
        g3_entry = next(e for e in merged_1b["person_ledger"] if e["person"] == "群友3")
        self.assertIn("跨片提醒", g3_entry["notes"])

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

        # 阶段 2: 小阈值自动拆批验证 + 默认单批验证
        self.assertEqual(pipeline.main(["prepare-2", "--upload-dir", str(self.dir), "--batch-max-messages", "25"]), 0)
        m2_split = json.loads((self.dir / "tmp_prompts" / "2_manifest.json").read_text(encoding="utf-8"))["data"]
        self.assertGreater(m2_split["total_batches"], 1)
        self.assertEqual(
            [tid for b in m2_split["batches"] for tid in b["topic_ids"]],
            m2_split["dispatched_topic_ids"],
        )

        # 默认阈值 (2000)：11 个话题全部打入 1 批（单子代理顺序处理）
        self.assertEqual(pipeline.main(["prepare-2", "--upload-dir", str(self.dir)]), 0)
        manifest_2 = json.loads((self.dir / "tmp_prompts" / "2_manifest.json").read_text(encoding="utf-8"))["data"]
        self.assertEqual(manifest_2["total_batches"], 1)
        self.assertEqual(manifest_2["skipped_topic_ids"], [2])
        self.assertEqual(len(manifest_2["dispatched_topic_ids"]), 11)
        batch_1 = json.loads((self.dir / "tmp_prompts" / "2_batch_1.json").read_text(encoding="utf-8"))["data"]
        self.assertEqual(batch_1["topic_ids"], manifest_2["dispatched_topic_ids"])
        self.assertEqual(len(batch_1["ledger_snapshot"]), 2)

        t12_raw = (self.dir / "tmp_prompts" / "2_topic_12.json").read_text(encoding="utf-8")
        self.assertNotIn("\n  ", t12_raw)  # 临时 prompt JSON 为紧凑格式
        t12_prep = json.loads(t12_raw)["data"]
        self.assertIn("分片2主话题", t12_prep["parent_topic_hint"])
        self.assertNotIn("ledger_snapshot", t12_prep)  # 不再在每个话题文件中重复携带
        self.assertIn("1091. ", t12_prep["messages_text"])
        self.assertIn("=== 2026-07-27 ===", t12_prep["messages_text"])
        self.assertNotIn("1091. [2026-07-27", t12_prep["messages_text"])  # 已改为紧凑时间格式
        self.assertFalse((self.dir / "tmp_prompts" / "2_batch_2.json").exists())  # 旧批次文件已被清理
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

        # 阶段 2 后 + prepare-25（有 disputed/unverified 条目 → 输出裁剪紧凑 2_5_input.json）
        self.assertEqual(pipeline.main(["merge-deltas", "--upload-dir", str(self.dir)]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "2post"]), 0)
        self.assertEqual(pipeline.main(["prepare-25", "--upload-dir", str(self.dir)]), 0)
        p25_raw = (self.dir / "tmp_prompts" / "2_5_input.json").read_text(encoding="utf-8")
        self.assertNotIn("\n  ", p25_raw)
        p25_data = json.loads(p25_raw)["data"]
        self.assertIn("ledger_v2", p25_data)
        self.assertNotIn("discussion_flow", p25_raw)
        self.assertEqual(p25_data["personality_observations"], [])
        # 验证 disputed/unverified 条目自动附带了 ±2 行紧凑原文上下文（合并/去重区间）
        ev = p25_data["evidence_contexts"]
        self.assertGreaterEqual(len(ev), 2)
        all_anchors = sorted(gid for item in ev for gid in item["anchor_msg_ids"])
        self.assertEqual(all_anchors, [1, 1081, 1100])
        self.assertEqual(ev[0]["range"], [1, 3])  # 消息 1 的 ±2 行边界裁剪为 [1, 3]
        self.assertIn("1. ", ev[0]["text"])
        self.assertIn("3. ", ev[0]["text"])
        self.assertIn("1079. ", ev[1]["text"])
        self.assertIn("1083. ", ev[1]["text"])

        # 空登记表且无性格观察时，prepare-25 应直接直通跳过 AI
        with tempfile.TemporaryDirectory() as skip_dir:
            sd = Path(skip_dir)
            _write_json(sd / "2_post_ledger_v2.json", {"stage": "2post", "timestamp": "2026-07-27T00:00:00+00:00", "data": {"ledger": [], "merge_stats": {}}})
            _write_json(sd / "2_all_topics_bundle.json", {"stage": "2", "timestamp": "2026-07-27T00:00:00+00:00", "data": {"topics": [{"topic_id": 1, "discussion_flow": "无", "personality_observations": []}]}})
            self.assertEqual(pipeline.main(["prepare-25", "--upload-dir", str(sd)]), 0)
            self.assertEqual(pipeline.main(["verify", "--upload-dir", str(sd), "--stage", "2.5"]), 0)
            self.assertTrue(json.loads((sd / "2_5_cross_validation.json").read_text(encoding="utf-8"))["data"]["skipped_ai"])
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

        # 阶段 3: 生成独立溯源附录 APPENDIX_TOPICS.md 并校验双文件交付
        final_md = self.dir / "FINAL_SUMMARY.md"
        final_md.write_text(
            "# 合成群 群聊总结报告\n\n"
            "## 一、讨论总览\n概览\n\n"
            "## 二、待办与决议\n无\n\n"
            "## 三、话题精选与概览\n精选\n\n"
            "## 四、群友画像\n无\n\n"
            "## 五、群友信息速查\n无\n\n"
            "## 六、待人工复核\n无\n\n"
            "> 完整档案见 [APPENDIX_TOPICS.md](APPENDIX_TOPICS.md)。\n",
            encoding="utf-8",
        )
        # 尚未生成 APPENDIX_TOPICS.md 时 verify --stage 3 应失败
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "3"]), 1)
        self.assertEqual(pipeline.main(["render-appendix", "--upload-dir", str(self.dir)]), 0)
        self.assertEqual(pipeline.main(["verify", "--upload-dir", str(self.dir), "--stage", "3"]), 0)

        appendix_text = (self.dir / "APPENDIX_TOPICS.md").read_text(encoding="utf-8")
        self.assertIn("# 合成群 — 完整话题总结档案（附录）", appendix_text)
        self.assertIn("## 目录索引", appendix_text)
        self.assertIn("话题2简介", appendix_text)  # <40 跳过话题也包含 summary_hint
        self.assertIn("第12个话题讨论过程", appendix_text)

        # 清理
        self.assertEqual(pipeline.main(["cleanup", "--upload-dir", str(self.dir), "--include-prompts"]), 0)
        self.assertFalse((self.dir / "1A_noise_chunk_1_msg_ids.json").exists())
        self.assertFalse((self.dir / "1B_chunk_1_session.json").exists())
        self.assertFalse((self.dir / "tmp_prompts").exists())


if __name__ == "__main__":
    unittest.main()
