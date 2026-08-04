# 总体系统架构

## 1. 架构原则

1. **确定性核心**：撮合、账本、风控和绩效的同一输入必须产生同一输出。
2. **模块化单体**：共享领域模型和统一版本，首期不拆分微服务；耗时任务通过独立 Worker 隔离。
3. **单向依赖**：Web 只调用 API；策略只调用稳定上下文；数据源只由 Provider 层访问。
4. **元数据与明细分离**：PostgreSQL 是事务和索引事实来源，Parquet 是大规模不可变明细事实来源。
5. **研究与交易同模**：回测和模拟交易复用订单、撮合、账户、风控和绩效模块，只替换时钟和行情来源。
6. **默认安全关闭**：缺数据、版本未发布、账户不平或风控失败时不交易。

## 2. 系统上下文图

```mermaid
flowchart LR
    User["个人研究用户"]
    Browser["局域网浏览器"]
    Sources["AKShare / Tushare"]
    System["量化研究与模拟交易系统"]
    NAS["NAS 数据湖与归档"]

    User --> Browser
    Browser -->|"HTTPS/HTTP on trusted LAN"| System
    System -->|"限速、重试、缓存"| Sources
    System <-->|"Parquet、Manifest、实验产物"| NAS
```

系统不对公网开放。未来券商接口属于系统外部适配器，不进入 MVP 运行链路。

## 3. 模块架构

```mermaid
flowchart TB
    subgraph Presentation["展示层"]
        Web["Vue 3 Web 工作台"]
    end

    subgraph Control["Python 控制与研究层"]
        API["FastAPI / REST / SSE"]
        Jobs["任务与实验编排"]
        Worker["独立 Windows Worker"]
        Research["策略、因子与研究 API"]
        Pipeline["Provider、清洗、校验、发布"]
    end

    subgraph Core["C++20 确定性核心"]
        Binding["pybind11 绑定"]
        Engine["回测事件循环"]
        Orders["目标组合与订单管理"]
        Match["日线撮合与费用"]
        Ledger["账户、现金与持仓账本"]
        Risk["组合与交易风控"]
        Performance["绩效与归因"]
        CLI["quant-core CLI"]
    end

    subgraph State["状态与数据"]
        PG["PostgreSQL"]
        Redis["Redis 短期队列/事件"]
        Local["本机 SSD 热数据"]
        Lake["NAS Parquet 数据湖"]
    end

    Web --> API
    API --> Jobs
    API --> PG
    API --> Redis
    Jobs --> PG
    Jobs --> Redis
    Redis --> Worker
    Worker --> Research
    Worker --> Pipeline
    Worker --> Binding
    Binding --> Engine
    CLI --> Engine
    Engine --> Orders
    Engine --> Match
    Engine --> Ledger
    Engine --> Risk
    Engine --> Performance
    Pipeline --> Local
    Pipeline --> Lake
    Pipeline --> PG
    Engine --> Local
    Worker --> PG
    Worker --> Lake
```

### 3.1 模块职责

| 模块 | 职责 | 不负责 |
|---|---|---|
| Web | 用户交互、图表、编辑器、任务和实验展示 | 直接访问数据文件、数据库或 C++ |
| FastAPI | 输入校验、认证预留、任务创建、查询、SSE | 执行长回测、计算因子、持有账户账本 |
| Jobs/Worker | 幂等领取任务、运行隔离、状态和产物登记 | 定义撮合规则或修改实验结果 |
| Data Pipeline | 数据源适配、标准化、质量检查、版本发布 | 为策略做隐式数据修复、管理交易账户 |
| Research | 因子、股票池、策略上下文、目标组合 | 手工构造订单、绕过风控 |
| C++ Core | 事件循环、撮合、账本、风险、绩效 | 网络 API、第三方数据抓取、Web 展示 |
| PostgreSQL | 事务元数据、状态机、任务和实验索引 | 保存全量行情和高体量每日明细 |
| Redis | 短期任务通知、进度和日志事件 | 作为最终任务状态或账本事实来源 |
| Parquet | 不可变时序数据、快照和实验明细 | 事务锁、账户余额的在线更新 |

## 4. C++、Python 与 Web 的调用关系

```mermaid
sequenceDiagram
    actor U as 用户
    participant W as Vue Web
    participant A as FastAPI
    participant P as PostgreSQL
    participant R as Redis
    participant K as Windows Worker
    participant S as Python Strategy
    participant C as C++ quant_core

    U->>W: 提交回测配置
    W->>A: POST /api/v1/backtests
    A->>P: 创建任务和幂等键
    A->>R: 发布任务 ID
    A-->>W: 202 Accepted + task_id
    K->>R: 消费任务 ID
    K->>P: 原子领取任务
    K->>S: 加载代码快照和参数
    K->>C: pybind11 调用 BacktestRequest
    loop 每个交易日
        C->>S: on_after_close(read-only context)
        S-->>C: TargetPortfolio
    end
    C-->>K: BacktestResult + artifacts
    K->>P: 提交实验索引和最终状态
    K->>R: 发布进度/日志事件
    W->>A: GET 结果 / SSE 进度
    A-->>W: 指标、图表数据和产物链接
```

Worker 进程隔离 API 与用户策略。即使自由模式策略异常退出，API 仍可报告任务失败。C++ CLI 用于诊断、自动化测试和未来无 Python 场景，但与 pybind11 共用同一核心库。

## 5. 部署结构

```mermaid
flowchart LR
    subgraph LAN["家庭局域网"]
        Client["PC / 平板浏览器"]

        subgraph Win["Windows 11 主机"]
            WebDev["Vite 开发服务 / 静态 Web"]
            API["Python 3.12 FastAPI"]
            Worker["Python 3.12 Worker"]
            Core["MSVC C++20 quant_core"]
            Cache["SSD 热数据与 staging"]

            subgraph WSLDocker["Docker Desktop + WSL2"]
                PG["PostgreSQL"]
                Redis["Redis"]
                MLflow["MLflow 可选 profile"]
            end
        end

        NAS["DXP2800 SMB NAS"]
    end

    Client --> WebDev
    WebDev --> API
    API --> PG
    API --> Redis
    Redis --> Worker
    Worker --> Core
    Worker --> Cache
    Worker --> PG
    Worker <--> NAS
    MLflow --> PG
    MLflow --> NAS
```

### 5.1 部署约束

- Windows 直接挂载 SMB；MVP 不让容器直接挂载 NAS，避免凭证、UID 和文件锁差异。
- PostgreSQL 数据目录使用 Docker volume/本机 SSD，不放 SMB。
- API 和 Web 可绑定局域网地址，数据库、Redis 和 MLflow 默认只绑定回环地址或 Docker 私网。
- 开发期 Web 使用 Vite；稳定发布后构建静态文件，由轻量反向代理提供，并只代理 `/api/v1`。
- Worker 并发默认 1。16GB 内存下只有通过基准测试后才提高并发。

## 6. 完整数据流

```mermaid
flowchart LR
    A["AKShare 主源"] --> P["MarketDataProvider"]
    T["Tushare 补充/校验"] --> P
    P --> B["Bronze staging"]
    B --> V["Schema、主键、OHLC、日期、覆盖率校验"]
    V -->|"失败"| Q["隔离区 + 质量报告"]
    V -->|"通过"| S["Silver 标准真实价数据"]
    S --> G["Gold 复权行情与因子"]
    S --> M["发布 Manifest"]
    G --> M
    M --> PG["PostgreSQL 数据版本登记"]
    S --> L["本机热镜像 / NAS Parquet"]
    G --> L
    L --> C["C++ IDataPortal"]
    C --> E["回测、撮合、账本、绩效"]
    E --> X["实验 Parquet 产物"]
    X --> I["PostgreSQL 实验索引"]
    I --> API["FastAPI"]
    X --> API
    API --> WEB["Web 图表与明细"]
```

任何策略只能引用由 `published` 成员组成并已验证的不可变数据快照。Bronze/Silver/Gold 处理不得悄悄覆盖已发布文件；修订必须生成新版本，回测请求必须显式切换到新的 `data_snapshot_id`。

## 7. 回测事件流

```mermaid
flowchart TD
    Start["解析并校验 BacktestRequest 1.1"] --> Load["验证并锁定 data_snapshot_id、代码和规则"]
    Load --> Init["初始化日历、账户、策略和随机种子"]
    Init --> Next{"还有交易日？"}
    Next -->|"否"| Final["计算最终指标并封存实验"]
    Next -->|"是"| Release["释放上一交易日买入的 T+1 可卖数量"]
    Release --> Corp["盘前应用当日可见公司行为"]
    Corp --> Open["开盘处理此前待成交订单"]
    Open --> Match["停牌/涨跌停/流动性/滑点/费用撮合"]
    Match --> Ledger["原子更新现金、持仓、冻结量和成交"]
    Ledger --> Value["用真实价估值并执行日内风险检查"]
    Value --> Close["收盘冻结截至 T 日可见的数据视图"]
    Close --> Signal["策略 on_after_close 生成 TargetPortfolio"]
    Signal --> Risk["组合风控、手数取整、资金校验和订单生成"]
    Risk --> Queue["订单最早进入 T+1 开盘队列"]
    Queue --> Snap["保存资产、持仓、订单、拒单和日志快照"]
    Snap --> Next
```

强制不变量：策略在 T 日产生的任何目标不得进入 T 日撮合；数据上下文不得访问晚于当前事件时间的数据。

## 8. 模拟交易事件流

```mermaid
flowchart TD
    Trigger["手动触发；稳定后由计划任务触发"] --> Update["更新当日数据到 staging"]
    Update --> Validate["质量校验和跨源检查"]
    Validate --> Healthy{"数据可发布？"}
    Healthy -->|"否"| Halt["关闭全局交易开关并报警"]
    Healthy -->|"是"| Publish["发布新数据版本"]
    Publish --> Reconcile["核对现金、持仓、历史订单和账本"]
    Reconcile --> Balanced{"账户一致？"}
    Balanced -->|"否"| Halt
    Balanced -->|"是"| Factors["计算因子和目标组合"]
    Factors --> Guard["组合与账户风险检查"]
    Guard --> Allowed{"所有检查通过？"}
    Allowed -->|"否"| Halt
    Allowed -->|"是"| Orders["生成带幂等键的待成交订单"]
    Orders --> Match["按交易日和开盘模型模拟撮合"]
    Match --> Ledger["事务更新成交、现金与持仓"]
    Ledger --> Report["净值、核对、日报和运行清单"]
```

模拟交易的时钟由已发布交易日历驱动。任务重复执行必须识别相同账户、策略、信号日和目标版本，不能重复生成订单或成交。

## 9. 技术选型基线

| 领域 | 选择 | 理由 |
|---|---|---|
| C++ | C++20、MSVC、CMake、Ninja、vcpkg、pybind11 | Windows 原生调试、稳定 ABI 边界和可测试核心 |
| Python | Python 3.12、uv、Polars/PyArrow、DuckDB、FastAPI、Pydantic | A 股数据生态、列式处理、Schema 校验和研究效率 |
| Web | Vue 3、TypeScript、Vite、Pinia、Vue Router、Element Plus、ECharts、Lightweight Charts、Monaco | 成熟中文生态、高密度终端 UI 和代码编辑能力 |
| 服务 | PostgreSQL、Redis；MLflow 可选 | 事务事实、短期事件与成熟实验辅助能力 |
| 格式 | Parquet + Arrow Schema + JSON Manifest | 跨语言、列式压缩、版本化和零供应商锁定 |
| 接口 | REST/JSON + SSE；进程内 pybind11 | 浏览器兼容、任务状态简单、Windows 端低摩擦集成 |

## 10. Monorepo 目录基线

M1 按以下职责创建工程骨架；目录名称是跨文档、构建脚本和 CI 的稳定约定：

```text
quant/
├── cpp/
│   ├── include/quant/         # 稳定 C++ 公共头文件
│   ├── src/                   # 领域与应用实现
│   ├── bindings/python/       # pybind11 适配层
│   ├── apps/cli/              # quant-core CLI
│   └── tests/
├── python/
│   ├── src/quant/             # api、backtest、control、data、worker、auth
│   └── tests/
├── web/                       # Vue 3 工作台
├── schemas/                   # Arrow/Parquet、JSON Schema 和版本说明
├── database/
│   ├── migrations/
│   └── seeds/
├── deploy/
│   ├── compose/
│   └── scripts/
├── configs/                   # 可提交的默认配置；不包含密钥
├── docs/
│   └── architecture/
├── tools/                     # 检查、数据诊断和验收入口
├── CMakeLists.txt
├── CMakePresets.json
├── pyproject.toml
├── package.json               # 仅在需要全仓前端命令时存在
├── vcpkg.json
├── .env.example
└── README.md
```

依赖方向保持为“适配层 → 应用层 → 领域层”。`cpp/src` 不反向依赖 Python/Web；`python/src/quant/data` 的具体 Provider 只由采集入口（`data/cli.py`、Worker）引用；运行生成的 `data`、`artifacts`、`logs` 和本地配置不进入 Git。
