# ADR-0005：回测引擎市场状态数据集可选化

- 状态：Accepted
- 日期：2026-08-04

## 背景

M5 接入真实数据后发现结构性限制：AKShare 不提供 `trading_status`（停牌）与
`price_limits`（涨跌停）数据集，因此真实数据快照只有 4 个成员；而 C++ 回测门户
硬性要求 6 个成员，导致真实数据快照无法回测，E2E 回测闭环被迫依赖 M3 工程夹具。
用户希望彻底移除运行时假数据，回测闭环改用真实数据。

## 决策

- `ManifestDataPortal` 的必需成员缩减为 4 个：`instruments`、`trade_calendar`、
  `daily_bars`、`adjusted_daily_bars`；`trading_status` 与 `price_limits` 降为可选。
- 可选成员缺失时：每日行情状态默认 `trading`（无停牌），不设涨跌停上下限
  （`MarketBar.upper_limit/lower_limit` 保持 `nullopt`）。
- `DailyMatcher` 在涨跌停上下限缺失时跳过涨跌停拒单检查；状态为 `unknown` 或
  `suspended` 时保持原有保守行为（`unknown` 拒绝、`suspended` 不成交）。
- 成员存在但某根 K 线缺对应行时仍抛 `INCOMPLETE_MARKET_SNAPSHOT`（数据一致性
  保护不变）。
- 完整六成员快照（如 M3 夹具）的撮合与结果哈希不变。

## 结果

正面：

- 真实数据快照可直接回测，E2E 回测闭环不再依赖工程夹具，fixture 退出运行时。
- 无涨跌停约束的语义符合数据现状：缺失不是"零涨跌停"，而是"无数据可判"。

代价：

- 缺市场状态数据的回测不触发涨跌停拒单与停牌日保留（用户需知晓该边界）。
- fixture 的 published 版本记录按不可变设计仍保留在数据库中，无法物理删除。

## 被否决方案

- 保持六成员硬性要求并继续依赖 fixture：无法满足"删除假数据"的目标。
- 在 Python 层合成默认 status/limits 数据：伪造市场状态，违反数据诚实原则。
