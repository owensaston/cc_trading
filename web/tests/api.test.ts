import { afterEach, describe, expect, it, vi } from "vitest";

import { api, experimentTradePoints, reconcilePaperAccount } from "../src/api";

describe("api client", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("preserves plain-text upstream errors instead of parsing them as JSON", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("Internal Server Error", { status: 500 })));

    await expect(api("/paper/accounts/current")).rejects.toThrow("Internal Server Error");
  });

  it("submits a Paper account reconciliation with the trade date", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ reconciliation_id: "r-1", status: "passed" }), { status: 200, headers: { "Content-Type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(reconcilePaperAccount("account-1", "2026-08-12")).resolves.toEqual({ reconciliation_id: "r-1", status: "passed" });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/paper/accounts/account-1/reconcile",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ trade_date: "2026-08-12" }) }),
    );
  });

  it("loads trade points through the experiment-scoped endpoint", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
      experiment_id: "exp-1", data_snapshot_id: "snapshot-1", total: 0, instruments: [], items: [],
    }), { status: 200, headers: { "Content-Type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(experimentTradePoints("exp-1")).resolves.toMatchObject({ experiment_id: "exp-1" });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/experiments/exp-1/trade-points",
      expect.objectContaining({ credentials: "same-origin" }),
    );
  });
});
