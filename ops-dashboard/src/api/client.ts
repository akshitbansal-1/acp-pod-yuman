// Thin fetch layer over the API service. Types come from the generated OpenAPI file
// (`npm run gen:api`); never edit src/api/types.ts by hand.
import type { components } from "./types";

type S = components["schemas"];
export type ServiceSummary = S["ServiceSummary"];
export type ServiceDetail = S["ServiceDetail"];
export type Change = S["Change"];
export type Run = S["Run"];
export type RunDetail = S["RunDetail"];
export type Round = S["Round"];
export type Incident = S["Incident"];
export type IncidentDetail = S["IncidentDetail"];
export type Notification = S["Notification"];
export type System = S["System"];

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function get<T>(path: string, params?: Record<string, string | number | undefined>): Promise<T> {
  const query = new URLSearchParams();
  for (const [k, v] of Object.entries(params ?? {})) if (v !== undefined && v !== "") query.set(k, String(v));
  const qs = query.toString();
  const res = await fetch(`/api${path}${qs ? `?${qs}` : ""}`);
  if (!res.ok) throw new ApiError(res.status, `${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

export async function postFeedback(runId: string, rating: "up" | "down", comment = ""): Promise<void> {
  const res = await fetch("/api/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ run_id: runId, rating, comment }),
  });
  if (!res.ok) throw new ApiError(res.status, `${res.status} ${res.statusText}`);
}
