# ADR-0004：实验重放、归档与快照范围行情读取

- 状态：Accepted
- 日期：2026-08-04

## 背景

M4 完成实验闭环后，实验的可复现性只停留在“确定性哈希存在”层面：没有入口从
不可变请求与策略版本重新执行引擎，Python 侧也没有等价于 C++ `ManifestDataPortal`
的哈希校验读取路径。M5 需要回答“同一实验能否再次得到同一哈希”，并把行情研究视图
绑定到已验证的不可变快照。

## 决策

### 重放

- 重放是带幂等键的 `replay` 任务：先经原生 verifier 校验产物，再读取不可变
  `request.json` 与 `strategy_versions.source`，重新执行引擎并比对
  `deterministic_result_hash`。
- 重放写入独立 artifact root（`artifact_root/replays/<task_id>`），使引擎的
  “目录已存在即缓存命中”路径不可能跳过真实执行。
- 每次重放追加一条不可变 `experiment_replays` 记录；哈希失配是记录为 `hash_matched=false`
  的证据，而不是任务失败——它正是环境漂移的信号。`experiments` 行永不被修改
  （不可变触发器不变）。

### 归档

- 归档是带幂等键的 `archive` 任务，把已验证的实验目录复制到
  `nas_archive_root`（staging + 原子 rename），并逐文件复验 SHA-256。
- 归档状态记录在 `experiment_archive_attempts`（对齐 `dataset_archive_attempts`
  模式），不写入 `experiments` 行；最近一次尝试附加在实验详情响应中。
- MLflow 镜像不纳入本期：仓库 Manifest 与 PostgreSQL 索引始终是事实来源，MLflow
  只是可选镜像，避免扩大门禁面。

### 快照范围行情读取

- 新增 `SnapshotMarketReader`，契约对齐 C++ `ManifestDataPortal`：快照 manifest
  哈希/身份、成员 manifest 哈希、逐文件 SHA-256、列白名单、`year=/month=` 分区
  裁剪与日期窗口校验；拒绝绝对路径、目录穿越、未发布快照、快照外窗口与不可用
  复权策略。
- 涨跌停命中语义与引擎一致（开盘价对上下限比较，`engine.cpp`），ST 使用
  `instruments.is_st` 静态标记；时变 ST 历史不在本期数据边界内。
- 行情 API 只接受快照 ID、证券 ID 与日期窗口，不暴露任意文件路径。

### 复现信息

- `experiments` 增加 `engine_version`、`producer_git_sha`、`producer_code_hash` 与
  `environment_lock_sha256`；原生 manifest 增加 `engine_version` 并将
  `experiment_manifest_version` 提升到 `1.1`。确定性哈希不包含 manifest 内容，
  因此 M3 黄金哈希 `d0fbd5…` 保持不变，并由原生测试回归。

## 结果

正面：

- 重放、对比、归档与 K 线视图全部锚定同一不可变哈希链。
- 哈希失配成为显式证据而非静默错误。
- Python 行情读取首次具备与 C++ 门户同等的完整性校验。

代价：

- `random_seed` 目前惰性（仅参与哈希），重放确定性天然成立，但 seed 参数化行为
  仍为预留。
- 归档复制大目录时无中途取消检查（本地/NAS 复制通常很快）。
- 时变 ST 无历史数据，界面标注为静态标记。

## 被否决方案

- 在 `verify_experiment_json` 内直接重跑引擎：verifier 被要求不产生副作用且保持
  只读，重跑应是有记录的独立任务。
- 重放复用原 artifact root：会命中引擎缓存路径而跳过真实执行。
- 归档状态写进 `experiments` 行：与不可变触发器冲突，且丢失尝试历史。
