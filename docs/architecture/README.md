# 架构文档索引

状态：`Accepted for implementation`

基线版本：`M6/Paper-v1`
最后更新：`2026-08-12`

本目录是后续实现和验收的架构事实来源。需求发生实质变化时，应先更新相应文档和 ADR，再修改实现。

## 文档导航

| 文档 | 主要内容 |
|---|---|
| [01-requirements-baseline.md](01-requirements-baseline.md) | 目标、范围、业务规则、非功能需求与术语 |
| [02-system-architecture.md](02-system-architecture.md) | 系统上下文、模块、部署、数据流、回测流和模拟交易流 |
| [03-data-and-storage.md](03-data-and-storage.md) | Bronze/Silver/Gold、发布协议、PostgreSQL/Parquet 边界 |
| [04-interfaces-and-conventions.md](04-interfaces-and-conventions.md) | C++/Python/Web 接口、数据类型、时间和错误约定 |
| [05-roadmap-and-acceptance.md](05-roadmap-and-acceptance.md) | 里程碑、24 项 MVP 追踪矩阵、测试与验收 |
| [06-risk-register.md](06-risk-register.md) | 风险、预警信号、规避与应急方案 |
| [07-m6-strategy-lifecycle-and-multi-strategy-portfolio.md](07-m6-strategy-lifecycle-and-multi-strategy-portfolio.md) | M6 策略生命周期、评估、组合版本、Shadow/Paper 运行与 API |
| [08-paper-account-and-data-quality.md](08-paper-account-and-data-quality.md) | Paper 账户闭环、多源对账、质量阻断与运行恢复 |
| [adr/](adr/) | 已接受的关键架构决策及其理由 |

## 变更规则

1. 需求追踪 ID 一经发布不复用；取消的需求保留并标记状态。
2. 影响进程边界、数据所有权、公共接口或复现能力的变更必须新增 ADR。
3. Schema 和 REST API 使用显式版本；已发布的数据版本和实验记录不可原地修改。
4. 实现与本文档冲突时，以最新已接受 ADR 为准，并同步修正文档。

## 里程碑 0 完成定义

- 任务书的 MVP 项目均可追踪至模块、接口、里程碑和验收场景。
- Web、Python、C++、PostgreSQL、Redis、本机 SSD 与 NAS 的调用和所有权边界无歧义。
- 真实价/复权价、交易日/事件时间、金额精度与版本发布规则已锁定。
- 回测与模拟交易共享领域模型，并明确禁止未来函数和同日成交。
- 风险清单对免费数据、幸存者偏差、资源限制、凭证和运行故障给出控制措施。
