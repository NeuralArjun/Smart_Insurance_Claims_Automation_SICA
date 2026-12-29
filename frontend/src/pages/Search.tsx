import { useState } from "react";
import { Link } from "react-router-dom";
import { formatDate, money, statusLabel, useLoad, type ClaimRow } from "../api";
import { Alert, PageHead, StatusPill } from "../components/ui";

type Row = ClaimRow & { assignee: string };
type Person = { id: number; name: string };

const EMPTY = {
  q: "", status: "", date_from: "", date_to: "", assignee: "", amount_min: "", amount_max: "", exceptions: "",
};
type Filters = typeof EMPTY;

const STATUSES = [
  "DRAFT", "UPLOADED", "PROCESSING", "PENDING_VERIFICATION", "RETURNED_BY_VERIFIER", "VERIFIED",
  "CHECK_IN_PROGRESS", "SPECIALIST_REVIEW", "PENDING_MANAGER", "PENDING_DELEGATED",
  "RETURNED_BY_MANAGER", "NEEDS_FIELD_ACTION", "APPROVED", "REJECTED", "CLOSED",
];

const toQuery = (filters: Filters) =>
  new URLSearchParams(Object.entries(filters).filter(([, value]) => value !== "")).toString();

export default function Search() {
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const { data, error } = useLoad<Row[]>(`/claims?${toQuery(filters)}`);
  const { data: people } = useLoad<Person[]>("/assignees");
  const set = (key: keyof Filters, value: string) => setFilters((current) => ({ ...current, [key]: value }));
  const input = (key: keyof Filters, label: string, type: string) => (
    <label>{label}
      <input type={type} min={type === "number" ? 0 : undefined} value={filters[key]}
        onChange={(e) => set(key, e.target.value)} />
    </label>
  );

  return (
    <>
      <PageHead title="All claims" subtitle="Search every claim and narrow the list with filters." />
      <Alert>{error}</Alert>
      <div className="toolbar ruled-top">
        <label>Search
          <input className="search" type="search" placeholder="Claim, claimant or policy" value={filters.q}
            onChange={(e) => set("q", e.target.value)} />
        </label>
        <label>Status
          <select value={filters.status} onChange={(e) => set("status", e.target.value)}>
            <option value="">All statuses</option>
            {STATUSES.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
          </select>
        </label>
        <label>Assigned to
          <select value={filters.assignee} onChange={(e) => set("assignee", e.target.value)}>
            <option value="">Anyone</option>
            {people?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        {input("date_from", "Incident from", "date")}
        {input("date_to", "Incident to", "date")}
        {input("amount_min", "Assessed at least", "number")}
        {input("amount_max", "Assessed at most", "number")}
        <label className="check">
          <input type="checkbox" checked={filters.exceptions === "true"}
            onChange={(e) => set("exceptions", e.target.checked ? "true" : "")} />
          Exceptions only
        </label>
        <button className="link" onClick={() => setFilters(EMPTY)}>Clear filters</button>
        <span className="count" role="status">{data ? `${data.length} claim${data.length === 1 ? "" : "s"}` : "Loading…"}</span>
      </div>

      <div className="card table-card">
        <table>
          <thead>
            <tr>
              <th>Claim</th><th>Claimant</th><th>Incident date</th><th>Status</th><th>Assigned to</th>
              <th className="num">Assessed</th><th>Claim checks</th><th><span className="sr-only">Action</span></th>
            </tr>
          </thead>
          <tbody>
            {data?.map((c) => (
              <tr key={c.id}>
                <td className="mono nowrap">{c.id}</td>
                <td>{c.claimant_name}<small className="mono muted">{c.policy_number}</small></td>
                <td className="nowrap">{formatDate(c.incident_date)}</td>
                <td><StatusPill status={c.status} /></td>
                <td>{c.assignee || "–"}</td>
                <td className="num">{money(c.assessed_amount)}</td>
                <td className={c.needs_look ? "flag-text" : ""}>{c.check_label || "–"}</td>
                <td className="num"><Link className="btn small" to={`/claims/${c.id}`}>Open</Link></td>
              </tr>
            ))}
          </tbody>
        </table>
        {data && !data.length && <p className="empty muted">No claims match these filters.</p>}
      </div>
    </>
  );
}
