# 10,000 元独立 ETF Shadow 信号入口

这是备选价格趋势研究基线，不替代原股票红利低波策略。只从已有注册的数据快照读取，不连接券商、不生成订单、不修改 20 万元 M6 账户。

## 运行

1. 使用现有数据采集流程发布含 ETF instruments、trade_calendar、daily_bars、qfq adjusted_daily_bars 的真实数据快照。快照结束日期须与计划日期一致、每个 ETF 至少有共同的 61 个完整交易日；核查供应商来源和复权质量。不要使用 M3 工程 fixture。ETF 标的固定在研究开始时；使用数据页中实际的 instrument_id（不是代码）。
2. 手动维护同日独立影子账户 JSON。以下仅为首次、全现金、尚未交易的初始化模板；实际每日应使用经对账的影子账户净值与持仓权重。保存为 .local/etf-account.json。

```json
{
  "mode": "SHADOW",
  "session": "2026-12-18",
  "initial_capital": "10000",
  "account_version": "initial-001",
  "equity": "10000",
  "peak": "10000",
  "cash_weight": "1",
  "positions": {}
}
```

3. 在仓库根目录，收盘数据完全发布后执行（替换占位符，不是实际交易建议）：

```powershell
uv run python tools/daily_plan/etf_signal.py --snapshot-id <快照ID> --as-of 2026-12-18 --instrument-id <ETF1的instrument_id> --instrument-id <ETF2的instrument_id> --account .local/etf-account.json --output .local/etf-signals/2026-12-18.json
```

在 stdout 和指定 JSON 查看 INCREASE/REDUCE/HOLD（相对于输入权重的研究意向）、动量、波动率、目标现金及阻塞原因。BLOCKED 退出码为 1，不得沿用旧信号。RESEARCH_TARGETS 也绝不是可执行订单；不能据此自动下单。

## 初始研究假设

- 60 个交易日动量为正且超过 60 日均线，年化日收益样本波动率不超过 25%，20 日平均成交额不低于 2,000 万元。
- 按动量排序最多两只，各 25%，至少保留 50% 现金；没有合格标的时目标为全现金。
- 自影子净值峰值回撤达 5% 时只减仓，总目标暴露不高于 25%；达 10% 时目标为全现金。
- 全部阈值是未回测的研究假设，并不是收益预测、风险保证或止损保证。跨境、杠杆及特殊交易机制产品未单独建模，应由研究员事先约束标的池。
- 输出依据复权收盘价做因子计算，目标价值不是成交价或手数；当前状态缺失或次日状态未知仍可以研究，但不能执行。未计佣金、滑点、整手、T+1、限价、现金结算；下一步须由现有撮合核心模拟并核查实际成交。
- 尚未联调本机 PostgreSQL、真实数据 provider、Windows 调度或 Web 页面。未取得真实数据，无法列出真实行情信号。现有代码只能验证收盘快照的完整性与基本来源标识，不能独立证明真实数据准确性或无未来偏差。

## 工程验证

```powershell
uv run python -m unittest discover -s tools/daily_plan -p "test_etf_signal.py" -v
```

测试使用合成行情，禁止用于投资业绩验证。后续需开展样本外、费用后、不同市场阶段回测及连续模拟账户对账。
