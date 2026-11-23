# `content_v1` 引擎规则 3 版本合同（source 4 / bundle 3 / rules 3）

> **状态：R1 冻结契约，先于实现落盘。** 本文件是“Quest/PlotBeat 最小生产消费闭环”的规范来源；实现、内容版本与测试断言必须与本文一致。与[阶段四内容能力规范 v1](phase4-content-v1-spec.md)冲突时以本文为准（仅限 rules 3 相关部分）。基线源码：`58b044c2e817a38d93a54cb03a91b9f5644e855d`。

---

## 0. 目的与边界

阶段四规范 §1.5 已声明 `Quest`（玩家到达指定 Location 完成步骤、无奖励）与 `PlotBeat`（受限 trigger + 仅 `flag_set`）是内容能力的一部分，但 bundle 2 / rules 2 的解释器只收录这两类 section、**从未执行**。本版本给它们最小的正式执行语义，同时保证：

- 旧 source 2/3 的编译、hash、解释行为**逐字节不变**；
- 已发布旧版本实例**不因代码升级而开始执行**原本未执行的对象；
- 不新建第二套剧情提交器，仍经 `execute_turn_service` 的同一 UoW；
- 不引入奖励、分支、任意脚本或通用任务框架。

## 1. 版本对与分派（冻结）

| 标识 | 常量 | 值 | 载体 |
|---|---|---|---|
| 包 schema 版本 | `PACK_SCHEMA_VERSION_V4` | `4` | `pack.yaml: schema_version` |
| bundle schema 版本 | `BUNDLE_SCHEMA_VERSION_V3` | `3` | runtime bundle / SPV 伴生字段 |
| 引擎规则版本 | `ENGINE_RULES_VERSION_V3` | `3` | 参与 runtime hash |
| 会话运行态 schema | `CONTENT_RUN_STATE_SCHEMA_VERSION_V3` | `3` | `session_states.global_flags_json["__content_simulation"]` |

冻结映射（不得隐式 default）：

| source schema | bundle | rules |
|---|---|---|
| 2 | 1 | 1 |
| 3 | 2 | 2 |
| 4 | 3 | 3 |

- 未知或损坏的 schema/版本对 → `CONTENT_PACK_SCHEMA_UNSUPPORTED` / `CONTENT_SCHEMA_UNSUPPORTED`，**不回退** legacy，不改绑 latest。
- rules 3 会话的运行态必须是 schema 3；schema 1/2 运行态与 rules 3 绑定不匹配 → `CONTENT_RUN_STATE_CORRUPT`，不猜测、不修补。
- 旧 source 2/3 的 canonical 编译产物与 hash 输入不变：section 列表沿用 `_V3_BUNDLE_SECTIONS`（source 4 与 source 3 相同），只有 `(bundle, rules)` 常量进入 hash 载荷。

## 2. 新增可执行对象（仅 rules 3）

### 2.1 Quest

- 数据：`quests[]`，每 quest 有序 `steps[]`，每步 `{id, location_id}`；`location_id` 必须是本包已发布 Location。
- 语义：**按声明顺序**推进。玩家一次 `move` 的完成步骤 `applied`（真实到达目标地点）后，若该 quest 的下一个未完成步骤 `location_id` 等于玩家当前地点，则该步骤完成；每次到达最多推进一个步骤。
- 不推进的情形：移动被拒绝（`blocked`）、被中断（`cancelled` / `action_interrupted`）、同 tick 竞争失败、到达非声明地点、该步骤已完成。
- 全部步骤完成后 quest 标记完成。**无奖励、无物品、无知识、无 flag、无终局副作用**；不写 `SessionQuestState`/`QuestTemplate` 旧表。
- 事件：`quest_step_completed`（公开，payload `{"quest":..., "step":..., "step_index":..., "tick":...}`）与 `quest_completed`（公开，payload `{"quest":..., "tick":...}`）。
- 状态回写：运行态 `quest_progress{quest_id: [按序完成的 step_id]}`；`delta.path = quest.<quest_id>.<step_id>`，`operation=set`，`visibility_scope=player_visible`。

### 2.2 PlotBeat

- 数据：`plot_beats[]`，`trigger ∈ {on_time_crossed(due_tick, phase), on_action_completed(action, actor, location?)}`，`action` 仅限已授权的 `move/idle/inspect/talk/take/use`；`effects` 仅 `flag_set`，flag 必须已在 `initial_state.flags` 声明。
- 时间触发：编译为 `plotbeat:<beat_id>@<due_tick>` 步骤，phase 取触发器声明（默认 ENV），`actor_code="world"`，与 rules 3 的规则步骤共用同一队列与稳定排序 `(tick, phase, actor, step_key)`。
- 动作触发：玩家/NPC 动作完成步骤中，与 `on_action_completed` 规则同一处派生同样形式的步骤；`location` 参与匹配。
- 执行：每个 beat 每会话至多执行一次（按 `beat_id`）。执行时写声明的 flag，并在同一步骤发出 `plot_beat_fired` 标记事件。
- `plot_beat_fired` 的可见性（保守、默认不泄漏）：
  - `revealed` → 公开；
  - `conditional` → 仅当该 beat 由 `on_action_completed`、且**该动作的实际发生地点**（派生步骤携带的 occurrence 地点，不是推进结束后的状态）等于玩家当前位置，或 actor 为 `player` 时公开，其余私有；
  - `hidden` → 恒为私有。
- 边界：规则效果里的裸 `item_transfer` 不是动作完成事件（rules 2 语义即如此），不会触发 `on_action_completed` beat；只有真正的 NPC 动作步骤（移动/等待/取得/使用完成）才算。
- 状态回写：运行态 `plot_beats_fired{beat_id: tick}`；重复触发返回 `cancelled/already_fired`，不重复写 flag、不重复发事件。

## 3. 运行态 schema 3（严格 codec）

在 schema 2 基础上增加两个键，其余键与 schema 2 **逐字节一致**：

```json
{
  "schema_version": 3,
  "profile_id": "content_v1",
  "binding_hash": "<64 hex>",
  "engine_rules_version": 3,
  "logical_tick": 0,
  "next_event_seq": 0,
  "rules_fired": {"<rule>@<occurrence>": "<tick>"},
  "flags": {},
  "route_overrides": {},
  "pending_steps": [],
  "subject_knowledge": {"player": ["<lore_id>"]},
  "outcome": null,
  "quest_progress": {"<quest_id>": ["<step_id>"]},
  "plot_beats_fired": {"<beat_id>": 0}
}
```

拒绝规则：未知键、错误类型、未声明 quest/step/beat、步骤顺序与声明序不符、`plot_beats_fired` 的 tick 非整数或为负，均 `CONTENT_RUN_STATE_CORRUPT`。`engine_rules_version` 只接受 1、2、3；其他值（如伪造的 4）一律拒绝，绝不映射到最近的 schema。旧 schema 1/2 不做回填、不清洗。

## 4. 公开投影（owner-only）

- 玩家自己的 `GET /sessions/{session_id}/action-affordances` 增加只读 `quests` 字段：`[{id, name, steps:[{id, name?, completed}], completed}]`，按声明顺序，仅来自该会话绑定版本的编译结果与运行态；不返回 `plot_beats_fired`、隐藏 beat、隐藏 Lore、计划或初始信念。
- 事件可见性完全由引擎在发生时冻结（`visibility_scope` / `public_payload_json`），投影不重新推导。
- 既有 `player_quests` 路由是旧 `SessionQuestState` 任务日志，不属于本版本消费证据，不因本版本改变。

## 5. 拒绝条件（导入期/绑定期，fail-closed）

- quest 步骤引用未知 Location；quest/step/beat id 非法或重复；beat 引用未声明 flag；beat effect 不是 `flag_set`；beat trigger 类型/字段超出封闭集；`visibility` 非法。
- rules 3 会话绑定 bundle 3 之外的版本、运行态 schema 不匹配、未知运行态键。
- 任何“未知即忽略”的实现都视为缺陷：未知字段必须报错。

## 6. 兼容与回归要求

- source 2/3 的 canonical bundle 与 hash 黄金不变（`test_mvp_contracts` 的 schema 2/3 两条断言保持成立，schema 3 断言改为对同一内容的显式降级编译）。
- 样章 `qingyun_trial_mvp` 升为 `schema_version: 4`、`version: 1.1.0`：tick 9 竞争者取牌、tick 12 阵法异常与中断、tick 17 协助后成功、tick 40 截止失败等既有轨迹不变。
- bundle 2 / rules 2 的实例继续不执行 quest/plot beat；证明方式为同一内容降级到 schema 3 后仍不产生 `quest_*`/`plot_beat_*` 事件与运行态键。

## 7. 非目标

通用任务框架、奖励/经验/物品发放、任务放弃/失败态迁移、任意条件或效果、跨版本任务继承、剧情分支/回滚、UGC、实时后台世界。
