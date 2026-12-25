# 性格分析 — 约束和格式

## 约束

1. 性格特征必须基于具体言论推断，每项 trait 必须有 evidence_msg_ids 锚定
2. 不得基于昵称/头像推断性格
3. 不得使用星座、MBTI、血型、生肖等外部归类体系
4. 如果某人在≥2个话题中出现且性格观察一致，描述可以更确定
5. 如果只有1个话题的数据，标注"[样本量=1]"
6. 噪音消息不参与性格观察

## 输出格式（阶段2每个话题）

```json
{
  "personality_observations": [
    {
      "person": "发言人昵称",
      "traits": ["幽默", "严谨", "热心", "毒舌"],
      "behavior_pattern": "习惯用反问句表达质疑（≤30字）",
      "tone": "轻松调侃 | 严肃认真 | 情绪激动",
      "role_in_discussion": "opinion_leader | mediator | joker | questioner | info_provider | passive_participant",
      "evidence_msg_ids": [12, 45]
    }
  ]
}
```

## 阶段2.5 性格审计

- 同一trait在≥2个话题中独立观察到 → "consistent"
- 同一人矛盾trait → "conflicting"
- 仅1个话题出现 → "single_observation"
- 基于昵称/头像推断的 → "invalid" 并废弃

## 阶段3 性格分析输出格式

按发言人聚合：
a) **性格标签**：汇总 traits，consistent_traits 优先，single_observation 标注"[样本量=1]"
b) **典型行为模式**：汇总 behavior_pattern
c) **讨论角色倾向**：统计 role_in_discussion 分布
d) **语气特点**：汇总 tone
e) **性格画像**：多话题数据（≥2 个话题）写 3–5 句话综合描述；单话题数据写 2–3 句话并标注"[样本量=1]"。每条描述必须有 evidence_msg_ids 锚定
