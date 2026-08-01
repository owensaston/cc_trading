# A股日频量化研究与模拟交易系统

本仓库用于建设一套个人使用、可长期维护、结果可追溯，并为未来实盘接入预留边界的 A 股日频量化研究与模拟交易系统。

当前状态：**M2 已严格收口，M3 已完成验收，M4 为下一步**。数据侧已具备可恢复分段采集、原始 Bronze envelope、严格质量门禁、不可变数据版本与数据快照；回测侧已具备 C++20 定点领域模型、Arrow/Parquet 数据门户、T+1 事件循环、撮合/费用/账户/绩效、20/60 日均线策略、CLI 与 pybind11 接口。固定离线快照、Windows MSVC 原生构建、app-local Arrow 运行库、精确列裁剪与 row-group 下推均已进入自动化门禁。

## 系统架构与建设进度

![A股日频量化系统架构与模块建设状态](docs/architecture/assets/system-architecture-status.svg)

图中绿色实线模块表示已经实现的能力，蓝色虚线模块表示后续里程碑中的业务能力。详细设计、数据边界与事件时序见[总体架构与事件流](docs/architecture/02-system-architecture.md)，交付状态以[路线图与验收矩阵](docs/architecture/05-roadmap-and-acceptance.md)为准。

## 架构文档

- [架构文档索引](docs/architecture/README.md)
- [需求基线](docs/architecture/01-requirements-baseline.md)
- [总体架构与事件流](docs/architecture/02-system-architecture.md)
- [数据与存储规范](docs/architecture/03-data-and-storage.md)
- [核心接口与公共约定](docs/architecture/04-interfaces-and-conventions.md)
- [路线图与验收矩阵](docs/architecture/05-roadmap-and-acceptance.md)
- [风险清单](docs/architecture/06-risk-register.md)
- [架构决策记录](docs/architecture/adr/README.md)

## 开发入口

- [里程碑 1 环境、命令与验收](docs/development/milestone-1.md)
- [里程碑 2 数据基础设施与严格收口](docs/development/milestone-2.md)
- [里程碑 3 C++ 最小回测引擎](docs/development/milestone-3.md)
- [常见问题排查](docs/development/troubleshooting.md)

首次安装项目依赖并执行完整检查：

```powershell
& .\tools\bootstrap.ps1
& .\tools\check.ps1
```

## 已确定的技术边界

- C++20 提供确定性的回测、撮合、账户、风控与绩效核心。
- Python 3.12 负责数据接入、研究、策略、API 和任务编排。
- Vue 3 + TypeScript 提供仅限家庭局域网访问的 Web 工作台。
- C++ 核心以库、CLI 和 pybind11 扩展三种形态交付；Python Worker 在 Windows 调用该扩展。
- PostgreSQL、Redis 和可选 MLflow 运行于 Docker Desktop/WSL2。
- PostgreSQL 保存事务性元数据；Parquet 保存大规模时序数据和实验明细。
- 本机 SSD 保存活跃数据，NAS 保存数据湖、实验产物和归档。

## 安全提示

任何 Token、密码、NAS 凭证或本地 `.env` 文件都不得提交到版本库。此前若有凭证在聊天或其他非安全渠道中出现，必须先撤销并重新生成，后续只通过本地环境变量或未跟踪的密钥文件注入。
