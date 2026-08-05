# ADR-0006：规则派生市场状态与腾讯 ETF 复权因子

- 状态：Accepted
- 日期：2026-08-05

## 背景

ADR-0005 允许快照缺少市场状态数据集，但代价是真实数据回测无涨跌停/停牌约束。
免费数据源现状：AKShare 的东财接口被屏蔽、新浪不提供停牌/涨跌停与 ETF 复权价。
为补齐数据边界，需要在可审计的规则/派生基础上恢复这些约束。

## 决策

### 涨跌停价与停牌状态为规则派生（Gold 层）

- `quant-data derive-market-state` 从锁定的 Silver 版本（daily_bars、instruments、
  trade_calendar）派生 `price_limits` 与 `trading_status`，发布到 gold 层。
- 涨跌停规则版本化（`cn-2024-v1`）：主板 ±10%（ST ±5%）、创业板/科创板 ±20%、
  北交所 ±30%、ETF ±10%；价格按 0.01 元档位四舍五入；无前收盘的窗口边缘日不生成。
- 停牌状态：锁定交易日历 ∩ 上市区间内，无 K 线的交易日标记 `suspended`；上市前/
  退市后不生成。缺行只在锁定日历与上市区间内被解释为停牌，绝不越界推断。
- `trading_status`/`price_limits` 因此加入 `GOLD_DERIVED_DATASETS`（物理 gold 层，
  契约仍为 silver 的 Arrow schema；消费端按 dataset 名读取，不感知分层）。
- ETF 不在 AKShare instruments 端点覆盖内：派生时为缺失证券合成 listing 行
  （`source=derived-listing`，上市边界取观测 K 线窗口），保证派生可审计。

### ETF 复权因子为腾讯同源逆推

- `quant-data derive-etf-factors` 调用腾讯 `stock_zh_a_hist_tx`（qfinfo2，未被屏蔽）
  获取同一 ETF 的不复权与 qfq/hfq 序列，按共同交易日末日 close 比值推出规范化因子
  （`research_price = real_price * factor`），发布为 `adjustment_factors`（silver）。
- 因子为纯比率，不绑定价格源；推导中出现的除法结果量化到 10 位小数。

## 结果

正面：

- 真实数据快照恢复为六成员：涨跌停拒单、停牌保留在真实回测中生效
  （2024 年 600000 回测产生 1 次涨跌停拒单，已验证）。
- ETF（510300）具备完整链路：日 K、复权因子、Gold 复权、涨跌停/停牌派生，
  可作为研究标的独立建快照。

代价：

- 派生的涨跌停/停牌不是交易所原始公告：规则版本变化时旧派生不自动重算
  （需新派生版本）。
- 腾讯复权口径（复权基准日）可能与交易所/其他源存在微小差异；因子逆推以
  末日比值为准并在 `source` 列标注 `rule-derivation:tencent-adjusted`。
- 缺失证券的 listing 边界为派生推断，可能掩盖早期停牌（窗口外无判定）。

## 被否决方案

- 等待东财接口恢复：不可控且当前被屏蔽。
- 用 volume=0 推断停牌：与“absence is not suspension”原则冲突。
- 直接复用其他源的停牌公告：无免费稳定源，且引入跨源口径不一致。
