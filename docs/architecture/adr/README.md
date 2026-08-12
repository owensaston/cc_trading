# 架构决策记录（ADR）

| ADR | 状态 | 决策 |
|---|---|---|
| [0001](0001-modular-monolith-and-windows-runtime.md) | Accepted | 模块化单体、独立 Worker、C++/Python Windows 同机集成 |
| [0002](0002-hybrid-transactional-and-parquet-storage.md) | Accepted | PostgreSQL 与版本化 Parquet 混合存储 |
| [0003](0003-point-in-time-strategy-and-execution-boundary.md) | Accepted | 策略输出目标组合、C++ 独占订单/撮合/账本，严格 T/T+1 |
| [0004](0004-replay-archive-and-snapshot-reading.md) | Accepted | 实验重放/归档为独立任务并锚定不可变哈希链；快照范围行情读取对齐 C++ 门户完整性 |
| [0005](0005-optional-market-state-in-backtest.md) | Accepted | 回测门户市场状态数据集可选化：缺失时无停牌/涨跌停约束，真实数据快照可直接回测 |
| [0006](0006-derived-market-state-and-etf-factors.md) | Accepted | 涨跌停/停牌为规则派生（cn-2024-v1），ETF 复权因子由腾讯同源逆推，真实快照恢复六成员约束 |
| [0007](0007-strategy-lifecycle-and-portfolio-orchestration.md) | Accepted | 策略版本生命周期、不可变组合版本、确定性组合编排与 C++ 执行边界 |
| [0008](0008-paper-account-and-data-quality.md) | Accepted | 单一 Paper 账户事实、C++ 执行边界与数据质量发布阻断 |

新增 ADR 使用四位递增编号。状态可为 `Proposed`、`Accepted`、`Superseded` 或 `Rejected`；已接受 ADR 不删除，由后续 ADR 显式替代。
