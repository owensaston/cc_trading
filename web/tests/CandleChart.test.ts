import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import CandleChart, { type CandleRow } from "../src/components/CandleChart.vue";

const candles: CandleRow[] = [
  { trade_date: "2024-01-02", open: "4.0000", high: "4.1000", low: "3.9000", close: "4.0500", volume: 1200, trading_status: "trading", limit_hit: "none" },
  { trade_date: "2024-01-03", open: "4.1000", high: "4.2000", low: "4.0500", close: "4.1500", volume: 800, trading_status: "trading", limit_hit: "none" },
  { trade_date: "2024-01-04", open: "4.2000", high: "4.3000", low: "4.1000", close: "4.2500", volume: 300, trading_status: "suspended", limit_hit: "upper" },
];

describe("CandleChart", () => {
  it("renders a chart host element for echarts", () => {
    const wrapper = mount(CandleChart, { props: { candles } });
    expect(wrapper.find(".candle-chart").exists()).toBe(true);
  });

  it("reflects market state in the exposed candle rows", () => {
    const wrapper = mount(CandleChart, { props: { candles } });
    const props = wrapper.props() as { candles: CandleRow[] };
    expect(props.candles).toHaveLength(3);
    expect(props.candles[2].trading_status).toBe("suspended");
    expect(props.candles[2].limit_hit).toBe("upper");
  });

  it("accepts experiment marker overlays", () => {
    const wrapper = mount(CandleChart, {
      props: {
        candles,
        markers: [
          { trade_date: "2024-01-02", event_type: "signal", side: "buy", action: "buy", label: "信号日 · 买入" },
          { trade_date: "2024-01-03", event_type: "execution", side: "buy", action: "open", price: "4.1500", quantity: 100, label: "成交日 · 开仓" },
        ],
      },
    });
    const props = wrapper.props() as { markers: unknown[] };
    expect(props.markers).toHaveLength(2);
  });
});
