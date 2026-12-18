# Self-Sustaining V1：M1 数据与执行接口核验

## 结论

现有仓库已具备 Python 策略回调、受限策略源码执行、不可变数据快照、Arrow 标准数据集、C++ 回测适配器和策略生命周期。M1 已确认可以复用这些边界，不需要新增一套独立回测引擎。

## 可直接复用的数据集

| 数据集 | 当前字段 | 用途 | 缺口 |
|---|---|---|---|
| instruments | instrument_id、代码、交易所、上市/退市日、is_st | 股票池和上市年限过滤 | 历史 ST 状态需要逐日快照/有效期 |
| daily_bars | OHLC、成交量、成交额、trade_date | 60 日波动率、20 日流动性 | 必须确保历史股票池覆盖退市证券 |
| trade_calendar | 交易日历 | 上市交易日数和滚动窗口 | 需锁定沪深交易日历 |
| trading_status | trading/suspended/unknown | 停牌过滤 | 当前可用 |
| price_limits | 涨跌停价 | 严格执行验证 | 当前可用 |
| corporate_actions | effective_date、cash_per_share、action_type | 分红事件候选输入 | **没有 announcement_date，无法证明历史决策时已知** |
| adjusted_daily_bars | 复权价、因子及源版本 | 收益/波动计算 | 需核验复权口径；不得把后复权历史值直接视为 point-in-time |

## 策略运行接口

- 策略入口：`on_after_close(context, parameters)`
- 输出：`TargetPortfolio(positions=...)`
- 每个目标：`TargetPosition(instrument_id, weight: Decimal)`
- 回测请求绑定 data_snapshot_id、strategy_snapshot、universe、日期区间、执行规则版本、费率版本、滑点、风险配置、初始现金和随机种子。
- 策略代码由受限运行时编译；不允许自行导入 provider、访问文件/网络或绕开数据快照。
- Decimal 在 Python/C++ 边界序列化为字符串。

## 关键数据阻断

1. 当前 corporate_actions Arrow schema 只有 effective_date 和 ingested_at_utc，没有 announcement_date。入库时间不能替代真实公告时间。故当前不能声称股息率因子已消除前视偏差。
2. 当前 canonical schemas 没有财务报表快照，也没有 announcement_date / publication_date 字段；质量因子需要新的 point-in-time 财务数据集。
3. 当前 canonical schemas 没有申万行业映射及其历史生效区间；行业 35% 集中度约束暂时无法被可靠执行。
4. instruments 的 is_st 是单个当前字段，不是历史状态时间序列；不能直接用于历史回测过滤。
5. data provider protocol 暴露行情、复权因子、交易状态、价格限制，但尚未定义历史行业/财务/分红公告数据的 provider contract。

## M1 实现策略

本分支新增的 `quant.strategy.self_sustaining` 是纯函数因子计算核心，要求调用方提供已锁定的 point-in-time snapshot，并强制要求分红公告日和财务公告日。它不读取网络、不读取文件、不生成订单。若上游缺失字段，候选会被拒绝或输入校验失败，而不是填充估值。

该模块仅是因子计算基线。它尚未接入 Arrow dataset reader、回测 task worker、组合行业约束和端到端回测。完成这些接入前不得进入 Shadow/Paper。

## 下一步

- 新增带公告日期的现金分红事件数据集；
- 新增财务快照数据集（公告日、ROE、经营现金流、资产负债率）；
- 新增历史行业归属数据集（effective_from/effective_to/source）；
- 为 ST 状态提供历史有效区间；
- 补齐数据 provider、canonical schema、quality gate、snapshot manifest 和 migration；
- 再将因子结果转换为策略目标，交给 C++ 严格交易验证器。
