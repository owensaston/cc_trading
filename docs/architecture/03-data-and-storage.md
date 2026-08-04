# 数据与存储规范

## 1. 数据所有权边界

| 数据类别 | 主存储 | 原因 |
|---|---|---|
| 证券/指数元数据、任务、数据版本、策略、实验索引 | PostgreSQL | 需要事务、约束、状态机和查询索引 |
| 模拟账户、现金、持仓、订单、成交、风控事件 | PostgreSQL | 需要强一致更新和幂等约束 |
| 原始/标准/复权行情、财务、因子和公司行为 | Parquet | 数据量大、按列读取、版本不可变 |
| 回测每日资产、持仓、订单、成交和图表数据 | Parquet | 高体量明细与批量分析 |
| 任务进度、短期日志事件、任务通知 | Redis | 短生命周期、低延迟；丢失后可由 PostgreSQL 恢复 |
| 当前研究数据、下载 staging、查询缓存 | 本机 SSD | 高频读写和低延迟 |
| 已发布历史数据、实验产物、模型和归档 | NAS | 容量优先、长期保存 |

PostgreSQL 不保存全量行情；Parquet 不承担在线账户余额、任务锁或订单状态机。MLflow 是实验的辅助目录和 UI，不替代系统自己的实验 Manifest 与 PostgreSQL 索引。

## 2. 数据湖分层

### 2.1 Bronze

- 尽可能保留数据源字段和语义，同时附加 `source`、`source_endpoint`、`requested_at_utc`、`received_at_utc`、请求范围、原始行号和采集任务 ID。
- 原始字段名不得直接成为策略公共接口。
- 相同请求重试可复用内容哈希；数据源返回不同内容时生成新采集版本。

### 2.2 Silver

- 使用统一证券标识、交易所、资产类型、单位和标准字段。
- 日 K 同时保存不复权 OHLC、前收盘、成交量、成交额、涨跌停价、停牌/ST 状态和复权因子。
- 主键通常为 `(instrument_id, trade_date)`；包含版本时由 Manifest 确定版本，文件内部不以“最新”覆盖旧版本。
- 数据按 `(instrument_id, trade_date)` 排序，方便 C++ 顺序读取和 DuckDB/Polars 扫描。

### 2.3 Gold

- 保存由明确 Silver 版本派生的复权行情、因子、特征、目标组合和研究数据集。
- 每个派生数据集记录输入版本、转换代码哈希、参数和 Schema 版本。
- Gold 数据不得回写或修补 Silver。

## 3. 建议目录布局

逻辑根目录由配置提供，不在代码中硬编码盘符或 UNC 地址。

```text
data-lake/
├── bronze/
│   └── source=akshare/dataset=daily_bars/ingest_date=YYYY-MM-DD/
├── silver/
│   └── dataset=daily_bars/asset_type=equity/exchange=SSE/year=YYYY/month=MM/
├── gold/
│   └── dataset=adjusted_bars/asset_type=equity/exchange=SSE/year=YYYY/month=MM/
├── manifests/
│   └── dataset=<name>/version=<immutable-id>/manifest.json
├── experiments/
│   └── experiment_id=<immutable-id>/
├── quarantine/
├── staging/
└── archive/
```

规则：

- 以年/月分区，不按单证券分文件；目标文件大小在实现阶段通过基准测试控制，避免大量小文件。
- 当前月可以在 staging 中重建，但发布后必须以新数据版本原子切换 Manifest。
- 本机热镜像和 NAS 使用相同相对路径；配置只改变根目录。
- 文件名不能承担版本真相，消费者必须先解析 Manifest。

## 4. 发布状态机

```mermaid
stateDiagram-v2
    [*] --> collecting
    collecting --> validating: 采集完成
    validating --> quarantined: 校验失败
    validating --> staged: 校验通过
    staged --> publishing: 获取发布锁
    publishing --> published: 文件落位并提交 Manifest
    publishing --> failed: I/O 或事务失败
    quarantined --> validating: 修复规则后重跑新任务
    failed --> validating: 清理未提交 staging 后重试
    published --> [*]
```

### 4.1 原子发布协议

1. 为任务生成唯一 `dataset_run_id` 和幂等键。
2. 所有文件写入本机 staging，并完成 fsync/关闭句柄。
3. 计算每个文件的 SHA-256、行数、列统计和总数据指纹。
4. 执行 Schema、业务和覆盖率校验，生成质量报告。
5. 将文件复制/移动到版本目录；跨本机与 SMB 不能假设重命名原子性，因此先写临时名、校验远端哈希，再提交最终 Manifest。
6. 在 PostgreSQL 单事务中插入数据版本、文件列表和 `published` 状态。
7. 只有 PostgreSQL 已提交且 Manifest 完整的版本才可见；中断产生的孤儿文件由清理任务回收。

不得将失败版本就地改成成功内容。修复数据或逻辑后必须产生新版本，并通过 `supersedes_version_id` 建立关系。

## 5. Manifest 最小字段

```json
{
  "manifest_schema_version": "1.0",
  "dataset": "daily_bars",
  "data_version": "immutable-id",
  "status": "published",
  "source": ["akshare"],
  "source_query_window": {
    "start_date": "YYYY-MM-DD",
    "end_date": "YYYY-MM-DD"
  },
  "canonical_schema_version": "daily-bars/1.0",
  "created_at_utc": "RFC-3339 timestamp",
  "published_at_utc": "RFC-3339 timestamp",
  "producer_git_sha": "full commit sha",
  "producer_code_hash": "sha256",
  "row_count": 0,
  "instrument_count": 0,
  "min_trade_date": "YYYY-MM-DD",
  "max_trade_date": "YYYY-MM-DD",
  "files": [
    {
      "relative_path": "...parquet",
      "sha256": "...",
      "row_count": 0,
      "size_bytes": 0
    }
  ],
  "quality_report": {
    "result": "passed",
    "report_relative_path": "...json"
  },
  "supersedes_version_id": null
}
```

Manifest 使用规范化 JSON 后计算自身哈希。路径均为数据湖根目录下的相对路径，避免实验绑定某台机器的盘符。

### 5.1 不可变数据快照

单个数据版本只描述一个数据集，不能作为回测输入的一致性边界。`DataSnapshotManifest 1.0` 因此锁定一次研究运行所需的 `instruments`、`trade_calendar`、`daily_bars` 和 `adjusted_daily_bars` 版本及其 Manifest 哈希；`trading_status`、`price_limits` 与 `corporate_actions` 为可选成员（ADR-0005：缺失市场状态成员时回测按无停牌/无涨跌停约束运行；`corporate_actions` 为事件日数据，不要求逐日覆盖）。

快照创建前必须确认所有必需成员为 `published`、不存在 fatal 质量项、文件与 Manifest 哈希一致且覆盖请求日期窗口（可选成员若存在同样必须满足）。快照一经创建不可修改，M3 的 `ManifestDataPortal` 只接受 `data_snapshot_id`，不连接 PostgreSQL，也不会动态选择“最新”版本。

## 6. 标准日 K Schema 基线

| 字段 | 类型/单位 | 约束 |
|---|---|---|
| `instrument_id` | UTF-8 string | 系统稳定 ID，不使用证券简称作标识 |
| `exchange` | enum | `SSE`、`SZSE`、`BSE` 等 |
| `trade_date` | date32 | 交易所本地交易日 |
| `open/high/low/close/prev_close` | decimal(20,4) CNY | 不复权真实价，非负；满足 OHLC 关系 |
| `volume` | int64 shares | 标准单位为股，禁止“手”混入 |
| `turnover` | decimal(24,4) CNY | 标准单位为元，来源单位需显式换算 |
| `upper_limit/lower_limit` | decimal(20,4) CNY nullable | 由当时规则/来源生成并记录版本 |
| `adjustment_factor` | decimal(24,10) | 复权因子，不直接用于撮合 |
| `is_suspended/is_st` | boolean | 按该交易日可见状态 |
| `source` | string | 数据来源 |
| `source_revision` | string nullable | 来源修订或采集版本 |
| `ingested_at_utc` | timestamp UTC | 采集事件时间 |

复权研究价是 Gold 派生数据。具体前复权/后复权基准必须保存在派生参数中，不能只靠列名猜测。

## 7. 数据质量门禁

### 7.1 必须通过

- Schema、类型、非空和枚举合法。
- 主键无重复；日期属于已知交易日或有明确例外。
- `high >= max(open, close, low)` 且 `low <= min(open, close, high)`。
- 价格、成交量、成交额非负；停牌与零成交的组合符合规则。
- 证券代码在相应时点存在；上市前和退市后的行情不得静默出现。
- 新版本相对前版本的行数、覆盖日期、证券数和缺失率变化在阈值内。

### 7.2 告警或隔离

- AKShare 与 Tushare 在相同键上的价格/成交量差异超过配置阈值。
- 当日全市场覆盖显著下降、交易日历不一致或复权因子异常跳变。
- 历史数据被来源修改但没有修订说明。
- 已退市股票覆盖率未知或明显不足。

质量规则具有严重级别：`warning` 可发布但必须披露；`error` 禁止发布；`fatal` 同时关闭模拟交易开关。

## 8. 覆盖率与幸存者偏差

- 每个版本生成按年份、交易所、上市/退市状态统计的覆盖报告。
- 股票池必须支持 point-in-time 证券主数据，不能使用当前股票列表回填历史。
- 免费来源无法提供完整历史退市数据时，报告必须标记 `survivorship_bias_status=unresolved`，Web 和实验摘要展示警告。
- 数据缺口不会用未来已知信息自动补齐；任何人工修复都作为新来源和新版本记录。

## 9. PostgreSQL 约束基线

- 所有事务实体使用不可变主键；实验和数据版本建议使用按时间可排序的 UUIDv7，业务幂等另设唯一键。
- 账户、订单、成交表均含 `account_id`；策略、实验和任务含 `user_id`，但首期不实现多租户授权。
- 订单幂等键至少覆盖账户、策略版本、信号交易日、证券和目标版本。
- 成交更新采用数据库事务和账本分录；禁止只更新“当前余额”而不保留可审计分录。
- 价格/金额使用 `NUMERIC(...,4)`；数量使用 `BIGINT`；事件时间使用 `TIMESTAMPTZ`；交易日使用 `DATE`。

## 10. 生命周期与恢复

- staging、下载缓存和成功任务的临时文件按配置周期清理；已发布版本和已引用实验产物不得自动删除。
- 本机保存最近活跃数据的热镜像；NAS 不可用时允许研究已缓存版本，但禁止发布声称已归档的新版本。
- PostgreSQL 定期逻辑备份到 NAS；恢复演练必须验证数据库索引与 Parquet Manifest 的引用一致性。
- 实验产物支持从本机 staging 校验后归档到 NAS；归档失败时实验标记 `completed_unarchived`，不可伪装为完全完成。
