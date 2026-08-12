# 核心接口与公共约定

本文定义架构契约，不是里程碑 0 的业务代码。后续实现可以调整语法细节，但不能在没有 ADR 的情况下改变所有权、时点或精度语义。

## 1. 接口版本原则

- REST 路径使用主版本 `/api/v1`；兼容字段只新增，不悄悄改变语义。
- Parquet Schema 使用 `<dataset>/<major.minor>`；破坏性变更提升 major 并提供显式迁移。
- C++ ABI 不作为仓库外公共承诺；Python 绑定以包版本和契约测试保证兼容。
- 任务、数据版本、策略版本和实验均使用不可变 ID。可读名称不是主键。

## 2. Python 数据源接口

概念接口：

```python
class MarketDataProvider(Protocol):
    @property
    def provider_id(self) -> str: ...

    def capabilities(self) -> ProviderCapabilities: ...

    def get_instruments(
        self, as_of_date: date | None = None
    ) -> DataBatch[InstrumentRecord]: ...

    def get_trade_calendar(
        self, exchange: Exchange, start_date: date, end_date: date
    ) -> DataBatch[TradeCalendarRecord]: ...

    def get_daily_bars(
        self, instruments: Sequence[InstrumentId],
        start_date: date, end_date: date
    ) -> DataBatch[DailyBarSourceRecord]: ...

    def get_adjustment_factors(...) -> DataBatch[AdjustmentFactorRecord]: ...
    def get_trading_status(...) -> DataBatch[TradingStatusRecord]: ...
    def get_price_limits(...) -> DataBatch[PriceLimitRecord]: ...
    def get_corporate_actions(...) -> DataBatch[CorporateActionRecord]: ...
```

约束：

- `capabilities()` 明确接口支持度、覆盖市场、频率、时间范围和权限限制；不支持时返回结构化 `UNSUPPORTED_CAPABILITY`，不得返回空数据冒充成功。
- Provider 输出来源字段和采集元数据，由 Pipeline 映射到标准 Schema。
- Provider 负责限速、超时和可重试错误分类，不负责发布数据版本。
- 策略和 Web 不得导入具体 AKShare/Tushare Provider。

## 3. 策略契约

```python
class Strategy(Protocol):
    def initialize(self, context: StrategyInitializationContext) -> None: ...

    def on_after_close(
        self, context: ReadOnlyStrategyContext
    ) -> TargetPortfolio: ...

    def finalize(self, context: StrategyFinalizationContext) -> None: ...
```

`ReadOnlyStrategyContext` 仅提供：

- 当前交易日及当日收盘事件时间。
- 请求中锁定的数据版本、股票池和策略参数。
- 截至当前时点可见的真实/研究行情、因子、账户只读快照和历史信号。
- 明确的窗口查询，不允许无界加载全市场全部历史。

`TargetPortfolio` 包含目标现金权重、证券目标权重或数量、可选解释标签和信号 ID。策略不得直接创建成交、修改现金或跳过风险模块。

引擎必须拒绝以下行为：

- 读取 T 日之后的数据或按财报所属期提前读取公告。
- 输出重复证券、负的多头目标、非法权重或非有限数值。
- 在多头现货 MVP 中请求卖空、融资或不可支持的资产。

自由模式策略可以访问本地资源，但必须运行在独立 Worker，保存代码和依赖快照，并在 Web 上标记“非受控”。其结果不能自动升级为模拟交易策略，除非通过单独审批状态。

## 4. BacktestRequest

最小线协议示例：

```json
{
  "request_schema_version": "1.1",
  "data_snapshot_id": "immutable-snapshot-id",
  "strategy_snapshot": {
    "name": "sma_20_60",
    "version": "1.0",
    "code_sha256": "...",
    "parameters": {"short_window": 20, "long_window": 60}
  },
  "universe": ["510300.SSE"],
  "start_date": "YYYY-MM-DD",
  "end_date": "YYYY-MM-DD",
  "execution_rule_version": "cn-2024-v1",
  "fee_version": "cn-2024-v1",
  "slippage": {"buy": "0.0000000000", "sell": "0.0000000000"},
  "max_participation_rate": "0.0500000000",
  "risk_config": {},
  "initial_cash": "200000.0000",
  "random_seed": 0
}
```

金额、小数和权重在 JSON 中使用十进制字符串，避免浏览器/JavaScript 二进制浮点数破坏精度。API 校验后转换为定点领域类型。

## 5. BacktestResult 与实验产物

引擎返回的实际形状（`quant.backtest.BacktestResult`）：

```json
{
  "experiment_id": "immutable-id",
  "deterministic_result_hash": "64-hex",
  "metrics": {
    "total_return": "0.000000",
    "annualized_return": "0.000000",
    "max_drawdown": "0.000000"
  },
  "artifact_directory": "artifacts/experiments/<id>"
}
```

复现信息（git SHA、生产者代码哈希、环境锁哈希、引擎版本）不在此载荷中：Worker 封存时
写入 PostgreSQL `experiments` 列，`engine_version` 同时记录于原生 manifest；
重放与归档记录分别存于 `experiment_replays`、`experiment_archive_attempts`。
`deterministic_result_hash` 由引擎对
`request + data_snapshot_id + 规则版本 + results.json` 计算，与实验目录的
`manifest.json` 中记录值一致。

实验目录最低包含以下控制文件和 ZSTD Parquet 明细；Manifest 记录每个文件的 SHA-256，Parquet 文件同时记录并校验行数：

```text
experiment_id=<id>/
├── manifest.json
├── request.json
├── metrics.json
├── daily_assets.parquet
├── target_portfolios.parquet
├── positions.parquet
├── orders.parquet
├── fills.parquet
├── rejections.parquet
├── ledger.parquet
├── journal.parquet
├── logs.jsonl
└── error.json                 # 仅失败时
```

复现信息（引擎版本、git SHA、生产者代码哈希、环境锁哈希）由 Worker 在封存时写入
PostgreSQL `experiments` 列，并记录于原生 manifest（`engine_version`）；重放记录、
归档尝试分别存于 `experiment_replays` 与 `experiment_archive_attempts`。请求快照
（策略、数据快照、规则版本与随机种子）固化于 `request.json`。

指标值来自封存的明细；Web 不能重新解释订单或自行计算不同口径的核心绩效。

## 6. C++ 核心接口

概念接口及职责：

```cpp
class IDataPortal {
public:
    virtual MarketSlice market_slice(TradingDate date) const = 0;
    virtual CorporateActionSlice corporate_actions(TradingDate date) const = 0;
    virtual ~IDataPortal() = default;
};

class IStrategy {
public:
    virtual TargetPortfolio on_after_close(const StrategyContext&) = 0;
    virtual ~IStrategy() = default;
};

class IRiskManager {
public:
    virtual RiskDecision evaluate(const TargetPortfolio&, const AccountSnapshot&,
                                  const MarketSlice&) const = 0;
    virtual ~IRiskManager() = default;
};

class IMatcher {
public:
    virtual MatchResult match(const PendingOrder&, const MarketSlice&,
                              const ExecutionRules&) const = 0;
    virtual ~IMatcher() = default;
};

class IAccountLedger {
public:
    virtual LedgerCommit apply(const MatchResult&) = 0;
    virtual AccountSnapshot snapshot() const = 0;
    virtual ~IAccountLedger() = default;
};

class IPerformanceAnalyzer {
public:
    virtual PerformanceReport finalize(const ExperimentJournal&) const = 0;
    virtual ~IPerformanceAnalyzer() = default;
};
```

原则：

- 使用值类型、RAII 和显式所有权，不允许核心路径依赖全局可变状态。
- 领域层不依赖 pybind11、FastAPI、AKShare、PostgreSQL 客户端或 Web 类型。
- pybind11 和 CLI 只是适配层，必须调用同一 `BacktestApplicationService`。
- 账本更新产生不可变分录；账户快照由分录归约或受控检查点生成。

## 7. REST API 基线

| 方法与路径 | 行为 |
|---|---|
| `POST /api/v1/backtests` | 校验请求，使用幂等键创建任务，返回 `202` 与任务 ID |
| `GET /api/v1/tasks/{task_id}` | 返回持久化状态、阶段、进度、错误摘要 |
| `GET /api/v1/tasks/{task_id}/events` | SSE 事件流；断线可用 `Last-Event-ID` 恢复 |
| `GET /api/v1/experiments` | 分页筛选实验索引 |
| `GET /api/v1/experiments/{experiment_id}` | 返回实验摘要、复现信息和产物目录 |
| `GET /api/v1/experiments/{experiment_id}/artifacts/{kind}` | 受控分页/流式读取产物，不暴露任意文件路径 |
| `POST /api/v1/experiments/{experiment_id}/replay` | 以幂等键提交重放任务，重放时复算并比对确定性哈希 |
| `GET /api/v1/experiments/{experiment_id}/replays` | 列出该实验全部重放记录（含 `hash_matched`） |
| `POST /api/v1/experiments/{experiment_id}/archive` | 以幂等键提交归档任务，复制并逐文件复验 SHA-256 到 NAS |
| `GET /api/v1/experiments/{experiment_id}/archive-attempts` | 列出归档尝试；实验详情返回最近一次 |
| `GET /api/v1/experiments/compare?ids=a,b` | 2–6 个实验按共同交易日对齐净值曲线与指标 |
| `GET /api/v1/experiments/{experiment_id}/trade-points` | 从当前实验的订单、成交、拒单产物生成信号日/T+1 成交日交易点位 |
| `GET /api/v1/data/snapshots/{snapshot_id}/bars` | 快照范围的日 K：OHLC、成交量、停牌/涨跌停状态、实际/前复权/后复权 |
| `GET /api/v1/data/snapshots/{snapshot_id}/instruments?with_bars=` | 快照证券清单；`with_bars=true` 只返回快照内有日 K 的证券（`scope: with_bars`） |
| `GET /api/v1/data/versions` | 查询数据版本、覆盖范围和质量状态 |
| `POST /api/v1/data/reconciliations` | 创建多源数据对账并按关键字段冲突决定发布阻断 |
| `GET /api/v1/data/snapshots/{snapshot_id}/quality` | 查询快照质量、对账状态和 Paper 是否允许使用 |
| `GET /api/v1/paper/accounts/current` | 查询当前 owner 的唯一 Paper 账户 |
| `GET /api/v1/paper/accounts/{account_id}/orders` | 查询账户追加式订单事实；成交、持仓、账本和对账使用同一事实边界 |
| `POST /api/v1/data/tasks` | 创建采集/校验/发布任务 |
| `GET /api/v1/system/health` | API、Worker、数据库、Redis、存储和交易开关状态 |

Web 接口不接受客户端传入任意绝对路径。策略代码和数据引用必须先注册为系统资源 ID。
行情 API 只接受快照 ID + 证券 ID + 日期窗口；超出快照覆盖范围、未发布快照、不存在的证券或不可用的复权策略返回结构化错误，绝不返回未经验证的行情。

## 8. 任务状态与幂等

任务状态机：

```text
queued -> claimed -> running -> finalizing -> completed
                              \-> failed
queued/claimed/running -> cancelling -> cancelled
```

- PostgreSQL 是最终状态来源；Redis 只传递通知和短期事件。
- Worker 使用租约和心跳。租约过期的任务可重领，但执行步骤必须检查幂等键和已提交产物。
- API 对相同用户、操作类型和幂等键返回同一任务，不重复创建。
- `completed` 只在 Manifest、产物校验和 PostgreSQL 索引全部提交后设置。

## 9. 错误模型

所有边界返回结构化错误：

```json
{
  "error": {
    "code": "DATA_VERSION_NOT_PUBLISHED",
    "message": "面向用户的安全摘要",
    "retryable": false,
    "correlation_id": "immutable-id",
    "details": {}
  }
}
```

错误分类至少包括 `VALIDATION`、`DATA_QUALITY`、`UNSUPPORTED_CAPABILITY`、`DEPENDENCY_UNAVAILABLE`、`CONFLICT`、`RISK_REJECTED`、`INTERNAL`。日志可包含诊断上下文，但不得包含 Token、密码、完整连接串或用户策略中的秘密。

## 10. 数值、日期与标识约定

- C++ 价格和金额使用 `int64` 四位小数定点类型；乘法使用更宽中间类型并执行显式舍入。
- 费用按规则版本规定的步骤舍入；不能依赖语言默认舍入模式。
- 股票数量为 `int64` 股；交易单位来自证券规则，不把 100 写死在策略中。
- PostgreSQL 使用 `NUMERIC`，Parquet 使用 `DECIMAL`，REST 使用十进制字符串。
- 交易日为 `YYYY-MM-DD`；事件时间为 RFC 3339 UTC；展示时转换到 `Asia/Shanghai`。
- 内部证券标识不因代码复用、简称或交易所变化而改变；显示代码包含明确交易所后缀。

## 11. 基准策略契约

MVP 端到端基准策略为沪深 300 ETF 的 20/60 日简单移动平均趋势策略：

- T 日收盘后，20 日均线严格高于 60 日均线时目标 ETF 权重为配置值，否则为现金。
- 均线使用锁定的复权研究收盘价；成交使用 T+1 未复权开盘价。
- 预热数据不足 60 个有效交易日时保持现金。
- 相等时不新增多头目标，以减少边界抖动；持仓切换仍通过统一目标组合、风控和撮合链路。
- 该策略只验证数据、信号、订单、成交和展示链路，不作为收益有效性证明。
