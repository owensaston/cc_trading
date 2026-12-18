# 每日研究报告运行手册

## 命令

在仓库根目录安装依赖后，使用：

```powershell
uv sync
uv run quant-signals --input .\data\self_sustaining_snapshot.json --output .\reports\self_sustaining_daily.md --json-output .\reports\self_sustaining_daily.json
```

也可以使用模块入口：

```powershell
uv run python -m quant.strategy.daily_report --input .\data\self_sustaining_snapshot.json
```

## 输入数据契约

输入文件必须是一个完整的 `StrategySnapshot` JSON，至少包含：

- `as_of_date`：信号决策日；
- `trading_dates`：严格递增且以决策日结尾的交易日序列，至少 61 个交易日；默认上市历史门槛为 250 个交易日；
- `instruments`：证券代码、上市/退市日期、ST 状态、行业；
- `bars`：每只证券 61 个交易日收盘价和 20 日成交额；
- `dividends`：过去 12 个月现金分红、公告日期和除权日期；
- `financials`：决策日之前已公告的 ROE、经营现金流和资产负债率；
- `trading_status`：决策日交易状态。

金额和价格必须用十进制字符串表示。不得用浮点数作为财务金额的权威存储格式。

## 输出语义

- `RESEARCH_CANDIDATES_ONLY`：生成因子候选排名，不是买入信号。
- `NO_ELIGIBLE_CANDIDATES`：没有通过筛选的候选。
- `actionable=false`：始终为 false。此 CLI 不负责组合约束、A股整手/T+1/涨跌停校验、账户现金核算、回测准入或下单。

报告会记录输入 JSON 的 SHA-256，确保同一输入可复核。输入快照必须由可信数据采集和 point-in-time 数据治理流程生成；手工拼接或用当前数据回填历史的文件不得用于绩效结论。

## 当前限制

仓库现有 canonical `corporate_actions` schema 没有公告日期，亦没有 point-in-time 财务、历史行业和历史 ST 数据集。因此在这些数据集进入正式快照之前，这个 CLI 只能用于受控研究输入验证，不能直接从当前生产快照自动生成可信 A 股投资信号。
