import { useState } from "react";
import { Link } from "react-router-dom";
import { blob, formatDateTime, ROLE_LABELS, statusLabel, useLoad, type Event } from "../api";
import { Alert, Loading, PageHead } from "../components/ui";

type Log = { entries: Event[]; shown: number; total: number; actors: string[]; categories: string[]; intact: boolean };

const EMPTY = { q: "", date: "", actor: "", category: "" };

const shortTime = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export default function Activity() {
  const [filters, setFilters] = useState(EMPTY);
  const [selected, setSelected] = useState<number | null>(null);
  const [error, setError] = useState("");
  const query = new URLSearchParams(filters).toString();
  const { data, error: loadError } = useLoad<Log>(`/activity?${query}`);
  const set = (key: keyof typeof EMPTY, value: string) => setFilters({ ...filters, [key]: value });

  async function exportLog() {
    setError("");
    try {
      const url = URL.createObjectURL(await blob(`/activity/export?${query}`));
      const link = document.createElement("a");
      link.href = url;
      link.download = "activity-log.csv";
      link.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (!data) return <Loading error={loadError} />;
  const entry = data.entries.find((e) => e.id === selected) ?? data.entries[0];

  return (
    <>
      <PageHead title="All claim activity"
        subtitle="Every action by people and the system, newest first. Read only; entries can't be changed or deleted.">
        <button className="btn" onClick={exportLog}>Export log</button>
      </PageHead>
      <Alert>{error || loadError}</Alert>
      {!data.intact && <Alert>The log failed its integrity check. An entry may have been altered. Tell your administrator now.</Alert>}

      <div className="toolbar ruled-top">
        <label>Search<input className="search" type="search" placeholder="Claim, person or action" value={filters.q} onChange={(e) => set("q", e.target.value)} /></label>
        <label>Date
          <select value={filters.date} onChange={(e) => set("date", e.target.value)}>
            <option value="">All dates</option><option value="today">Today</option><option value="week">Last 7 days</option>
          </select>
        </label>
        <label>Done by
          <select value={filters.actor} onChange={(e) => set("actor", e.target.value)}>
            <option value="">Everyone</option>
            {data.actors.map((a) => <option key={a}>{a}</option>)}
          </select>
        </label>
        <label>Activity
          <select value={filters.category} onChange={(e) => set("category", e.target.value)}>
            <option value="">All activity</option>
            {data.categories.map((c) => <option key={c} value={c}>{statusLabel(c.toUpperCase())}</option>)}
          </select>
        </label>
        <button className="link" onClick={() => setFilters(EMPTY)}>Clear filters</button>
        <span className="count">{data.shown} of {data.total} entries{data.shown > data.entries.length && `, newest ${data.entries.length} listed`}</span>
      </div>

      <div className="activity">
        <div className="scroll">
          <table>
            <thead><tr><th>Time</th><th>Claim</th><th>Done by</th><th>What happened</th><th>Details</th></tr></thead>
            <tbody>
              {data.entries.map((e) => (
                <tr key={e.id} className={e.id === entry?.id ? "selected" : ""}>
                  <td className="nowrap">{shortTime(e.at)}</td>
                  <td className="mono nowrap">{e.claim_id || "–"}</td>
                  <td>{e.actor}<small className="muted">{ROLE_LABELS[e.role] ?? e.role}</small></td>
                  <td className={e.category === "decision" ? "strong" : ""}>{e.summary}</td>
                  <td><button className="link" aria-label={`View ${e.summary}`} onClick={() => setSelected(e.id)}>View</button></td>
                </tr>
              ))}
            </tbody>
          </table>
          {!data.entries.length && <p className="empty muted">No entries match these filters.</p>}
        </div>

        {entry && (
          <aside className="card detail" aria-label="Entry details">
            <div className="mono muted">{entry.claim_id}</div>
            <h2>{entry.summary}</h2>
            <dl>
              <dt>Done by</dt><dd>{entry.actor}, {ROLE_LABELS[entry.role] ?? entry.role}</dd>
              <dt>Time</dt><dd>{formatDateTime(entry.at)}</dd>
              <dt>Before</dt><dd>{entry.before || "–"}</dd>
              <dt>After</dt><dd className="strong">{entry.after || "–"}</dd>
              <dt>Reason</dt><dd>{entry.reason || "–"}</dd>
              <dt>Versions</dt><dd className="mono">{entry.rule_version ? `Rules ${entry.rule_version}` : "–"}</dd>
            </dl>
            {entry.claim_id && (
              <>
                <button className="btn outline wide" onClick={() => setFilters({ ...EMPTY, q: entry.claim_id })}>Show full history of this claim</button>
                <Link className="btn wide" to={`/claims/${entry.claim_id}`}>Open claim</Link>
              </>
            )}
          </aside>
        )}
      </div>
    </>
  );
}
