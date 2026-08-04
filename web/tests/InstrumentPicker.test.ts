import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import InstrumentPicker, { type PickerInstrument } from "../src/components/InstrumentPicker.vue";

const instruments: PickerInstrument[] = [
  { instrument_id: "id-1", exchange: "SSE", local_code: "600000", name: "浦发银行", asset_type: "equity", is_st: false },
  { instrument_id: "id-2", exchange: "SZSE", local_code: "000001", name: "平安银行", asset_type: "equity", is_st: false },
  { instrument_id: "id-3", exchange: "SSE", local_code: "510300", name: "沪深300ETF", asset_type: "etf", is_st: false },
  { instrument_id: "id-4", exchange: "SZSE", local_code: "000656", name: "ST金科", asset_type: "equity", is_st: true },
];

describe("InstrumentPicker", () => {
  it("filters by local code", async () => {
    const wrapper = mount(InstrumentPicker, { props: { instruments, modelValue: "" } });
    const input = wrapper.find("input");
    await input.setValue("600000");
    const items = wrapper.findAll(".picker-item");
    expect(items).toHaveLength(1);
    expect(items[0].text()).toContain("600000.SSE");
    expect(items[0].text()).toContain("浦发银行");
  });

  it("filters by name and shows the ST marker", async () => {
    const wrapper = mount(InstrumentPicker, { props: { instruments, modelValue: "" } });
    await wrapper.find("input").setValue("金科");
    const items = wrapper.findAll(".picker-item");
    expect(items).toHaveLength(1);
    expect(items[0].find(".dot.st").exists()).toBe(true);
  });

  it("emits the selected instrument id and formats the input", async () => {
    const wrapper = mount(InstrumentPicker, { props: { instruments, modelValue: "" } });
    await wrapper.find("input").setValue("510300");
    await wrapper.findAll(".picker-item")[0].trigger("mousedown");
    expect(wrapper.emitted("update:modelValue")?.[0]).toEqual(["id-3"]);
    expect((wrapper.find("input").element as HTMLInputElement).value).toContain("510300.SSE");
  });

  it("shows an empty state when nothing matches", async () => {
    const wrapper = mount(InstrumentPicker, { props: { instruments, modelValue: "" } });
    await wrapper.find("input").setValue("999999");
    expect(wrapper.find(".picker-empty").text()).toBe("无匹配证券");
  });

  it("renders the selected instrument in the input", () => {
    const wrapper = mount(InstrumentPicker, { props: { instruments, modelValue: "id-1" } });
    expect((wrapper.find("input").element as HTMLInputElement).value).toContain("600000.SSE");
  });
});
