# M6：Strategy Lifecycle & Multi-Strategy Portfolio

- 状态：`Implemented baseline`
- 适用范围：现有单用户、A 股、日频研究与模拟交易平台
- 设计日期：2026-08-12
- 依赖：M2 数据快照、M3 确定性回测核心、M4 控制面与 Worker、M5 实验复现

本文是 M6 的实现设计基线。它把策略版本从“可以回测的代码”提升为可审计、可晋级、可退出的研究资产，并在不改变 C++ 撮合、账本和 T+1 语义的前提下，增加一个多策略组合编排层。

## 1. 目标与边界

### 1.1 M6 交付目标

M6 完成后，系统应能完成以下闭环：

```text
策略版本
  → 回测实验
  → 评估报告与硬门槛
  → 生命周期审批
  → 多策略组合版本
  → Shadow / Paper 日运行
  → 组合风险、归因与报告
```

其中：

- `Strategy` 是已有的逻辑策略族；`StrategyVersion` 是已有的不可变代码快照。
- `Experiment` 仍是唯一的回测事实来源，M6 不复制或重新解释回测明细。
- 多策略组合输出的仍然是 `TargetPortfolio`，不是订单；订单、撮合、资金和 T+1 继续由现有引擎负责。
- `Paper` 使用现有规划中的 20 万元单模拟账户；`Shadow` 只记录假设组合，不改变账户。
- 所有运行都锁定 `strategy_version_id`、`portfolio_version_id`、`data_snapshot_id` 和规则版本。
- 回测和重放任务完成后，任务详情可以从当前任务关联的实验产物读取策略交易点位；不读取“最新实验”。

### 1.2 不在 M6

- 真实券商连接、真实下单和 `LIVE` 执行。`LIVE` 可以作为保留状态，但 M6 API 必须拒绝进入或产生真实订单。
- LLM 直接生成目标仓位、调整组合权重或绕过风控。
- 自动策略进化、参数遗传、无人审批的自动晋级。
- 分钟级数据、融资融券、期权期货和多账户多租户。
- 把统计评分当作收益承诺或投资建议。

## 2. 设计原则

1. **不可变研究资产**：策略版本、实验、评估结果、组合版本和已完成运行均不可原地改写；修订必须产生新版本。
2. **状态机优先**：生命周期变化只能通过受约束的动作发生，不能通过任意 `PATCH status`。
3. **组合优先于策略排名**：收益、Sharpe 和评分用于研究排序；组合是否接纳策略还要看相关性、容量、暴露和风险预算。
4. **确定性编排**：相同输入、相同快照和相同规则版本必须得到相同的组合目标、风险决定和结果哈希。
5. **失败关闭**：数据质量、账户核对、策略输出、组合风控或产物校验失败时，不生成新订单；允许生成明确的阻断报告。
6. **AI 只做研究助手**：未来 AI 可以提交假设或候选版本，但候选版本必须经过同一回测、评估和审批流程。
7. **展示不改变事实**：K 线上的信号、成交和拒单标记是实验订单/成交/拒单产物的投影；Web 只格式化十进制字符串，不重算收益或改变撮合语义。

## 3. 领域模型

### 3.1 现有对象与 M6 新对象

| 对象 | 所有权 | 可变性 | M6 作用 |
|---|---|---:|---|
| `Strategy` | PostgreSQL | 元数据可变 | 策略族、名称、说明和归档标记；不是可执行版本 |
| `StrategyVersion` | PostgreSQL | 不可变 | 代码、参数 Schema、默认参数、执行模式和代码哈希 |
| `Experiment` | PostgreSQL + Parquet | 不可变 | 一次完整回测及其产物、数据快照和确定性结果哈希 |
| `StrategyLifecycle` | PostgreSQL | 当前投影可变、事件不可变 | 某一策略版本当前状态及状态历史 |
| `StrategyEvaluation` | PostgreSQL + Parquet | 完成后不可变 | 聚合多个实验的评估、硬门槛、评分和结论 |
| `Portfolio` | PostgreSQL | 元数据可变 | 多策略组合的逻辑身份；不直接代表某次运行 |
| `PortfolioVersion` | PostgreSQL | 不可变 | 组合成员、分配器、现金储备、风险配置的完整快照 |
| `PortfolioRun` | PostgreSQL + Parquet | 运行中可变、完成后不可变 | 某个组合版本在某个信号日/日期窗口的 Shadow 或 Paper 运行 |
| `PaperAccount` | PostgreSQL | 账本追加、快照可更新 | 单个 20 万元模拟账户；复用现有账本与撮合语义 |

`StrategyVersion` 是 M6 的生命周期主体。这样同一个逻辑策略族可以同时保留多个候选版本，而不会因为修改当前版本而破坏旧实验。组合成员也必须引用具体 `strategy_version_id`，不能引用“当前版本”。

### 3.2 关系图

```mermaid
flowchart LR
    S["Strategy 策略族"] --> SV["StrategyVersion 不可变版本"]
    SV --> E["Experiment 回测实验"]
    E --> EV["StrategyEvaluation 评估"]
    SV --> LC["Lifecycle 当前状态 + 事件历史"]
    P["Portfolio 组合"] --> PV["PortfolioVersion 不可变配置"]
    PV --> M["PortfolioMember 策略版本成员"]
    M --> SV
    PV --> R["PortfolioRun 组合运行"]
    R --> A["Allocation + Risk 决定"]
    A --> T["最终 TargetPortfolio"]
    T --> C["现有 C++ 撮合/账本/绩效"]
    C --> PA["PaperAccount 模拟账户"]
```

### 3.3 策略版本血缘

M6 不实现自动 mutation，但现在就记录血缘，避免未来无法解释候选版本来源。`strategy_versions` 增加以下创建时字段：

```json
{
  "parent_strategy_version_id": "nullable-version-id",
  "lineage_kind": "manual|mutation|fork|import",
  "lineage_metadata": {
    "reason": "降低换手率",
    "changed_parameters": ["rebalance_period"]
  }
}
```

这些字段只允许在创建版本时写入。父版本、代码哈希、参数和实验引用一旦保存，不因后续状态变化而改变。

## 4. 策略生命周期状态机

### 4.1 状态定义

| 状态 | 含义 | 可否进入组合 |
|---|---|---:|
| `IDEA` | 只有策略族或研究假设，没有可执行版本 | 否 |
| `RESEARCH` | 已有版本，正在检查契约、数据和研究假设 | 否 |
| `BACKTEST` | 已提交一组回测/评估任务，结果尚未完成 | 否 |
| `VALIDATED` | 评估通过硬门槛，等待人工纳入 Shadow | Shadow |
| `SHADOW` | 生成实时假设信号和归因，但不影响模拟账户 | Shadow |
| `PAPER` | 参与 20 万元模拟账户的组合运行 | Paper |
| `LIVE` | 真实执行预留状态；M6 永远禁止 | 否 |
| `DEGRADED` | 数据、表现、风险或运行质量低于门槛，暂停新增风险 | 否 |
| `REJECTED` | 当前版本被评估拒绝；保留全部证据，不再自动重试 | 否 |
| `RETIRED` | 当前版本主动退役，终态 | 否 |

`IDEA` 是没有版本时的策略族展示状态；有版本后，生命周期状态以具体 `strategy_version_id` 为准。策略族页面显示的状态是当前推荐版本的状态，不作为新的事实字段存储。

### 4.2 合法迁移

```mermaid
stateDiagram-v2
    [*] --> IDEA
    IDEA --> RESEARCH: 创建策略版本
    RESEARCH --> BACKTEST: 提交评估任务
    BACKTEST --> RESEARCH: 任务失败/资料不足
    BACKTEST --> VALIDATED: 硬门槛全部通过
    BACKTEST --> REJECTED: 明确拒绝
    VALIDATED --> SHADOW: 审批并加入 Shadow 组合
    SHADOW --> PAPER: Shadow 门槛通过
    SHADOW --> DEGRADED: 数据/运行/风险异常
    PAPER --> DEGRADED: 纸面表现或运行门槛异常
    PAPER --> RETIRED: 主动退出
    DEGRADED --> SHADOW: 修复后重新观察
    DEGRADED --> RESEARCH: 需要新版本研究
    DEGRADED --> RETIRED: 不再维护
    VALIDATED --> RESEARCH: 评估过期或需新研究
    RESEARCH --> RETIRED: 放弃候选版本
    REJECTED --> RETIRED: 归档拒绝版本
    SHADOW --> RETIRED: 主动退出
    RETIRED --> [*]
```

以下动作明确禁止：

- `VALIDATED/PAPER` 直接跳到 `LIVE`。
- `RETIRED`、`REJECTED` 重新激活。
- 通过修改旧版本代码、参数或实验记录来“修复”状态。
- 没有评估引用、没有状态事件或没有审批主体的状态迁移。

### 4.3 状态迁移门槛

状态迁移请求必须提供 `expected_state_revision`，服务端使用乐观并发检查，避免两个 Worker 同时晋级同一版本。

| 迁移 | 必要条件 |
|---|---|
| `RESEARCH → BACKTEST` | 版本契约通过；数据快照已发布；任务幂等键有效 |
| `BACKTEST → VALIDATED` | 评估 `verdict=PASS`；所有必需实验完成；没有 fatal 数据质量项；结果哈希和产物完整 |
| `VALIDATED → SHADOW` | 人工审批；加入至少一个 `SHADOW` 组合版本；组合风险配置可校验 |
| `SHADOW → PAPER` | 达到配置的最小 Shadow 交易日；无未处理运行阻断；实时数据和信号连续完整；人工确认 |
| `PAPER → DEGRADED` | 任一硬风控、账户核对、数据质量、信号缺失或表现告警达到降级条件 |
| `DEGRADED → SHADOW` | 新的修复说明、最新运行报告和人工重新观察批准 |

状态事件记录 `from_status`、`to_status`、`actor_type`、`actor_id`、`evaluation_id`、`portfolio_version_id`、`reason`、`state_revision` 和时间。状态当前值只是事件历史的可查询投影。

## 5. 评估模型与指标

### 5.1 评估输入

`StrategyEvaluation` 必须锁定：

- 一个 `strategy_version_id`。
- 一个或多个已经完成的 `experiment_id`。
- 每个实验的角色：`train`、`validation`、`test`、`walk_forward`、`cost_stress`、`capacity` 或 `regime_stress`。
- 每个实验的 `data_snapshot_id`、日期窗口、Universe、基准、费用、滑点、风险配置和结果哈希。
- 评估策略版本、门槛配置和计算器版本，例如 `evaluation_policy_v1`、`metric_calculator_v1`。

评估不得把不同策略版本的实验混合计算；同一策略版本的不同数据快照可以比较，但必须在报告中明确标出数据快照差异。

### 5.2 指标分组

| 分组 | 指标 | 说明 |
|---|---|---|
| 收益 | `total_return`、`annualized_return`、`excess_return` | 基于封存的每日资产，不在 Web 端重算 |
| 风险 | `volatility`、`downside_volatility`、`sharpe`、`sortino`、`calmar` | 无风险利率和年化交易日必须在配置中锁定 |
| 回撤 | `max_drawdown`、`max_drawdown_days`、`current_drawdown` | 同时保留绝对值和发生窗口 |
| 交易质量 | `turnover`、`fees`、`slippage_cost`、`rejection_rate`、`limit_rejection_rate` | 识别回测收益是否依赖不可成交假设 |
| 稳健性 | `oos_degradation`、`walk_forward_pass_rate`、`parameter_sensitivity`、`cost_stress_delta` | 训练/样本外必须分开统计 |
| 容量 | `participation_rate`、`capacity_estimate`、`liquidity_breach_days` | 受成交额和最大参与率约束 |
| 暴露 | `single_name_max`、`industry_max`、`market_beta`、`style_exposure` | 数据不可用时显示 `unavailable`，不得静默填零 |
| 归因 | `alpha_contribution`、`cash_contribution`、`benchmark_contribution` | 只用于解释，不反向改变实验事实 |

所有 API 和 JSON 产物中的金额、收益率、权重、相关性和指标使用十进制字符串；缺失值使用 `null`，不使用 `0` 冒充不可用。

### 5.3 硬门槛与评分

评估结果分成两层：

1. **硬门槛**：决定能否从 `BACKTEST` 进入 `VALIDATED`。包括数据快照已发布、无未来函数测试失败、实验产物完整、样本外窗口达到最小长度、指标有限且可计算、成本压力和参数扰动没有超出策略政策。
2. **研究评分**：用于排序和组合分析，不单独触发晋级。评分必须记录 `score_version` 和各项分项，不得隐藏归一化方式。

默认 M6 政策要求由配置显式提供，不把一个固定收益阈值硬编码进引擎：

```json
{
  "policy_version": "evaluation_policy_v1",
  "minimum_oos_observations": 60,
  "required_roles": ["validation", "test"],
  "require_walk_forward": true,
  "max_oos_degradation": "0.500000",
  "max_cost_stress_drawdown_delta": "0.100000",
  "max_parameter_sensitivity": "0.300000",
  "allow_unresolved_survivorship_bias": false
}
```

`verdict` 只有 `PASS`、`RESEARCH`、`REJECT`。`PASS` 也不代表可以自动进入 `PAPER`；后续仍需 `SHADOW` 观察和审批。

### 5.4 策略相关性与组合价值

相关性使用策略在共同交易日上的每日标记收益序列，而不是目标权重或单次回测收益。最低观察期不足时返回 `insufficient_observations`，不生成伪造的相关系数。

组合分析至少输出：

- 日收益相关矩阵及观察天数。
- 60/120 交易日滚动相关性。
- 组合波动、边际风险贡献和最大回撤贡献。
- 新成员加入前后的收益、回撤、换手和相关性变化。
- 同一标的重叠、行业重叠和风格重叠。

## 6. 多策略组合模型

### 6.1 组合版本

`Portfolio` 是逻辑名称；所有会影响运行的配置都保存为不可变 `PortfolioVersion`。创建新成员、修改权重、分配器或风险约束，必须创建新组合版本，并更新逻辑组合的 `current_version_id`。

组合版本最小结构：

```json
{
  "portfolio_schema_version": "1.0",
  "portfolio_version_id": "immutable-id",
  "allocator": {
    "kind": "fixed_weight_v1",
    "cash_reserve_weight": "0.1500000000",
    "redistribute_paused_members": false
  },
  "members": [
    {
      "strategy_version_id": "version-dividend",
      "mode": "paper",
      "target_weight": "0.3000000000",
      "min_weight": "0.0000000000",
      "max_weight": "0.3500000000",
      "required": true
    },
    {
      "strategy_version_id": "version-trend",
      "mode": "shadow",
      "target_weight": "0.2000000000",
      "min_weight": "0.0000000000",
      "max_weight": "0.2500000000",
      "required": false
    }
  ],
  "risk_config": {
    "max_single_instrument_weight": "0.2000000000",
    "max_industry_weight": "0.3500000000",
    "max_turnover": "0.5000000000",
    "min_cash_weight": "0.1500000000",
    "max_participation_rate": "0.1000000000",
    "on_member_failure": "fail_closed"
  },
  "execution_rule_version": "cn-2024-v1",
  "fee_version": "cn-2024-v1"
}
```

组合版本校验规则：

- 成员版本不得重复，权重、上下限和现金储备为非负十进制字符串。
- `cash_reserve_weight + sum(target_weight)` 不得超过 `1`。
- `min_weight <= target_weight <= max_weight`。
- `mode=shadow` 至少要求策略版本处于 `VALIDATED`、`SHADOW` 或 `PAPER`；`mode=paper` 要求处于 `PAPER`。
- 组合中的所有成员、规则版本和风险配置必须能形成可复现的规范化配置哈希。

### 6.2 分配器

M6 只要求实现确定性的 `fixed_weight_v1`：

1. 读取组合版本中成员目标权重和现金储备。
2. 暂停、降级或信号缺失的非必需成员权重转入现金；默认不自动分配给其他策略。
3. 必需成员失败、组合版本校验失败或风险数据不可用时，整个运行进入 `BLOCKED`，不生成新订单。
4. 对剩余成员执行上下限校验，按稳定的 `strategy_version_id` 顺序计算。

接口预留 `inverse_volatility_v1`、`risk_budget_v1`，但它们不属于 M6 退出条件。任何动态分配器都必须记录输入收益窗口、算法版本、参数和输出哈希，不能由 LLM 临时决定。

### 6.3 组合目标合并

单个策略输出的 `TargetPortfolio` 是策略 Sleeve 内的相对权重。设策略 `s` 的最终 Sleeve 权重为 `W_s`，其目标证券权重为 `p_s(i)`，现金权重为 `c_s = 1 - sum_i p_s(i)`，组合现金储备为 `C_0`，则：

```text
final_position(i) = sum_s W_s * p_s(i)
final_cash = C_0 + sum_s W_s * c_s
```

相同证券由稳定顺序的定点加法合并；合并后重新执行总权重、单证券、行业、流动性、停牌、涨跌停、换手和账户现金检查。风控只能按照明确的 `risk_policy_version` 缩减仓位并增加现金，不能增加未经策略产生的风险仓位。

最终目标随后交给既有 `TargetPortfolio → Risk → Order → T+1 Matcher → Ledger` 链路。M6 不在 Web 或 Python 中复制订单和账户扣款逻辑。

## 7. 持久化设计

### 7.1 PostgreSQL 表

以下为新增迁移的逻辑表；具体 SQL 类型遵循现有约定：ID 使用字符串 UUID，金额/权重使用 `NUMERIC` 或 JSON 十进制字符串，交易日使用 `DATE`，事件时间使用 `TIMESTAMPTZ`。

| 表 | 关键字段 | 约束 |
|---|---|---|
| `strategy_lifecycle_current` | `strategy_version_id`、`status`、`state_revision`、`latest_evaluation_id`、`reason`、`updated_at_utc` | 每个版本一行；状态枚举；版本号单调递增 |
| `strategy_lifecycle_events` | `event_id`、版本、前后状态、操作者、评估/组合引用、原因、时间 | 只插入；禁止更新/删除 |
| `strategy_evaluations` | `evaluation_id`、版本、policy、输入清单、verdict、score、metrics、gates、artifact path、status | 完成后不可变；哈希冲突拒绝 |
| `strategy_evaluation_runs` | `evaluation_id`、`experiment_id`、role、scenario、result hash | 同一评估不得重复关联相同实验/角色 |
| `portfolios` | `portfolio_id`、owner、name、status、`current_version_id`、account_id | 名称唯一；逻辑元数据可变 |
| `portfolio_versions` | `portfolio_version_id`、组合、版本号、allocator、risk、执行规则、config hash | 版本不可变 |
| `portfolio_members` | 组合版本、策略版本、mode、目标/上下限、required | 组合版本内策略版本唯一；创建后不可改 |
| `portfolio_runs` | run、task、组合版本、snapshot、signal date/window、run mode、input/output hash、status、block reason | 同一组合版本、信号日和幂等键不可重复提交 |
| `portfolio_allocations` | run、策略版本、proposed/accepted weight、cash、score、reason | 运行完成后不可变 |
| `portfolio_risk_events` | run、scope、code、severity、decision、details | 只插入；保留阻断和调整原因 |
| `paper_accounts` | account、owner、initial cash、currency、status、portfolio_id | M6 单账户唯一；账户事实不放 Redis |

本阶段新增迁移 `20260812_0010_paper_account.py` 和
`20260812_0011_data_quality.py`，分别落库 Paper 账户事实与数据质量对账结果。

`strategy_versions` 增加可选血缘字段；现有 `strategy_versions_immutable` 和 `experiments_immutable` 触发器扩展到新完成态记录。生命周期当前投影可以更新，但每次更新必须在同一事务中写入事件。

### 7.2 Parquet 产物

每个 `PortfolioRun` 使用独立目录，并通过 Manifest 管理：

```text
portfolio_run_id=<id>/
├── manifest.json
├── request.json
├── strategy_returns.parquet
├── strategy_equity.parquet
├── allocations.parquet
├── merged_target_portfolios.parquet
├── risk_events.parquet
├── attribution.parquet
├── paper_orders.parquet       # Paper 运行
├── paper_fills.parquet        # Paper 运行
└── logs.jsonl
```

数据库只保存索引、状态、摘要和受控路径；Web 通过已登记的 `kind` 读取产物，不接受任意绝对路径。`request.json` 必须包含组合版本、成员版本、数据快照、运行模式、日期、规则、随机种子和配置哈希。

## 8. 服务与模块边界

建议增加以下 Python 模块，不改变已有模块职责：

```text
python/src/quant/
├── control/       # 生命周期、组合版本、仓储、任务和 API 编排
├── evaluation/    # 纯指标、硬门槛、评分和评估报告
├── portfolio/     # Sleeve 合并、分配器、组合风控和归因
└── simulation/    # Paper 日运行、账户同步和运行报告
```

职责边界：

- `quant.backtest`：保持 `BacktestRequest`、`TargetPortfolio`、原生引擎适配和实验结果语义不变。
- `quant.evaluation`：只消费已封存实验和明细，不能访问 Provider、修改实验或下单。
- `quant.portfolio`：只消费策略目标、收益序列、组合配置和账户只读快照；输出组合目标与风险决定。
- `quant.simulation`：负责每日时钟、数据快照锁定、账户核对、任务幂等和调用既有撮合/账本。
- `quant.control.repository`：提供 PostgreSQL 与测试内存仓储相同的方法形状；不把 SQL 逻辑泄漏到领域计算。
- C++：M6 第一阶段只复用现有事件循环、撮合、账本和绩效接口；若需要新增字段，先扩展版本化产物 Schema，不在 C++ 中实现生命周期或动态组合策略。

## 9. API 定义

所有写操作使用现有 CSRF 会话和 `Idempotency-Key`；异步操作返回 `202`、`task_id`、任务和 SSE 链接。所有路径使用 `/api/v1`。

### 9.1 生命周期

#### `GET /strategy-versions/{strategy_version_id}/lifecycle`

返回当前状态、版本号、最近评估和最近事件摘要：

```json
{
  "strategy_version_id": "version-id",
  "status": "VALIDATED",
  "state_revision": 3,
  "latest_evaluation_id": "evaluation-id",
  "eligible_modes": ["shadow"],
  "reason": "evaluation_policy_v1 passed",
  "updated_at_utc": "2026-08-12T08:00:00Z"
}
```

#### `POST /strategy-versions/{strategy_version_id}/lifecycle-transitions`

请求：

```json
{
  "to_status": "SHADOW",
  "expected_state_revision": 3,
  "evaluation_id": "evaluation-id",
  "portfolio_version_id": "portfolio-version-id",
  "reason": "通过样本外和 Shadow 准入检查"
}
```

服务端根据状态矩阵和门槛执行迁移；客户端不能直接写入当前状态。并发版本不匹配返回 `LIFECYCLE_REVISION_CONFLICT`。

#### `GET /strategies/{strategy_id}/lifecycle-events`

按策略族返回所有版本的状态事件，支持 `strategy_version_id`、状态、日期和分页筛选。

### 9.2 评估

#### `POST /strategy-versions/{strategy_version_id}/evaluations`

M6 第一阶段从已有实验聚合评估，后续再增加自动生成实验计划：

```json
{
  "policy_version": "evaluation_policy_v1",
  "runs": [
    {"experiment_id": "exp-validation", "role": "validation"},
    {"experiment_id": "exp-test", "role": "test"},
    {"experiment_id": "exp-walk-forward", "role": "walk_forward"}
  ],
  "parameters": {
    "risk_free_rate": "0.000000",
    "annualization_days": 252
  }
}
```

响应为 `202`：

```json
{
  "task_id": "task-id",
  "status": "queued",
  "links": {
    "self": "/api/v1/tasks/task-id",
    "events": "/api/v1/tasks/task-id/events"
  }
}
```

#### `GET /evaluations/{evaluation_id}`

返回输入清单、每个角色的实验、完整指标、硬门槛、评分、`verdict`、产物清单和复现信息。评估结果不能被 Web 重新计算覆盖。

### 9.3 组合

#### `POST /portfolios`

创建逻辑组合，初始状态为 `draft`，只保存名称、描述和关联模拟账户。

#### `POST /portfolios/{portfolio_id}/versions`

创建不可变组合版本，载荷为第 6.1 节配置。服务端校验成员状态、权重、规则版本、风险配置和配置哈希。

#### `GET /portfolios/{portfolio_id}`

返回逻辑组合、当前组合版本、成员状态摘要、最近运行、当前组合状态和账户摘要。

#### `POST /portfolios/{portfolio_id}/runs`

请求：

```json
{
  "portfolio_version_id": "portfolio-version-id",
  "data_snapshot_id": "snapshot-id",
  "mode": "shadow",
  "start_date": "2026-08-11",
  "end_date": "2026-08-12",
  "random_seed": 42
}
```

`mode=paper` 只能使用已经处于 `PAPER` 的成员，并且必须通过账户核对和全局交易开关。响应为异步任务；相同用户、操作类型和幂等键返回原任务。

#### `GET /portfolios/{portfolio_id}/runs/{run_id}`

返回运行状态、组合版本、快照、输入/输出哈希、最终风险决定、阻断原因、账户核对和产物摘要。

#### `GET /portfolios/{portfolio_id}/runs/{run_id}/allocations`

返回每个策略的 Sleeve 目标权重、分配器输出、风控后权重、现金权重、策略状态和调整原因。

#### `GET /portfolios/{portfolio_id}/analytics`

参数包括日期窗口和 `window=all|60d|120d`；返回共同交易日收益、相关矩阵、策略贡献、组合贡献、回撤和暴露。样本不足的指标必须带 `availability` 和观察天数。

### 9.4 错误码

除现有错误分类外，M6 至少定义：

| 错误码 | 语义 |
|---|---|
| `LIFECYCLE_TRANSITION_NOT_ALLOWED` | 状态迁移不在状态机中 |
| `LIFECYCLE_GATE_FAILED` | 门槛或审批材料不足 |
| `LIFECYCLE_REVISION_CONFLICT` | 状态版本并发冲突 |
| `EVALUATION_INPUT_MISMATCH` | 实验与策略版本、窗口或快照不匹配 |
| `EVALUATION_INCOMPLETE` | 必需角色或指标缺失 |
| `PORTFOLIO_VERSION_INVALID` | 成员、权重、规则或风险配置无效 |
| `PORTFOLIO_MEMBER_NOT_ELIGIBLE` | 成员生命周期不允许该运行模式 |
| `PORTFOLIO_RUN_BLOCKED` | fail-closed 风控阻断，未生成订单 |
| `PORTFOLIO_RUN_IDEMPOTENCY_CONFLICT` | 相同幂等键对应不同请求 |
| `CORRELATION_INSUFFICIENT_OBSERVATIONS` | 共同观察期不足，未生成相关系数 |
| `PAPER_ACCOUNT_RECONCILIATION_FAILED` | 模拟账户核对失败，关闭交易开关 |
| `LIVE_EXECUTION_NOT_SUPPORTED` | M6 禁止真实执行 |

## 10. 一次 Paper 日运行时序

```mermaid
sequenceDiagram
    participant U as Web/API
    participant C as Control
    participant W as Worker
    participant D as Snapshot
    participant P as Portfolio
    participant E as Existing Engine
    participant A as Paper Account

    U->>C: POST portfolio run + idempotency key
    C->>C: lock portfolio version and create task
    C->>W: publish task
    W->>D: validate published snapshot and coverage
    W->>A: reconcile ledger, cash and holdings
    W->>P: load lifecycle, members and allocator config
    P->>P: evaluate member signals and merge sleeve targets
    P->>P: apply risk, liquidity, T+1 and cash checks
    alt blocked
        P-->>W: BLOCKED report, no orders
    else allowed
        P->>E: final TargetPortfolio
        E->>E: T+1 order queue, match, fees and ledger
        E-->>A: fills and ledger entries
    end
    W->>W: write run artifacts, hashes and attribution
    W-->>C: complete task and report
    C-->>U: status/SSE/result
```

同一信号日重复执行必须返回原运行或明确的幂等冲突；不得重复生成订单、成交或账本分录。组合运行使用已发布快照，不能在 Worker 中偷偷读取“最新行情”。

## 11. 测试与验收

### 11.1 领域和数据库

- 状态机逐条覆盖合法迁移、非法跳转、终态、审批缺失和乐观并发。
- 策略版本、评估完成记录、组合版本、组合成员和已完成运行的更新/删除均被拒绝。
- 同一策略版本只能引用匹配的实验；实验哈希变化会阻断评估。
- 同一组合版本、信号日和幂等键只产生一个运行和一组订单。

### 11.2 评估

- 固定实验夹具计算收益、回撤、Sharpe、换手、成本和样本外降级的黄金结果。
- 缺失交易日、缺失基准、幸存者偏差未解决和样本不足均显示为显式不可用/阻断状态。
- 相同输入连续运行，评估 JSON、指标和报告哈希一致。

### 11.3 组合

- 两个策略持有同一证券时，权重按定点加法正确合并。
- 策略 Sleeve 现金和组合现金储备不会丢失；最终总权重不超过 100%。
- 成员暂停、降级、信号缺失、停牌、涨跌停、行业超限和现金不足遵循 fail-closed 规则。
- 相关性只使用共同交易日；不足观察期不输出伪造数字。
- 组合运行输出与现有单策略引擎的 T+1、费用、拒单、账户和确定性哈希契约一致。

### 11.4 API/Web

- 所有 M6 写接口通过 CSRF、认证、幂等和 owner 检查。
- 异步任务可通过既有任务详情和 SSE 恢复；任务完成前不展示为完成运行。
- Web 展示“策略版本 + 组合版本 + 数据快照 + 运行模式”，不把 Shadow 或 Paper 标记为 Live。
- `LIVE`、真实券商和任意外部下单请求均返回 `LIVE_EXECUTION_NOT_SUPPORTED`。
- 回测/重放任务详情展示当前实验的交易点位：信号日、T+1 成交日、拒单原因和基于持仓
  证据的开仓/加仓/减仓/平仓标签；组合运行不复用单策略点位。

## 12. 实施切分

建议按以下提交边界实施：

1. **M6.1 领域与迁移**：生命周期、血缘、评估/组合版本表、状态机纯函数和仓储契约。
2. **M6.2 评估服务**：从既有实验聚合指标、硬门槛、评分、报告和 API。
3. **M6.3 固定权重组合**：组合版本、成员、Sleeve 合并、相关性和组合分析 API。
4. **M6.4 Shadow 运行**：异步任务、运行产物、风险事件和 Web 展示。
5. **M6.5 Paper 账户接入**：20 万元单账户、账户核对、每日流程、报告和 fail-closed 交易开关。
6. **M6.6 退出验收**：故障恢复、重复运行、数据异常、账本不一致、确定性和 E2E。

M6.1–M6.4 完成前不应引入 Agent。未来 AI 只需调用“创建策略版本/提交评估/查看报告”的受控 API；它不能获得写入生命周期当前状态、组合最终权重或订单表的权限。
