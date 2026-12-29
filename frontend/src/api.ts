import { useCallback, useEffect, useState } from "react";

export type Role = "field" | "verifier" | "assessor" | "manager" | "head" | "admin" | "auditor";
export type User = {
  id: number; name: string; email: string; role: Role; active: boolean; region: string; mfa_enabled: boolean;
};

export type ClaimRow = {
  id: string; status: string; claim_type: string; claimant_name: string; policy_number: string;
  incident_date: string; claimed_amount: string | null; assessed_amount: string | null;
  check_label: string; needs_look: boolean; queued_at: string; created_at: string; return_reason: string;
  branch: string; reported_date: string; outcome: string; closed_at: string | null;
};
export type Doc = {
  id: string; filename: string; category: string; label: string; status: string;
  pages: number; note: string;
};
export type Field = {
  name: string; label: string; group: string; kind: string; value: string; confidence: number;
  flag: "" | "low" | "missing" | "conflict"; note: string; source_file_id: string | null;
  source_label: string; page: number | null; bbox: number[] | null;
  options: { value: string; file_id: string; label: string }[];
  review_status: "pending" | "confirmed" | "corrected" | "na";
  reviewed_value: string | null; reviewed_by: string; reviewed_at: string | null;
  reason: string; required: boolean;
};
export type CheckResult = { id: string; name: string; outcome: string; reason: string };
export type Assessment = {
  results: CheckResult[]; breakdown: { label: string; amount: string; total?: boolean }[];
  assessed_amount: string; rule_version: string; recommendation: string;
};
export type Claim = ClaimRow & {
  contact: string; location: string; description: string; vehicle_registration: string;
  workshop_name: string; summary: string; version: number; captured_by: string;
  documents: Doc[]; fields: Field[]; assessment: Assessment | null; can_decide: boolean;
  summary_source: "ai" | "rules"; purged_at: string | null;
};
export type Event = {
  id: number; at: string; claim_id: string; actor: string; role: string; category: string;
  summary: string; before: string; after: string; reason: string; rule_version: string;
};

export const ROLE_LABELS: Record<string, string> = {
  field: "Field employee", verifier: "Verifier", assessor: "Claims assessor", manager: "Manager",
  head: "Head of Claims", admin: "Administrator", auditor: "Auditor", system: "System",
};

const TOKEN_KEY = "claims.token";
export const getToken = () => sessionStorage.getItem(TOKEN_KEY);
export const setToken = (token: string | null) =>
  token ? sessionStorage.setItem(TOKEN_KEY, token) : sessionStorage.removeItem(TOKEN_KEY);

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly mfaRequired = false) {
    super(message);
  }
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, { ...init, headers });
  } catch {
    throw new ApiError("Cannot reach the server. Check your connection and try again.", 0);
  }
  if (response.ok) return response;
  if (response.status === 401 && token) {
    setToken(null);
    window.location.assign("/login");
  }
  const body = await response.json().catch(() => null);
  const detail = typeof body?.detail === "string" ? body.detail
    : Array.isArray(body?.detail) ? "Check the highlighted details and try again."
    : "Something went wrong. Try again.";
  throw new ApiError(detail, response.status, body?.mfa_required === true);
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export const post = <T,>(path: string, body?: unknown, headers?: Record<string, string>) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body), headers });

export const blob = async (path: string) => (await request(path)).blob();

/** Load a resource, with reload and optional polling while `poll` returns true. */
export function useLoad<T>(path: string, poll?: (data: T) => boolean) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((n) => n + 1), []);

  useEffect(() => {
    let live = true;
    api<T>(path)
      .then((result) => { if (live) { setData(result); setError(""); } })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [path, tick]);

  const polling = data !== null && !!poll?.(data);
  useEffect(() => {
    if (!polling) return;
    const timer = window.setInterval(reload, 1500);
    return () => window.clearInterval(timer);
  }, [polling, reload]);

  return { data, error, reload, setData };
}

const amountFormat = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const money = (value: string | number | null | undefined) =>
  value === null || value === undefined || value === "" ? "–" : amountFormat.format(Number(value));

export function formatDate(value: string | null): string {
  if (!value) return "–";
  const date = new Date(value.length === 10 ? `${value}T00:00:00` : value);
  return Number.isNaN(date.getTime()) ? value
    : date.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export const formatDateTime = (value: string | null) =>
  value ? `${formatDate(value)},${new Date(value).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}` : "–";

export function waiting(since: string): string {
  const hours = Math.max(0, Math.floor((Date.now() - new Date(since).getTime()) / 3_600_000));
  if (hours < 1) return "Under 1 h";
  const days = Math.floor(hours / 24);
  return days ? `${days} day${days > 1 ? "s" : ""} ${hours % 24} h` : `${hours} h`;
}

export const statusLabel = (status: string) =>
  status.charAt(0) + status.slice(1).toLowerCase().replace(/_/g, " ");
