import { useState, type ReactNode } from "react";
import { statusLabel, useLoad } from "../api";
import { Loading, PageHead, Stat } from "../components/ui";

type PersonRow = { name: string; claims: number; decided?: number };
type Metrics = {
  total: number; open: number; approved: number; rejected: number; escalated: number;
  average_hours_to_decision: number; oldest_open_hours: number;
  by_status: Record<string, number>; by_amount_band: Record<string, number>; by_branch: Record<string, number>;
  by_verifier: PersonRow[]; by_field_employee: PersonRow[]; branches: string[];
  stage_hours: { stage: string; hours: number; samples: number }[];
  sla: { hours: number; breaches: number; by_status: Record<string, number> };
  ai: { calls: number; input_tokens: number; output_tokens: number; estimated_cost_usd: number; cost_per_claim_usd: number };
  low_confidence_rate: number; missing_rate: number; conflict_rate: number; correction_rate: number;
  corrections_by_field: Record<string, number>; rule_outcomes: Record<string, Record<string, number>>;
};

type BarsProps = { title: string; data: Record<string, number>; label?: (key: string) => string };

function Bars({ title, data, label = (k) => k }: BarsProps) {
  const max = Math.max(1, ...Object.values(data));
  return (
    <section className="card pad">
      <h2>{title}</h2>
      {!Object.keys(data).length && <p className="muted">No data yet.</p>}
      <ul className="bars">
        {Object.entries(data).map(([key, value]) => (
          <li key={key}>
            <span>{label(key)}</span>
            <span className="bar"><span style={{ width: `${(value / max) * 100}%` }} /></span>
            <strong>{value}</strong>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Table({ title, head, rows }: { title: string; head: string[]; rows: ReactNode[][] }) {
  return (
    <section className="card pad">
      <h2>{title}</h2>
      {!rows.length ? <p className="muted">No data yet.</p> : (
        <table>
          <thead><tr>{head.map((h, i) => <th key={h} className={i ? "num" : ""}>{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((cells, r) => (
              <tr key={r}>{cells.map((cell, i) => <td key={i} className={i ? "num" : ""}>{cell}</td>)}</tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function Figures({ data }: { data: Metrics }) {
  return (
    <>
      <div className="stats">
        <Stat label="Claims" value={data.total} />
        <Stat label="Open" value={data.open} />
        <Stat label="Waiting for a manager" value={data.escalated} />
        <Stat label="Approved" value={data.approved} />
        <Stat label="Rejected" value={data.rejected} />
        <Stat label="Average hours to decision" value={data.average_hours_to_decision} />
        <Stat label="Oldest open, hours" value={data.oldest_open_hours} />
        <Stat label={`Waiting over ${data.sla.hours} h`} value={data.sla.breaches} />
      </div>
      <div className="stats">
        <Stat label="Low-confidence fields" value={`${data.low_confidence_rate}%`} />
        <Stat label="Missing fields" value={`${data.missing_rate}%`} />
        <Stat label="Conflicting fields" value={`${data.conflict_rate}%`} />
        <Stat label="Corrected by verifiers" value={`${data.correction_rate}%`} />
        <Stat label="AI calls, all time" value={data.ai.calls} />
        <Stat label="AI tokens in / out" value={`${data.ai.input_tokens} / ${data.ai.output_tokens}`} />
        <Stat label="Estimated AI cost, USD" value={data.ai.estimated_cost_usd} />
        <Stat label="AI cost per claim, USD" value={data.ai.cost_per_claim_usd} />
      </div>
    </>
  );
}

export default function Dashboard() {
  const [filters, setFilters] = useState({ date_from: "", date_to: "", branch: "" });
  const query = new URLSearchParams(Object.entries(filters).filter(([, v]) => v)).toString();
  const { data, error } = useLoad<Metrics>(`/dashboard${query ? `?${query}` : ""}`);
  const set = (key: keyof typeof filters, value: string) => setFilters({ ...filters, [key]: value });
  if (!data) return <Loading error={error} />;
  return (
    <>
      <PageHead title="Claims dashboard" subtitle="Workload, outcomes, turnaround and document-reading quality." />
      <form className="card form" onSubmit={(e) => e.preventDefault()}>
        <label>Captured from<input type="date" value={filters.date_from} onChange={(e) => set("date_from", e.target.value)} /></label>
        <label>Captured to<input type="date" value={filters.date_to} onChange={(e) => set("date_to", e.target.value)} /></label>
        <label>Branch
          <select value={filters.branch} onChange={(e) => set("branch", e.target.value)}>
            <option value="">All branches</option>
            {data.branches.map((b) => <option key={b} value={b}>{b}</option>)}
          </select>
        </label>
      </form>
      <Figures data={data} />
      <div className="grid-2">
        <Bars title="Claims by status" data={data.by_status} label={statusLabel} />
        <Bars title="Claims by assessed amount" data={data.by_amount_band} />
        <Bars title="Claims by branch" data={data.by_branch} />
        <Bars title="Waiting too long, by status" data={data.sla.by_status} label={statusLabel} />
        <Table title="Verifiers" head={["Name", "Assigned", "Decided"]}
          rows={data.by_verifier.map((p) => [p.name, p.claims, p.decided ?? 0])} />
        <Table title="Field employees" head={["Name", "Captured"]}
          rows={data.by_field_employee.map((p) => [p.name, p.claims])} />
        <Table title="Average time in each stage" head={["Stage", "Hours", "Times"]}
          rows={data.stage_hours.map((s) => [s.stage, s.hours, s.samples])} />
        <Table title="Check outcomes" head={["Check", "Pass", "Review", "Fail"]}
          rows={Object.entries(data.rule_outcomes).map(([name, o]) => [name, o.pass ?? 0, o.review ?? 0, o.fail ?? 0])} />
        <Bars title="Most corrected fields" data={data.corrections_by_field} />
      </div>
    </>
  );
}
