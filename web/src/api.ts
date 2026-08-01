export type ApiError = { error: { code: string; summary: string; details: unknown } };

function cookie(name: string): string {
  const found = document.cookie.split("; ").find((item) => item.startsWith(`${name}=`));
  return found ? decodeURIComponent(found.split("=").slice(1).join("=")) : "";
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  if (init.method && !["GET", "HEAD"].includes(init.method)) headers.set("X-CSRF-Token", cookie("quant_csrf"));
  const response = await fetch(`/api/v1${path}`, { ...init, headers, credentials: "same-origin" });
  if (!response.ok) {
    const body = (await response.json()) as ApiError;
    throw new Error(body.error?.summary || `HTTP ${response.status}`);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export type Task = { task_id: string; status: string; phase: string; progress: number; experiment_id?: string; created_at_utc: string; error?: { summary: string } };
export type Strategy = { strategy_id: string; name: string; description: string; archived: boolean; current_version_id?: string; updated_at_utc: string };
export type Experiment = { experiment_id: string; metrics: Record<string, string>; deterministic_result_hash: string; benchmark_instrument_id: string; created_at_utc: string };
