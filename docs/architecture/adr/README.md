# 架构决策记录（ADR）

| ADR | 状态 | 决策 |
|---|---|---|
| [0001](0001-modular-monolith-and-windows-runtime.md) | Accepted | 模块化单体、独立 Worker、C++/Python Windows 同机集成 |
| [0002](0002-hybrid-transactional-and-parquet-storage.md) | Accepted | PostgreSQL 与版本化 Parquet 混合存储 |
| [0003](0003-point-in-time-strategy-and-execution-boundary.md) | Accepted | 策略输出目标组合、C++ 独占订单/撮合/账本，严格 T/T+1 |

新增 ADR 使用四位递增编号。状态可为 `Proposed`、`Accepted`、`Superseded` 或 `Rejected`；已接受 ADR 不删除，由后续 ADR 显式替代。
