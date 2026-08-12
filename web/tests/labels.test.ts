import { describe, expect, it } from "vitest";

import { artifactLabel, factLabel, formatMetricValue, metricLabel, taskTypeLabel, uiLabel } from "../src/utils/labels";

describe("UI 文案映射", () => {
  it("将状态和生命周期枚举转换为统一中文", () => {
    expect(uiLabel("VALIDATED")).toBe("已验证");
    expect(uiLabel("blocked")).toBe("已阻断");
    expect(uiLabel("PENDING")).toBe("等待中");
  });

  it("将任务类型和 Paper 事实字段转换为可读标题", () => {
    expect(taskTypeLabel("portfolio_run")).toBe("组合运行");
    expect(factLabel("available_cash")).toBe("可用资金");
    expect(factLabel("output_sha256")).toBe("输出哈希");
    expect(metricLabel("maximum_drawdown")).toBe("最大回撤");
    expect(metricLabel("annualized_return")).toBe("年化收益");
    expect(metricLabel("annualized_volatility")).toBe("年化波动率");
    expect(metricLabel("rejection_rate")).toBe("拒单率");
    expect(metricLabel("total_fees")).toBe("总费用");
    expect(formatMetricValue("annualized_return", "-0.0702000893")).toBe("-7.02%");
    expect(formatMetricValue("annualized_volatility", "0.1282995547")).toBe("12.83%");
    expect(formatMetricValue("maximum_drawdown", "0.1422031260")).toBe("14.22%");
    expect(formatMetricValue("total_fees", "241.7280")).toBe("¥241.73");
    expect(formatMetricValue("turnover", "1.9461990000")).toBe("194.62%");
    expect(formatMetricValue("sharpe", "-0.5049834945")).toBe("-0.50");
    expect(artifactLabel("orders")).toBe("订单");
  });
});
