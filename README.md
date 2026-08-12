# A股日频量化研究与模拟交易系统

本仓库用于建设一套个人使用、可长期维护、结果可追溯，并为未来实盘接入预留边界的 A 股日频量化研究与模拟交易系统。

当前状态：**M2 已严格收口，M3/M4/M5/M6 已实现，Paper 账户与数据质量平台已形成实现基线**。系统现已具备不可变数据快照、C++20 确定性回测核心，以及单用户登录、受控 Python 策略版本、PostgreSQL 持久任务、独立 Worker、SSE 进度、实验索引和 Vue 研究工作台。M5 补齐了实验重放与哈希验证、复现信息落库、多实验对比与 NAS 归档，以及日 K、成交量、复权切换、证券搜索筛选和回测买卖点叠加的行情研究视图。M6 增加策略生命周期、评估门槛、不可变组合版本、Shadow/Paper 运行、组合分配与归因，并将 Web 重构为浅色优先、支持暗色切换的研究闭环中台。当前增量实现补齐了单一 Paper 账户事实、账户对账、多源数据质量阻断、快照质量 API/CLI，以及任务详情中的策略交易点位 K 线标记。`LIVE` 保留为显式不可用状态，不连接真实券商或生成真实订单。510300 仅作为“沪深300 ETF代理”基准，Windows MSVC 原生构建和 Web/API 自动化门禁均不依赖在线数据源。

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
- [M6 策略生命周期与多策略组合](docs/architecture/07-m6-strategy-lifecycle-and-multi-strategy-portfolio.md)
- [Paper 账户与数据质量平台](docs/architecture/08-paper-account-and-data-quality.md)
- [架构决策记录](docs/architecture/adr/README.md)

## Web 研究闭环

Web 工作台围绕“策略 → 回测 → 实验 → 评估 → 生命周期 → 组合 → Shadow/Paper 运行”组织：

- `/`：Command Center，总览策略状态、任务、数据快照、评估和组合风险。
- `/research/strategies`：策略中心及策略版本生命周期。
- `/research/backtests/new`：分步回测配置与持久任务提交。
- `/research/experiments`：实验列表、详情、比较、重放和归档。
- `/tasks/:id`：回测/重放任务状态、SSE 事件，以及关联实验的策略交易点位。
- `/portfolios`：组合中心、不可变组合版本和策略成员准入。
- `/portfolios/:id/runs/:runId`：Shadow/Paper 运行、分配、风险决定和账户核对。
- `/market`、`/data`、`/tasks`：行情研究、数据健康和任务恢复。
- `/paper`：单一 200,000 元 Paper 账户、持仓、订单、成交、账本、对账和可选调度。

Paper 运行只接受通过多源数据质量门禁的不可变快照。数据中心支持关键字段冲突阻断、非关键字段告警、对账明细和新快照修订入口；所有金额和指标继续以十进制字符串跨越 API、Python 与 C++ 边界。

任务详情中的“策略交易点位”只对 `backtest` 和 `replay` 任务开放，并且只读取当前任务的 `experiment_id`。信号点使用订单创建日，成交点使用 T+1 实际成交日，开仓/加仓/减仓/平仓由成交前后持仓证据判断；证据不足时仅显示买入/卖出，不猜测仓位语义。接口为 `GET /api/v1/experiments/{experiment_id}/trade-points`，不会读取“最新实验”。

设计基线保存在 [Quant Research Workbench design system](design-system/quant-research-workbench/MASTER.md)。桌面端支持完整研究和配置操作；375px 移动端降级为状态、告警和详情只读视图。

## 开发入口

- [里程碑 1 环境、命令与验收](docs/development/milestone-1.md)
- [里程碑 2 数据基础设施与严格收口](docs/development/milestone-2.md)
- [里程碑 3 C++ 最小回测引擎](docs/development/milestone-3.md)
- [里程碑 4 API、Worker 与 Web 工作台](docs/development/milestone-4.md)
- [里程碑 5 实验复现与 K 线研究视图](docs/development/milestone-5.md)
- [里程碑 6 策略生命周期与多策略组合](docs/development/milestone-6.md)
- [常见问题排查](docs/development/troubleshooting.md)

首次安装项目依赖并执行完整检查：

```powershell
& .\tools\bootstrap.ps1
& .\tools\check.ps1
& .\tools\check-m4.ps1
```

## 本地启动

Windows 开发环境建议按以下顺序启动：

```powershell
Copy-Item .env.example .env
& .\tools\services.ps1 -Action up
uv run quant-db upgrade
uv run quant-auth bootstrap-admin
uv run quant-api
uv run quant-worker
```

另开一个 PowerShell 窗口启动 Web：

```powershell
Push-Location web
npm run dev
Pop-Location
```

默认访问地址为 `http://127.0.0.1:5173`，API 为
`http://127.0.0.1:8500`。`bootstrap-admin` 仅在数据库尚未初始化管理员时
执行；重启服务不会覆盖已有管理员凭据。停止 PostgreSQL/Redis 使用：

```powershell
& .\tools\services.ps1 -Action down
```

API 文档入口为 `http://127.0.0.1:8500/api/docs`，健康检查为
`http://127.0.0.1:8500/api/v1/system/health/live`。如果任务详情显示
`Not Found`，通常是 8500 端口仍由旧 API 进程占用；请先确认监听进程属于本项目，
停止旧 `quant-api` 后重新运行 `uv run quant-api`，再刷新 Web。不要为解决该问题
删除数据库或实验产物。

## 已确定的技术边界

- C++20 提供确定性的回测、撮合、账户、风控与绩效核心。
- Python 3.12 负责数据接入、研究、策略、API 和任务编排。
- Vue 3 + TypeScript 提供仅限家庭局域网访问的 Web 工作台。
- Web 只调用 FastAPI；PostgreSQL 是任务事实源，Redis 只负责通知、SSE 唤醒和登录限流。
- 受控策略禁止导入和系统访问，并在有超时、内存上限的独立子进程中执行。
- C++ 核心以库、CLI 和 pybind11 扩展三种形态交付；Python Worker 在 Windows 调用该扩展。
- PostgreSQL、Redis 和可选 MLflow 运行于 Docker Desktop/WSL2。
- PostgreSQL 保存事务性元数据；Parquet 保存大规模时序数据和实验明细。
- 本机 SSD 保存活跃数据，NAS 保存数据湖、实验产物和归档。

## 安全提示

任何 Token、密码、NAS 凭证或本地 `.env` 文件都不得提交到版本库。此前若有凭证在聊天或其他非安全渠道中出现，必须先撤销并重新生成，后续只通过本地环境变量或未跟踪的密钥文件注入。
