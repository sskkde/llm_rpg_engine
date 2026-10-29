# MVP 落地实施状态报告(2026-10-27)

依据[实施计划](<../.omo/plans/mvp-playable-authoring-closure.md>)。**本文以下保留首次实施自述，不是当前验收结论；后续审计已否决原“W0–W6 全部完成并验证”的声明。** 原始自述已[单独留档](<../.omo/evidence/mvp-repair/20261027T030559Z/status-report-before-supervision.md>)。监督修复状态与远端复测结果，以[源码绑定的监督状态及原始日志](<../.omo/evidence/mvp-repair/20261027T030559Z/state.json>)为准；历史计数不可替代本轮证据。W7 真实模型验收与 W8 最终收口均未验收通过，未擅自启动付费调用或生产部署。

## 1. 实施范围与对应波次

| 波次 | 状态 | 说明 |
|---|---|---|
| W0 环境核实 | 完成 | 远端已批准的测试主机，项目位于远端仓库根目录;专用测试库容器 `phase1-pg-test`(127.0.0.1:55432);该机无 llm_rpg 生产服务运行;新建 `backend/.venv` 并安装依赖 |
| W1 契约与红灯 | 完成 | 红灯以测试先行落盘:`test_mvp_contracts.py`、`test_mvp_cognition.py`、`test_mvp_turn_runtime.py`、`test_mvp_authoring.py` |
| W2 版本化内核与认知 | 完成 | schema 3 → bundle 2 / rules 2;迁移 `027_mvp_authoring_and_cognition.py`;知识/信念/终局闭环 |
| W3 数据库草稿与原子发布 | 完成 | `content_authoring_drafts` 表 + revision CAS + 校验零写 + 单 UoW 发布核心 |
| W4 回合接入/deadline/费控 | 完成 | 结构化动作(v2 指纹)、服务器时长、终局只读拒绝、turn-status、事实提交 deadline、成本预留账本 |
| W5 Web 闭环 | 部分完成 | 玩家页 NPC 改走玩家地点接口、待确认 key 持久化 + turn-status 恢复、前端类型/单测/构建全绿。**作者管理页 UI 未实现**(后端 6 个 `/admin/content-drafts*` 接口已就绪) |
| W6 样章与全量自动化 | 完成 | `content_packs/qingyun_trial_mvp/`(schema 3)按 §4 冻结时序落盘;五条轨迹在内核层全部按表定 tick 通过;既有两包回归通过 |
| W7 真实试玩/性能/费用 | 未开始 | 需要真实模型 key、冻结费率与预算授权;`core/cost_ledger.py` 与 provider 接线已就位(设 `COST_LEDGER_PATH` 等 env 生效) |
| W8 收口交付 | 未开始 | 依赖 W7 |

## 2. 关键实现点(与计划条款对应)

- **版本对(§3.1)**:`_SCHEMA_VERSION_PAIRS = {2:(1,1), 3:(2,2)}`(`content/compiler.py`);`compute_runtime_hash` 参数化,默认即旧 v1 语义;旧包哈希由独立重建哈希输入的测试钉死(`test_schema2_packs_still_compile_to_bundle1_rules1`)。
- **受限 DSL(§3.2)**:条件 `knowledge_has`/`belief_is`,效果 `knowledge_reveal`/`belief_correct`/`outcome_set`;`on_action_completed` 扩展到 inspect/talk/take/use;编译期对 lore/claim/reason 全部闭集校验,未知特性拒绝。
- **动作与时长(§3.3)**:wire contract 3(`wait` 严格整数 1–60、`take`/`use` 指定物品);移动读版本路线 `travel_ticks`,交谈/取得/使用各 1 分钟,公告观察 1、档案调查 2(interaction 声明);take/use/talk/inspect 均为可取消完成步生效;tick 9 竞争(ITEM 相位先于玩家完成步)、tick 12 中断、tick 40 ENV 优先截止均已由轨迹测试钉死。
- **终局(§3.3)**:首个 `outcome_set` 生效,后续 no-op;终局后新回合在认领前只读拒绝(`StoryEndedError`,409);deadline 规则携带 interrupt 实现"实际停于 40、同刻截止胜"。
- **认知与持久化(§3.4)**:`NPCBeliefModel` 为结构化信念唯一持久源(新增 nullable `content_claim_ref`/`content_value_json`/`source_game_event_id` FK + `(session,npc,claim)` 唯一约束);开局信念在实例创建事务落库(GameEvent FK 为 NULL);纠正必须玩家持有证据 lore 且 NPC 存活同地,失败整组不生效;事件先写、信念 upsert 同一 UoW;运行态 schema 2 增补 `subject_knowledge`/`outcome`,信念不入 flags。
- **草稿与发布(§3.5)**:1 MiB/深度/节点预算;`PUT` 带 `expected_revision`,陈旧 409 不覆盖;校验零业务写;发布锁定草稿→复验 revision→共享 `publish_pack_files` 核心(文件导入与草稿同路径)→不可变 SPV+World;同内容幂等、同版异容 409。
- **恢复与截止(§3.6)**:`GET /game/sessions/{id}/turn-status?idempotency_key=…` owner-only 只读;claim 新增 nullable `fact_deadline_at`(受理+90s,仅新 profile);心跳钳制不越过事实 deadline;最终 CAS 用数据库时钟再验;新 profile 回合预算 115s(`TURN_CONTENT_BUDGET_SECONDS`),旧 600s 不变。
- **费控(§3.7)**:`core/cost_ledger.py` 单文件账本,fcntl 跨进程锁+原子替换+fsync;dispatch 前按硬输入上界+最大输出×冻结费率预留(`COST_LEDGER_*` env);usage 未知保留全额;余额不足拒绝调用。**未启动任何付费调用。**

## 3. 迁移 027(纯增量)

新表 `content_authoring_drafts`;`story_package_versions.engine_rules_version`;`npc_beliefs` 三列+唯一约束;`turn_transactions.fact_deadline_at`。全部 nullable/新增,不改写既有数据。**远端专用 PG 上的 `alembic upgrade head` 验证尚未执行**(需专用 `PHASE1_TEST_DATABASE_URL` 注入;SQLite 建表路径经 pytest 覆盖)。

## 4. 测试证据(远端已批准的测试主机,SQLite/mock 模式)

| 套件 | 结果 |
|---|---|
| `tests/unit`(全量) | **2314 passed, 1 skipped** |
| `tests/integration`(全量) | **1618 passed, 43 skipped, 0 failed**(修正 2 处环境/断言后) |
| MVP 新增四个测试文件 | **27 passed**(含五条 §4 轨迹) |
| `frontend`: `tsc --noEmit` | **通过(exit 0)** |
| `frontend`: jest 全量 | **339 passed, 89 skipped, 0 failed** |
| `frontend`: `npm run build` | **通过(exit 0,生产构建)** |

skip 项说明:integration 43 项 skip 全部为需要专用 PG(`PHASE1_REQUIRE_POSTGRES`)或外部条件的既有历史 skip;本轮新增关键链路无 skip/xfail。

本轮修正的既有测试(非降低标准):`test_migration_head_is_026`→`027`(迁移头推进);`test_required_endpoints_exist`(FastAPI 0.162 新增 `_IncludedRouter` 路由对象,枚举加 `hasattr(path)` 防御)。

## 5. 已知边界与未闭合项(不冒充完成)

1. **Quest/PlotBeat 运行时消费**:经生产路径核实,content_v1 运行时**没有** quest/plot-beat 消费器(编译与物化存在,推进不存在)。样章包含两者作为编译正例,但本章不依赖其运行时行为——主目标/终局全部由 rules 驱动。补齐消费器需另批。
2. **作者管理页 UI 未做**:后端 `/admin/content-drafts*` 六接口可用(curl/脚本),React 作者界面(表单+JSON 规则编辑+冲突提示+发布确认)待 W5 补齐。
3. **PG 必需项验证未跑**:`PHASE1_TEST_DATABASE_URL` 凭据未在本会话注入,迁移与 PG 全量按计划留待获批运行(命令见计划 §7)。
3. **W7 前置未备**:真实模型评分规则/10 条脚本未冻结(计划要求 W1 固定,本轮仅完成工程红灯);费率/汇率未核实;付费调用零次。
4. **E2E 四设备**:未新增 MVP E2E spec;playwright 外部生产构建服务器模式未实现。
5. **预算账本与 LLM 修复重试**:账本已在 `LLMService.generate` 主路径接线;repair/stream 路径与并发崩溃用例尚未覆盖。

## 6. 复现命令(远端)

```bash
ssh <approved-test-host>
cd <repository-root>/backend
APP_ENV=testing env -u DATABASE_URL -u PHASE1_TEST_DATABASE_URL -u PHASE1_REQUIRE_POSTGRES \
  .venv/bin/python -m pytest tests/unit tests/integration -q -p no:warnings
# PG 必需项(需专用库 URL 注入后执行):
# APP_ENV=testing DATABASE_URL="$PHASE1_TEST_DATABASE_URL" PHASE1_REQUIRE_POSTGRES=1 .venv/bin/python -m pytest -q
cd ../frontend && npx tsc --noEmit && NODE_ENV=development npx jest --runInBand --passWithNoTests=false && npm run build
```

## 7. 下一步(须另行授权)

1. W5 收尾:作者管理页 UI + MVP E2E。
2. PG 专用库全量 + `alembic upgrade head` 验证。
3. W1 补课:冻结 10 条真实试玩脚本与评分规则、费率/汇率核实。
4. W7:配置 `COST_LEDGER_*` 后按计划顺序执行受控冒烟与 10 次真实试玩(预算 ≤100 元,另批授权)。
