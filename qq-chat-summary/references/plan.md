# QQ群聊总结 — 完整设计文档

详细方案见: <project>/.claude/plans/ai-serialized-meadow.md

本文档为Skill运行时参考，记录关键数据结构、算法参数和配置项。

## 数据结构

### 消息（NormalizedMessage）
```
{
  "msg_id": str,
  "global_id": int,        // 过滤排序后分配的全局连续编号（1..N）
  "timestamp": str,
  "timestamp_local": str,  // 保留原消息自带时区偏移
  "sender_uid": str,
  "sender_uin": str,
  "sender_name": str,
  "content_text": str,
  "content_type": str,
  "is_recalled": bool,
  "is_system": bool,
  "mentions": [str],
  "reply_to": str|null,
  "resources": [{type, filename, url}]
}
```

### 话题（Topic）
```
{
  "topic_id": int,
  "topic_name": str,
  "time_range": str,
  "msg_ranges": [[int, int]],  // 全局编号闭区间列表（阶段2精确切片依据）
  "msg_ids": [int],            // 可选，严重交错时直接给精确全局编号列表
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
| `LOW_AI_WEIGHT_THRESHOLD` | 40 | 低于此值跳过阶段2独立总结 |
| `HIGH_AI_WEIGHT_THRESHOLD` | 70 | 高于此值做详细总结 |
| `STAGE2_BATCH_MAX_MESSAGES` | 2000 | 阶段2单批总消息上限（未超则仅1个子代理顺序处理；`0` 表示强制单代理不拆批） |
| `include_recalled` | `False` | 默认跳过撤回消息并在 `recalled_count` 中统计 |

## heat_score 权重
- 消息密度: 40%
- 参与人数: 30%
- 消息总长度: 20%
- 观点碰撞/争论: 10%

## ai_weight 打分标准（锚点化三维打分 + 加权求和）

```
ai_weight = 信息密度分 × 0.5 + 讨论完整性分 × 0.3 + 话题独特性分 × 0.2
```

每维先独立打 0-100 分，按下方锚点对照打分，再加权求和。各档上限含、下限不含（如"0-20"含20不含0）。

### 信息密度（权重50%）——话题里有多少实质信息
- 0-20：纯寒暄/表情/刷屏，无实质内容
- 20-40：零星信息（1-2个事实/观点）
- 40-60：有实质讨论（3-5个信息点：事实、观点、数据、具体细节）
- 60-80：信息密集（5个以上信息点 + 观点碰撞 + 具体细节）
- 80-100：极高密度（大量事实/决策/待办/数据，如完整创作构思、事件复盘）

### 讨论完整性（权重30%）——是否有头有尾、有结论
- 0-30：无起因、无发展，被截断或随意切入
- 30-60：有起因和发展，但无结论/无收尾
- 60-80：有起因 + 发展 + 阶段性结论/决议（即使创作/事件未完全定稿，但脉络清晰）
- 80-100：完整闭环（起因 → 讨论 → 结论/决议 → 待办/行动）

### 话题独特性（权重20%）——是否区别于日常寒暄
- 0-30：日常问候/无主题漂移/纯闲聊
- 30-60：半闲聊半实质（有话题但浅）
- 60-80：明确主题/事件
- 80-100：独特事件/问题讨论（明显区别于日常，如深度创作、特定领域探讨）

### 打分示例（真实群聊话题）
| 话题 | 信息密度 | 完整性 | 独特性 | ai_weight | 档位 |
|------|---------|--------|--------|-----------|------|
| 东方同人创作构思（完整历史节点+结构+伏笔） | 85 | 65 | 90 | 80 | 详细（≥70）|
| 测试AI搜索+哲学UP主（掺玩梗谜语） | 50 | 65 | 60 | 57 | 标准（40-69）|
| 网络梗二创接龙（藏个人线索但无实质讨论） | 30 | 30 | 25 | 29 | 跳过（<40）|
