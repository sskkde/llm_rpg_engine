# MVP 监督修复与验收证据索引

本文件是固定索引，不是通过声明；子代理交付源码、静态解析或一次构建成功均不能代替完整验收。

- [批准的 MVP 计划](<../.omo/plans/mvp-playable-authoring-closure.md>)仍是需求基线，未变更冻结时序、预算或真实模型授权要求。
- [当前监督修复结论与剩余边界](<../.omo/evidence/mvp-repair/20261027T030559Z/report.md>)按实际远端退出码、收集数量、跳过分类及前后源码哈希更新。
- [机器可读状态和证据批次](<../.omo/evidence/mvp-repair/20261027T030559Z/state.json>)记录源码边界与任务状态。
- [首次实施报告](<../docs/mvp_closure_status_2026-10-27.md>)已标为历史自述，不再将其“W0–W6 全部完成并验证”作为结论。
- [验收脚本操作说明](<../docs/mvp_acceptance_runner.md>)区分静态构建、冷启动后的运行验收和必须另外授权的真实调用；不得在运行中的 Next 进程下覆盖构建产物或伪造通过。

## 证据要求

所有测试、构建、数据库操作及浏览器 QA 只在已明确授权的远端测试主机执行。源码含未提交改动，排除凭据、依赖、缓存与数据卷；每批冻结输入并复核远端执行前后哈希。SQLite/mock 与真实 PostgreSQL 分别验证，专用 PG 必需门禁不能跳过。历史 Jest 跳过项只允许命中[历史提交实际测得的精确名单](<../scripts/mvp_historical_skips.json>)，不得以总数限额掩盖新增跳过。

历史 schema2→bundle1/rules1 兼容性使用从提交 249b0c3 独立生成的[黄金产物](<../backend/tests/fixtures/legacy_bundle1_249b0c3.json>)，并通过[黄金回归](<../backend/tests/unit/test_mvp_historical_codec.py>)校验，不以当前实现自算预期代替历史基线。

## 未授权范围

本轮修复不等于 W7 真实模型验收或 W8 生产发布。真实调用仍须明确预算/冻结费率/账户授权、模型可用性验证、十局脚本与原始失败请求统计、人工质量复核。当前费用上界仅支持明确核验的 `gpt-4o-2024-08-06` 快照；该模型已标弃用，未验证实际 API 可用性。不得据 mock、静态预检或 `pending-review` 推导真实费用、P95 或发布通过。
