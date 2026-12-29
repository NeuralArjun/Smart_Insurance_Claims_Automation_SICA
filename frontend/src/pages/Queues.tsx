import { useState } from "react";
import { Link } from "react-router-dom";
import { formatDate, money, statusLabel, useLoad, waiting, type ClaimRow } from "../api";
import { Loading, PageHead, Stat } from "../components/ui";

export type QueueKind = "verification" | "approvals" | "specialist" | "delegated";

const COPY: Record<QueueKind, { title: string; subtitle: string; action: string }> = {
  verification: { title: "Claims waiting for verification", subtitle: "Check each auto-filled claim against its documents.", action: "Check" },
  approvals: { title: "Claims waiting for your approval", subtitle: "Verified and checked claims with an assessed amount above 10,000.", action: "Review" },
  specialist: { title: "Claims needing specialist review", subtitle: "A check failed or needs judgement before the claim can be approved.", action: "Review" },
  delegated: { title: "Claims within delegated authority", subtitle: "Checked claims at or below the manager threshold.", action: "Review" },
};

const SORTS: Record<string, [string, (a: ClaimRow, b: ClaimRow) => number]> = {
  oldest: ["Longest waiting", (a, b) => a.queued_at.localeCompare(b.queued_at)],
  newest: ["Newest first", (a, b) => b.queued_at.localeCompare(a.queued_at)],
  amount: ["Highest amount", (a, b) => Number(b.assessed_amount ?? 0) - Number(a.assessed_amount ?? 0)],
};

const FILTERS = [["all", "All"], ["look", "Needs a closer look"], ["passed", "All checks passed"]];

export default function Queue({ kind }: { kind: QueueKind }) {
  const { data, error } = useLoad<ClaimRow[]>(`/claims?queue=${kind}`);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("all");
  const [sort, setSort] = useState("oldest");
  const copy = COPY[kind];
  const checked = kind !== "verification";

  if (!data) return <Loading error={error} />;
  const needle = search.trim().toLowerCase();
  const rows = data
    .filter((c) => `${c.id} ${c.claimant_name} ${c.policy_number}`.toLowerCase().includes(needle))
    .filter((c) => filter === "all" || (filter === "look") === c.needs_look)
    .sort(SORTS[sort][1]);
  const total = data.reduce((sum, c) => sum + Number(c.assessed_amount ?? 0), 0);

  return (
    <>
      <PageHead title={copy.title} subtitle={copy.subtitle} />
      <div className="stats">
        <Stat label="Waiting" value={data.length} />
        {checked && <Stat label="Total assessed" value={money(total)} />}
        {checked && <Stat label="Need a closer look" value={data.filter((c) => c.needs_look).length} />}
        {!checked && <Stat label="Returned by manager" value={data.filter((c) => c.status === "RETURNED_BY_MANAGER").length} />}
      </div>

      <div className="toolbar">
        <input className="search" type="search" aria-label="Search claim, claimant or policy"
          placeholder="Search claim, claimant or policy" value={search} onChange={(e) => setSearch(e.target.value)} />
        {checked && (
          <div className="segmented" role="group" aria-label="Filter by check result">
            {FILTERS.map(([key, label]) => (
              <button key={key} aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}</button>
            ))}
          </div>
        )}
        <label className="inline">Sort by
          <select value={sort} onChange={(e) => setSort(e.target.value)}>
            {Object.entries(SORTS).map(([key, [label]]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
      </div>

      <div className="card table-card">
        <table>
          <thead>
            <tr>
              <th>Claim</th><th>Claimant</th>
              {checked ? <><th className="num">Claimed</th><th className="num">Assessed</th><th>Claim checks</th></>
                : <><th>Incident date</th><th>Stage</th></>}
              <th>Waiting</th><th><span className="sr-only">Action</span></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.id}>
                <td className="mono">{c.id}</td>
                <td>{c.claimant_name}<small className="mono muted">{c.policy_number}</small></td>
                {checked ? (
                  <>
                    <td className="num">{money(c.claimed_amount)}</td>
                    <td className="num strong">{money(c.assessed_amount)}</td>
                    <td className={c.needs_look ? "flag-text" : ""}>{c.check_label}</td>
                  </>
                ) : (
                  <>
                    <td>{formatDate(c.incident_date)}</td>
                    <td className={c.status === "RETURNED_BY_MANAGER" ? "flag-text" : ""}>{statusLabel(c.status)}</td>
                  </>
                )}
                <td>{waiting(c.queued_at)}</td>
                <td className="num"><Link className="btn small" to={`/claims/${c.id}`}>{copy.action}</Link></td>
              </tr>
            ))}
          </tbody>
        </table>
        {!rows.length && <p className="empty muted">{data.length ? "No claims match your search." : "Nothing is waiting. New claims appear here automatically."}</p>}
      </div>
    </>
  );
}
