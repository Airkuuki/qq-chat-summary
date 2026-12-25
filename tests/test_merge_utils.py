import sys
import unittest
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent.parent / "qq-chat-summary" / "assets"
if str(ASSETS_DIR) not in sys.path:
    sys.path.insert(0, str(ASSETS_DIR))

import merge_utils as mu  # noqa: E402


class TestMergeUtils(unittest.TestCase):
    def test_remap_chunk_topic_ids_remaps_only_within_chunk(self):
        chunk_topics = [
            {"topic_id": 1, "topic_name": "A", "related_to": None, "relation_type": None},
            {"topic_id": 2, "topic_name": "B", "related_to": 1, "relation_type": "branch"},
            {"topic_id": 3, "topic_name": "C", "related_to": 99, "relation_type": "continuation"},
        ]
        remapped, next_tid = mu.remap_chunk_topic_ids(chunk_topics, start_tid=10, chunk_id=2)
        self.assertEqual(next_tid, 13)
        self.assertEqual([t["topic_id"] for t in remapped], [10, 11, 12])
        self.assertEqual(remapped[1]["related_to"], 10)
        self.assertIsNone(remapped[2]["related_to"])
        self.assertEqual(remapped[2]["unmapped_related_to"], 99)

    def test_merge_related_topics_keeps_orphans_and_cycles_sorts_and_remaps_branch(self):
        topics = [
            {
                "topic_id": 20,
                "topic_name": "晚话题",
                "time_range": "2026-07-27 14:00:00 ~ 2026-07-27 14:30:00",
                "msg_count": 10,
                "participants": ["甲"],
                "heat_score": 50,
                "ai_weight": 60,
                "msg_ranges": [[100, 109]],
                "related_to": None,
                "relation_type": None,
            },
            {
                "topic_id": 1,
                "topic_name": "早话题",
                "time_range": "2026-07-27 09:00:00 ~ 2026-07-27 09:20:00",
                "msg_count": 10,
                "participants": ["甲", "乙"],
                "heat_score": 60,
                "ai_weight": 70,
                "msg_ranges": [[1, 10]],
                "related_to": None,
                "relation_type": None,
            },
            {
                "topic_id": 2,
                "topic_name": "早话题续",
                "time_range": "2026-07-27 10:00:00 ~ 2026-07-27 10:10:00",
                "msg_count": 10,
                "participants": ["乙", "丙"],
                "heat_score": 80,
                "ai_weight": 75,
                "msg_ranges": [[11, 20]],
                "related_to": 1,
                "relation_type": "continuation",
            },
            {
                "topic_id": 3,
                "topic_name": "分支讨论",
                "time_range": "2026-07-27 10:15:00 ~ 2026-07-27 10:20:00",
                "msg_count": 5,
                "participants": ["丙"],
                "heat_score": 40,
                "ai_weight": 50,
                "related_to": 2,  # 指向被合并掉的续话题 2
                "relation_type": "branch",
            },
            {
                "topic_id": 4,
                "topic_name": "孤儿续话题",
                "time_range": "2026-07-27 11:00:00 ~ 2026-07-27 11:10:00",
                "msg_count": 5,
                "participants": ["甲"],
                "heat_score": 30,
                "ai_weight": 45,
                "related_to": 999,
                "relation_type": "continuation",
            },
            {
                "topic_id": 5,
                "topic_name": "环A",
                "time_range": "2026-07-27 12:00:00 ~ 2026-07-27 12:05:00",
                "msg_count": 3,
                "participants": ["甲"],
                "heat_score": 20,
                "ai_weight": 40,
                "related_to": 6,
                "relation_type": "continuation",
            },
            {
                "topic_id": 6,
                "topic_name": "环B",
                "time_range": "2026-07-27 12:06:00 ~ 2026-07-27 12:10:00",
                "msg_count": 3,
                "participants": ["乙"],
                "heat_score": 20,
                "ai_weight": 40,
                "related_to": 5,
                "relation_type": "continuation",
            },
        ]

        merged, summary = mu.merge_related_topics(topics)
        # 7 个话题合并 1 对 (1+2)，剩余 6 个，孤儿和成环均未丢失
        self.assertEqual(summary["total_topics_after"], 6)
        names = [t["topic_name"] for t in merged]
        self.assertEqual(names, ["早话题", "分支讨论", "孤儿续话题", "环A", "环B", "晚话题"])
        self.assertEqual([t["topic_id"] for t in merged], [1, 2, 3, 4, 5, 6])
        # 早话题合并了 msg_ranges、保持了参与者顺序并计算了加权热度
        self.assertEqual(merged[0]["msg_ranges"], [[1, 20]])
        self.assertEqual(merged[0]["participants"], ["甲", "乙", "丙"])
        self.assertEqual(merged[0]["heat_score"], 70)
        # 分支话题原指向 topic 2，应重映射为合并后主话题 topic 1
        self.assertEqual(merged[1]["related_to"], 1)
        decisions = {entry["decision"] for entry in summary["merge_log"]}
        self.assertTrue({"merged", "orphan_kept", "cycle_broken"} <= decisions)

    def test_merge_ledger_deltas_conflict_unmatched_and_disputed_guard(self):
        v1 = [
            {"person": "张三", "field": "学校", "value": "A大", "source_msg_ids": [1], "status": "unverified", "notes": ""},
            {"person": "李四", "field": "职业", "value": "前端", "source_msg_ids": [2], "status": "disputed", "notes": ""},
        ]
        deltas = [
            {
                "additions": [
                    {"person": " 张三 ", "field": "学校", "value": "B大", "source_msg_ids": [10]},
                    {"person": "王五", "field": "地域", "value": "上海", "source_msg_ids": [11]},
                ],
                "confirmed": [
                    {"person": "不存在", "field": "学校", "match_source_msg_id": 12},
                ],
                "corrections": [
                    {"person": "李四", "field": "职业", "new_value": "后端", "correction_source_msg_id": 13, "reason": "口误"},
                ],
                "disputes": [],
            }
        ]
        v2, stats = mu.merge_ledger_deltas(v1, deltas)
        self.assertEqual(stats["entries_added"], 1)
        self.assertEqual(stats["entries_add_disputed"], 1)
        self.assertEqual(stats["entries_unchanged"], 0)
        self.assertEqual(len(stats["unmatched_deltas"]), 1)

        zs = next(e for e in v2 if e["person"] == "张三")
        self.assertEqual(zs["status"], "disputed")
        self.assertEqual(zs["disputed_versions"][0]["value"], "B大")

        ls = next(e for e in v2 if e["person"] == "李四")
        # 原为 disputed 时不应被 correction 强行覆盖为 confirmed
        self.assertEqual(ls["status"], "disputed")
        self.assertEqual(ls["value"], "前端")
        self.assertEqual(ls["disputed_versions"][0]["value"], "后端")
        self.assertFalse(ls["notes"].startswith(" | "))

    def test_compute_chunk_ranges_avoids_redundant_tail(self):
        self.assertEqual(mu.compute_chunk_ranges(1000, 1000, 100), [(0, 1000)])
        self.assertEqual(mu.compute_chunk_ranges(1200, 1000, 100), [(0, 1000), (900, 1200)])
        self.assertEqual(mu.compute_chunk_ranges(0, 1000, 100), [])


if __name__ == "__main__":
    unittest.main()
