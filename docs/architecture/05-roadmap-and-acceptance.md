# 路线图与验收矩阵

## 1. 实施顺序与退出条件

### M0：需求基线和总体架构（已完成）

交付需求、架构图、数据/存储规则、公共接口、ADR、风险和追踪矩阵。退出条件是本文档索引中的所有材料一致，且没有未决定的高影响架构问题。

### M1：开发环境和项目骨架（已完成）

- 初始化私有 Monorepo、CMake/vcpkg、uv Python 3.12、Node、Docker Compose、配置、结构化日志与本地检查脚本。
- 启动 PostgreSQL 和 Redis；MLflow 使用可选 Compose profile。
- 建立 C++/Python/Web 最小构建和单元测试，不加入量化业务逻辑。
- 退出条件：干净环境可以按 README 完成构建、测试、服务健康检查和密钥扫描。

### M2：数据基础设施（严格收口完成）

- 实现 Provider 抽象、AKShare、Tushare 能力框架、证券主数据、交易日历、日 K、校验、Manifest、Parquet 和本地/NAS 配置。
- 补齐采集前请求幂等、分段检查点与恢复、原始 Bronze envelope、严格 Schema/有效期/漂移门禁、同请求系列覆盖比较和不可变数据快照。
- 退出证据：完整 Python 门禁连续两次通过；空库前向迁移、发布/归档失败语义和快照完整性均有自动化覆盖。

### M3：C++ 最小回测引擎（已完成）

- 实现 Arrow/Parquet 读取、事件循环、目标组合、T+1、撮合、费用、账户、持仓、订单、成交、基础绩效、CLI 和 pybind11。
- 实现 20/60 均线 ETF 基准策略及多证券固定夹具。
- 已完成固定快照、定点数、数据门户、事件循环、交易规则、策略、绩效、CLI/pybind 和确定性产物的原生验证。
- 大规模实验明细已落为 ZSTD Parquet，并由实验 Manifest 校验哈希与行数。
- 退出证据：Windows MSVC Release 构建、CTest、CLI、pybind、app-local Arrow DLL、Python 原生契约、固定黄金哈希、篡改检测、列裁剪与基于日期统计的 row-group 下推均通过；vcpkg baseline 保留为完整依赖构建选项，默认离线门禁复用 uv 锁定的 PyArrow wheel。

### M4：API 与 Web 工作台闭环（已实现）

- 已实现单用户 Argon2 登录、CSRF 会话、受控策略不可变版本、PostgreSQL 租约任务、Redis 降级通知、独立受限子进程、SSE 断点续传和实验索引。
- 已实现深色 Web 工作台的数据、策略、回测任务和实验页面，并展示净值、回撤、指标、订单、成交、持仓、日志及明确标识的 510300 ETF代理基准。
- 已修正管理员 CLI 为正式的 `quant-auth bootstrap-admin` 子命令，并提供显式确认、哈希校验和幂等语义的 M3 工程夹具注册命令，首次启动不再依赖手工改库。
- 退出证据：Python静态检查与离线测试、Windows原生构建/CTest/pybind契约、Web类型构建/单测和生产依赖审计通过；真实 Chrome 已完成登录、策略版本、回测任务、Worker、SSE、实验图表和刷新恢复闭环。

### M5：实验复现与 K 线研究视图（已实现）

- 已实现按不可变请求、策略版本与数据快照的引擎重放，哈希比对结果记录于 `experiment_replays`，重放写入独立 artifact root 以绕过引擎缓存路径。
- 已实现实验复现信息落库（引擎版本、git SHA、代码哈希、环境锁）、列表分页、多实验对比页与 NAS 归档任务（逐文件 SHA-256 复验）。
- 已实现快照范围的行情 API（实际/前复权/后复权、成交量、停牌/ST/涨跌停状态、涨跌停命中）与 Python 哈希校验读取器，以及 K 线研究视图和实验订单/成交/拒单叠加（区分信号日与 T+1 执行日）。
- 行情视图支持按代码/名称/交易所搜索证券并显示证券号（`600000.SSE 浦发银行`），默认仅列出快照内有日 K 的证券（`with_bars`），可切换全部证券。
- 回测门户将 `trading_status`/`price_limits` 降为可选成员（ADR-0005）：真实数据快照可直接回测，E2E 回测闭环运行于真实数据；M3 工程夹具退出运行时，仅保留为离线原生回归输入。
- 退出证据：原生黄金哈希 `d0fbd5…` 回归不变；重放哈希匹配/失配均有自动化覆盖；快照读取器在合成快照上验证哈希校验、篡改检测与范围拒绝；`check-m4.ps1 -RunDatabase -RunE2E` 通过。
- MLflow 镜像保持可选，未引入依赖。

### M6：Strategy Lifecycle & Multi-Strategy Portfolio

状态：**已实现（研究与 Shadow/Paper 闭环）**

- 实现策略版本生命周期、状态事件、策略评估、样本外/Walk-Forward/成本压力门槛和可追溯评估报告。
- 实现不可变组合版本、策略 Sleeve 合并、固定权重分配器、策略收益相关性、组合归因和组合风险事件。
- 接入 20 万元单模拟账户，完成 Shadow/Paper 每日流程、交易开关、账户核对、手动触发、运行报告和任务幂等。
- `LIVE` 仅保留接口和状态定义，M6 不连接真实券商、不生成真实订单。
- 详细领域对象、状态机、存储和 API 见 [M6 设计](07-m6-strategy-lifecycle-and-multi-strategy-portfolio.md)。
- 退出证据：状态机、评估、组合合并、重复任务、故障恢复、数据异常、风控阻断和账户核对测试已覆盖；完整 Python/Web/C++/Compose gate 通过。连续生产仿真和自动调度仍保持关闭。

### M7 以后：AI 研究与策略扩展

依次完成红利低波、综合多因子、AI 研究助手、结构化策略生成和策略进化。AI 生成的候选版本必须复用 M6 的回测、评估、生命周期和组合准入流程，不能直接进入模拟账户。

## 2. MVP 需求追踪矩阵

| # | MVP 能力 | 负责模块/接口 | 里程碑 | 可执行验收 |
|---:|---|---|---|---|
| 1 | Monorepo 初始化 | 构建与仓库规范 | M1 | 根目录结构、忽略规则、README 和检查脚本存在 |
| 2 | Windows/WSL2/Docker 环境 | 部署配置 | M1 | 环境诊断报告通过，所有必需命令版本符合约束 |
| 3 | PostgreSQL 基础服务 | Compose、迁移 | M1 | 健康检查通过，迁移可向前执行并在空库重建 |
| 4 | NAS 和本机数据目录 | 存储配置 | M2 | 本机/NAS 写读校验、哈希与不可用降级场景通过 |
| 5 | 统一配置管理 | Python/C++ 配置适配器 | M1 | 默认、环境覆盖和密钥脱敏测试通过 |
| 6 | AKShare 接入 | `MarketDataProvider` | M2 | 固定请求得到带来源元数据的 Bronze 数据 |
| 7 | Tushare 补充框架 | Provider 能力接口 | M2 | 无 Token 时安全禁用；权限不足返回结构化能力错误 |
| 8 | A 股证券主数据 | Silver `instruments` | M2 | 上市、退市、交易所和历史状态覆盖报告通过 |
| 9 | 交易日历 | Silver `trade_calendar` | M2 | 沪深日历一致性和边界日期测试通过 |
| 10 | 日 K 下载 | Provider/Pipeline | M2 | 支持分段、重试、限速和断点续传 |
| 11 | 清洗与校验 | Data Quality Gate | M2 | 重复键、坏 OHLC、异常覆盖率均被拒绝发布 |
| 12 | Parquet 落盘 | Data Publisher | M2 | Schema/分区/排序/哈希与原子发布测试通过 |
| 13 | 数据版本记录 | Manifest、PostgreSQL | M2 | published 版本不可修改，修订生成新版本 |
| 14 | C++ 读取标准日 K | `IDataPortal` | M3 | 读取 Python 生成的固定 Parquet，类型和数值一致 |
| 15 | C++ 最小回测循环 | `BacktestApplicationService` | M3 | 固定夹具事件顺序与黄金日志一致 |
| 16 | 简单基准策略 | `IStrategy`/Python 策略 | M3 | 20/60 均线信号边界、预热期和现金状态正确 |
| 17 | T+1、次日开盘 | 事件循环、`IMatcher` | M3 | T 日信号无 T 日成交；买入股当日不可卖 |
| 18 | 费用、滑点、基本涨跌停 | `IMatcher`、规则版本 | M3 | 基准/高滑点、最低佣金和涨跌停拒单测试通过 |
| 19 | 实验记录 | Experiment Manifest | M3/M5 | 请求、代码、数据、环境、明细和哈希齐全；重放可比对哈希 |
| 20 | 基础 Web 工作台 | Vue 应用 | M4 | 深色主题、红涨绿跌、关键状态可访问 |
| 21 | Web 发起回测 | REST、任务状态、Worker | M4 | 幂等提交、取消、失败和 SSE 断线恢复通过 |
| 22 | 展示结果明细 | Experiment API/Web | M4 | 净值、回撤、指标、订单、成交、持仓和日志一致 |
| 23 | 至少一个基准 | Performance/Web | M4 | 策略和 510300 沪深300 ETF代理使用一致交易日并正确对齐 |
| 24 | K 线研究视图 | Market API/Web | M5 | 真实/复权日 K、成交量、交易状态与实验买卖点使用同一快照并逐行一致；按代码/名称搜索证券并显示证券号，默认仅列快照内有日 K 的证券 |
| 25 | 自动化验收脚本 | 全仓测试工具 | M1-M5 | 单命令运行静态检查、单测、契约测试和 E2E |
| 26 | 实验重放验证 | Worker/Experiment API | M5 | 重放哈希匹配/失配记录于 `experiment_replays`，失配不伪造成功 |
| 27 | 实验对比与归档 | Experiment API/Web | M5 | 对比曲线按共同交易日对齐；归档任务逐文件复验 SHA-256 |
| 28 | 策略生命周期 | Control API/Web | M6 | 版本状态只能按状态机迁移；迁移事件、原因、评估与 `state_revision` 可审计 |
| 29 | 策略评估与门槛 | Evaluation service/Web | M6 | PASS/RESEARCH/REJECT、角色指标、硬门槛和缺失原因持久化且不可伪造 |
| 30 | 不可变组合版本 | Portfolio API/Web | M6 | 成员资格、权重、现金储备和风险约束校验通过；历史版本不可原地修改 |
| 31 | Shadow/Paper 运行 | Worker/PortfolioRun API | M6 | 运行具备幂等任务、输入/输出哈希、阻断原因、分配结果和账户核对 |
| 32 | 组合分析与归因 | Portfolio analytics/Web | M6 | 共同交易日、相关矩阵、回撤、策略贡献、暴露和 availability 可解释 |
| 33 | LIVE 保护 | API/Worker/Web | M6 | 所有 LIVE 路径返回 `LIVE_EXECUTION_NOT_SUPPORTED`，不创建订单 |
| 34 | 商用化研究工作台 | Vue 3/TypeScript | M6 | 浅色/暗色、统一状态组件、移动端只读降级、OpenAPI 类型生成和完整 gate 通过 |

## 3. 测试分层

| 层级 | 重点 |
|---|---|
| 单元测试 | 定点运算、费用舍入、交易日、均线、目标取整、状态机 |
| 属性测试 | 现金/持仓不为负、账本借贷平衡、成交不超过订单、复现稳定 |
| 契约测试 | Python 生成 Parquet 与 C++ 读取一致；pybind11/CLI 结果一致；REST Schema 一致 |
| 集成测试 | Provider→发布、任务→Worker→实验、PostgreSQL/Redis 故障恢复 |
| 黄金数据测试 | 固定多证券小数据集的逐日订单、成交、资产和日志精确对比 |
| E2E | Web 提交任务到图表和明细展示的完整闭环 |

## 4. 固定多证券测试夹具

测试数据完全由仓库生成，不依赖在线数据源，至少包含：

- 正常交易股票：验证 100 股取整、现金和 T+1。
- 次日涨停股票：验证买单保守拒绝或延期策略。
- 次日跌停股票：验证卖单保守拒绝。
- 停牌后复牌股票：验证待处理订单生命周期。
- 最低佣金边界的小额订单。
- 成交额不足导致部分成交或拒单的订单。
- 分红/送股的最小公司行为样例，接口先行，完整市场覆盖可后置。

所有期望结果用真实价和四位小数定点值定义，不能使用近似浮点断言掩盖账本误差。

## 5. 关键验收场景

### AC-001 确定性复现

同一 Git SHA、代码哈希、数据快照、请求和种子运行两次，规范化后的每日资产、订单、成交和指标哈希完全一致。时间戳、机器路径等非确定字段在比较前按协议排除。

### AC-002 禁止未来函数

构造 T+1 才发布的财务/行情值；T 日策略上下文查询不到该值。若尝试请求未来窗口，返回显式错误而非空列表。

### AC-003 信号与成交分离

T 日收盘出现买入信号，T 日订单/成交为空，T+1 开盘才进入可撮合状态；T+1 停牌或涨停时不得成交。

### AC-004 数据幂等与发布

相同幂等键重复运行只生成一个逻辑采集任务和数据版本；发布中断不会产生消费者可见的半版本。

### AC-005 账户守恒

每笔成交后的现金变化等于成交金额、费用和税费的精确组合；资产、冻结量、可用量与账本分录可核对。

### AC-006 交易总开关

数据质量为 `fatal`、账户核对不平、策略未批准或风险服务失败时，不生成新订单且 Web 明确显示阻断原因。

### AC-007 端到端闭环

从固定发布数据版本创建回测，在 Web 中看到正确的任务状态、净值、回撤、指标、订单、成交、持仓、拒单与日志；所有值可追溯到实验文件。

## 6. 环境前置核验

当前已探测到 Git、uv 和 Node.js；当前 `python` 指向独立 VeighNa Python 3.13，且 CMake、MSVC、Ninja、Docker 未在当前 PATH 中发现。M1 必须：

1. 使用 uv 单独安装并锁定 Python 3.12，禁止复用 VeighNa 环境。
2. 核验或安装 Visual Studio Build Tools、MSVC C++ workload、CMake、Ninja 和 Windows SDK。
3. 引导并锁定 vcpkg baseline。
4. 核验 Docker Desktop、WSL2 distro 与资源上限；默认 Worker 并发为 1。
5. 在使用 Tushare 前确认旧 Token 已撤销，新 Token 只存在于未跟踪本地配置。

## 7. 建议提交边界

- `docs: establish milestone-0 requirements baseline`
- `docs: add system, data, and deployment architecture`
- `docs: define interfaces, ADRs, risks, and MVP acceptance`

实现阶段每次提交保持单一职责，不把格式化全仓、依赖升级和业务变更混在同一提交。
