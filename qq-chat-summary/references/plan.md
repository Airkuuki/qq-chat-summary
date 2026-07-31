# QQ群聊总结 — 完整设计文档

详细方案见: <project>/.claude/plans/ai-serialized-meadow.md

本文档为Skill运行时参考，记录关键数据结构、算法参数和配置项。

## 数据结构

### 话题（Topic）
```
{
  "topic_id": int,
  "topic_name": str,
  "time_range": str,
  "msg_count": int,
  "participants": [str],
  "heat_score": int (0-100),
  "ai_weight": int (0-100),
  "key_message_ids": [int],
  "summary_hint": str,
  "related_to": int|null,
  "relation_type": "continuation"|"branch"|null,
  "merge_candidate_group": int|null,
  "related_persons": [str]
}
```

### 登记表条目（Ledger Entry）
```
{
  "person": str,
  "field": "身份/职业"|"地域/籍贯"|"学校"|"单位"|"经历/事件"|"技能/特长"|"人际关系",
  "value": str,
  "source_msg_ids": [int],
  "status": "unverified"|"confirmed"|"disputed"|"verified_by_crosscheck"|"discarded",
  "context_confidence": "high"|"medium"|"low"|"unreliable",
  "context_assessment": str,
  "first_seen_stage": str,
  "last_updated_stage": str,
  "notes": str,
  "old_values": [{old_value, corrected_by}],
  "disputed_versions": [{value, source_msg_id, reported_in}],
  "verification_chain": str
}
```
> 完整字段说明和可信度评定标准见 `person-ledger.md`。

### 性格观察（Personality Observation）
```
{
  "person": str,
  "traits": [str],
  "behavior_pattern": str,
  "tone": str,
  "role_in_discussion": "opinion_leader"|"mediator"|"joker"|"questioner"|"info_provider"|"passive_participant",
  "evidence_msg_ids": [int]
}
```

## 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| CHUNK_SIZE | 1000 | 分片模式每片消息数 |
| OVERLAP | 100 | 相邻分片重叠消息数 |
| OVERLAP_RATIO | 0.1 | 重叠比例（优先于OVERLAP） |
| CONTEXT_SAFE_LIMIT | 根据模型调整 | 直接模式阈值 |
| MERGE_AI_WEIGHT_GAP | 30 | continuation话题合并的ai_weight最大差距 |
| BOUNDARY_MATCH_THRESHOLD | 50 | 跨分片话题缝合最低匹配分 |
| LOW_AI_WEIGHT_THRESHOLD | 40 | 低于此值跳过阶段2独立总结 |
| HIGH_AI_WEIGHT_THRESHOLD | 70 | 高于此值做详细总结 |

## heat_score 权重
- 消息密度: 40%
- 参与人数: 30%
- 消息总长度: 20%
- 观点碰撞/争论: 10%

## ai_weight 权重
- 信息密度: 50%
- 讨论完整性: 30%
- 话题独特性: 20%

## 跨分片边界匹配权重
- topic_name相似度: 0-40分
- 参与人重叠率: 0-40分
- 内容衔接检测: 0-20分
