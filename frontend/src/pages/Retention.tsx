import { useState } from "react";
import { formatDate, post, useLoad, type ClaimRow } from "../api";
import { Alert, Loading, PageHead } from "../components/ui";

type Due = { claims: ClaimRow[]; retention_days: number };

export default function Retention() {
  const { data, error, reload } = useLoad<Due>("/admin/retention");
  const [agreed, setAgreed] = useState(false);
  const [message, setMessage] = useState("");
  const [problem, setProblem] = useState("");

  async function purge(ids: string[]) {
    setProblem("");
    try {
      const result = await post<{ purged: string[] }>("/admin/retention/purge", { claim_ids: ids });
      setMessage(`Deleted evidence and extracted data for ${result.purged.length} claim(s).`);
      setAgreed(false);
      reload();
    } catch (e) {
      setProblem((e as Error).message);
    }
  }

  if (!data) return <Loading error={error} />;
  const period = data.retention_days
    ? `Closed claims are due ${data.retention_days} ${data.retention_days === 1 ? "day" : "days"} after closing.`
    : "No retention period is set, so everything is kept. Set one under Rules.";
  return (
    <>
      <PageHead title="Retention and deletion" subtitle={period} />
      <Alert>{problem}</Alert>
      <Alert tone="ok">{message}</Alert>
      {!data.claims.length ? <p className="muted">No claims are due for deletion.</p> : (
        <>
          <div className="card table-card">
            <table>
              <thead><tr><th>Claim</th><th>Claimant</th><th>Closed</th></tr></thead>
              <tbody>
                {data.claims.map((c) => (
                  <tr key={c.id}><td className="mono">{c.id}</td><td>{c.claimant_name}</td><td>{formatDate(c.closed_at)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
          <label className="checks">
            <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
            I understand the files and extracted values of these claims will be permanently deleted.
          </label>
          <button className="btn primary" disabled={!agreed} onClick={() => purge(data.claims.map((c) => c.id))}>
            Delete data for {data.claims.length} claim(s)
          </button>
        </>
      )}
    </>
  );
}
