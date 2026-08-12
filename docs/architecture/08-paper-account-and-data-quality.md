# Paper 账户与数据质量平台

状态：`Implemented baseline`

最后更新：`2026-08-12`

本文是 M6 之后 Paper 产品化与数据质量平台的实现基线。它不改变系统的核心边界：不连接真实券商、不产生真实订单，`LIVE` 始终返回 `LIVE_EXECUTION_NOT_SUPPORTED`。

当前实现以 M6 增量方式落库，数据库迁移为 `20260812_0010_paper_account.py` 和
`20260812_0011_data_quality.py`。旧实验、旧组合版本和旧数据快照保持只读兼容；旧快照
如果尚未完成多源对账，会显示 `unknown` 质量状态，并被 Paper readiness gate 阻断。

## 1. 账户事实与所有权

一个 owner 只有一个活动 Paper 账户，账户初始现金固定为 `200000.0000`。账户状态由 PostgreSQL 事务事实和 Parquet 运行产物共同支持，Redis 只做任务通知和 SSE 唤醒，不保存现金、持仓或账本状态。

以下对象是追加式事实：

- `paper_accounts`：当前账户状态和唯一组合绑定。
- `paper_account_snapshots`、`paper_positions`：交易日账户和持仓快照。
- `paper_orders`、`paper_fills`、`paper_ledger_entries`：订单、成交和资金/持仓分录。
- `paper_reconciliations`：账户守恒核对结果；同一账户和交易日只能有一条。
- `paper_run_schedules`：可选调度配置，默认关闭。

Paper 组合成员必须固定绑定 `strategy_version_id`、已完成的 `source_experiment_id`、运行 `data_snapshot_id` 和目标产物 SHA-256。Worker 不读取“最新实验”，也不在 Python 中重新实现撮合、费用或 T+1。

## 2. Paper 日运行边界

运行唯一业务键为：

```text
paper:{account_id}:{portfolio_version_id}:{trade_date}:{data_snapshot_id}
```

运行顺序为：

```text
已发布且通过质量门禁的快照
  → 固定实验目标
  → Sleeve 合并与组合风控
  → C++ TargetPortfolio / Risk / Order / T+1 Matcher / Fill / Ledger
  → 账户事实持久化
  → 账户对账
```

任何快照质量不通过、成员资格失效、上一交易日未对账或账户守恒失败，运行均 fail-closed，状态为 `blocked`，不为下一交易日创建订单。重复提交使用现有幂等任务机制，不产生第二组订单、成交或账本。

调度由 Worker 内置实现，配置为：

```text
QUANT_PAPER_SCHEDULE_ENABLED=false
QUANT_PAPER_SCHEDULE_TIME=16:30
QUANT_PAPER_TIMEZONE=Asia/Shanghai
```

## 3. 数据质量与发布阻断

`data_reconciliation_runs` 和 `data_reconciliation_findings` 保存不可变的多源对账报告。对账在规范化后的精确值上执行：价格和成交额四位小数、复权因子十位小数、成交量整数、交易状态枚举，证券/交易所/日期按主键精确匹配。

- 关键字段冲突：报告为 `blocked`，快照不能用于 Paper。
- 非关键字段差异：报告为 `warning`，允许发布但必须展示告警。
- 不采用“主源优先”覆盖关键冲突。
- 已发布快照不可修改；修订通过创建新的快照 manifest 完成。

快照自身携带 `quality_status`、`reconciliation_status`、`critical_conflict_count`、`warning_count` 和 `quality_report_hash`。Paper 运行仅接受 `reconciliation_status=passed`；研究与历史回测可继续读取旧快照，但 Web 必须显示其质量状态。

## 4. API 与 CLI

所有路径均带 `/api/v1` 前缀；异步运行仍返回任务链接并复用任务 SSE。账户和数据质量
接口只做 owner 范围内读取或追加式写入，不接受绝对文件路径。

Paper 账户 API：

```text
GET  /api/v1/paper/accounts/current
GET  /api/v1/paper/accounts/{account_id}
GET  /api/v1/paper/accounts/{account_id}/snapshots|positions|orders|fills|ledger|reconciliations
POST /api/v1/paper/accounts/{account_id}/reconcile
GET  /api/v1/paper/accounts/{account_id}/schedule
PUT  /api/v1/paper/accounts/{account_id}/schedule
```

数据质量 API：

```text
POST /api/v1/data/reconciliations
GET  /api/v1/data/reconciliations
GET  /api/v1/data/reconciliations/{reconciliation_id}
GET  /api/v1/data/snapshots/{snapshot_id}/quality
POST /api/v1/data/snapshots/{snapshot_id}/quality/approve
```

任务详情交易点位：

```text
GET /api/v1/experiments/{experiment_id}/trade-points
```

该接口只读取当前实验的订单、成交和拒单产物。信号日来自订单创建日，成交日来自 T+1
撮合结果；同一证券的标记由 Web 叠加到同一数据快照的 K 线上。组合运行和 Paper 运行不
复用单策略实验点位。

命令行对账：

```powershell
uv run quant-data reconcile `
  --dataset daily_bars `
  --primary-version <version> `
  --secondary-version <version> `
  --start-date 2024-01-02 `
  --end-date 2024-12-31
```

## 5. 发布与恢复

数据库变更通过新增 Alembic migration 发布，历史迁移不原地修改。首次部署只创建空 Paper 账户，不回填虚构交易。调度保持关闭，完成至少五次手动运行且全部对账通过后再打开。出现账户或数据质量异常时，关闭调度即可停止新运行；既有账户事实、快照、实验和组合版本保持只读可追溯。

本地服务重启顺序为：依赖服务 → 数据库迁移 → API → Worker → Web。若 Web 的任务详情
出现 `Not Found`，先检查 `http://127.0.0.1:8500/api/openapi.json` 是否包含
`/api/v1/experiments/{experiment_id}/trade-points`；若不存在，说明 8500 端口仍运行旧
API 进程，需要停止旧 `quant-api` 后重新启动，不应删除实验目录或重置数据库。
