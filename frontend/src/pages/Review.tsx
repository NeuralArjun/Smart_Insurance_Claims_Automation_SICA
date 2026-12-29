import { useState } from "react";
import { Link } from "react-router-dom";
import { formatDate, formatDateTime, money, post, ROLE_LABELS, statusLabel, useLoad, type Claim, type Event, type Field, type User } from "../api";
import { Alert, DocumentViewer, StatusPill } from "../components/ui";

const BACK: Record<string, [string, string]> = {
  manager: ["/approvals", "Back to approvals"], assessor: ["/specialist", "Back to specialist review"],
  verifier: ["/verification", "Back to verification"], head: ["/activity", "Back to activity log"],
  auditor: ["/activity", "Back to activity log"],
};

const OUTCOMES: Record<string, string> = { pass: "Pass", fail: "Fail", review: "Review", manager: "Manager", delegated: "Delegated" };

const signed = (amount: string) => Number(amount) < 0 ? `(${money(-Number(amount))})` : money(amount);

const readBySystem = (f: Field) =>
  f.flag === "missing" ? "Missing" : f.flag === "conflict" ? "Conflict" : f.value;

function Changes({ claim }: { claim: Claim }) {
  const changed = claim.fields.filter((f) => f.review_status === "corrected" || f.review_status === "na");
  const last = claim.fields.filter((f) => f.reviewed_at)
    .sort((a, b) => (b.reviewed_at ?? "").localeCompare(a.reviewed_at ?? ""))[0];
  if (!last) return null;
  return (
    <section>
      <h2>What the verifier changed</h2>
      {changed.length ? (
        <div className="scroll">
          <table>
            <thead><tr><th>Field</th><th>Read by system</th><th>Verified value</th><th>Reason</th></tr></thead>
            <tbody>
              {changed.map((f) => (
                <tr key={f.name}>
                  <td>{f.label}</td><td>{readBySystem(f)}</td>
                  <td>{f.review_status === "na" ? "Not applicable" : f.kind === "money" ? money(f.reviewed_value) : f.name === "odometer" && Number(f.reviewed_value) ? Number(f.reviewed_value).toLocaleString("en-US") : f.reviewed_value}</td>
                  <td>{f.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p>No values were changed.</p>}
      <p className="muted">Verified by {last.reviewed_by}, {formatDateTime(last.reviewed_at)}</p>
    </section>
  );
}

function History({ claimId, version }: { claimId: string; version: number }) {
  const { data } = useLoad<Event[]>(`/claims/${claimId}/history?v=${version}`);
  return (
    <details>
      <summary>Claim history</summary>
      <ol className="history">
        {data?.map((e) => (
          <li key={e.id}>
            <span className="muted">{formatDateTime(e.at)}</span>
            <span><strong>{e.summary}</strong> · {e.actor} ({ROLE_LABELS[e.role] ?? e.role}){e.reason && ` · ${e.reason}`}</span>
          </li>
        ))}
      </ol>
    </details>
  );
}

function DecisionPanel({ claim, onDecided }: { claim: Claim; onDecided: (claim: Claim) => void }) {
  const [choice, setChoice] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const specialist = claim.status === "SPECIALIST_REVIEW";
  const options = specialist
    ? [["proceed", "Proceed", "Findings are acceptable; continue to approval"], ["return", "Return", "Ask for more information"]]
    : [["approve", "Approve", `Accept the assessed ${money(claim.assessed_amount)}`], ["return", "Return", "Ask for more information"], ["reject", "Reject", "Decline this claim"]];
  const needsReason = choice !== "" && choice !== "approve";
  const ready = choice !== "" && (!needsReason || reason.trim() !== "");

  async function act(path: string, body?: unknown) {
    setBusy(true);
    setError("");
    try {
      onDecided(await post<Claim>(`/claims/${claim.id}/${path}`, body));
      setChoice("");
      setReason("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <aside className="card decision" aria-label="Your decision">
      <h2>Your decision</h2>
      <Alert>{error}</Alert>
      <fieldset>
        <legend className="sr-only">Choose a decision</legend>
        {options.map(([key, title, text]) => (
          <label key={key} className={choice === key ? "option selected" : "option"}>
            <input type="radio" name="decision" value={key} checked={choice === key} onChange={() => setChoice(key)} />
            <strong>{title}</strong><span className="muted">{text}</span>
          </label>
        ))}
      </fieldset>
      <label htmlFor="reason">{specialist ? "Reason (required)" : "Reason (required to return or reject)"}</label>
      <textarea id="reason" rows={4} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
      <button className="btn primary wide" disabled={!ready || busy} onClick={() => act("decision", { decision: choice, reason, version: claim.version })}>
        {busy ? "Saving…" : choice ? `Confirm ${options.find((o) => o[0] === choice)![1].toLowerCase()}` : "Choose a decision"}
      </button>
      {specialist && <button className="btn wide" disabled={busy} onClick={() => act("checks")}>Run checks again</button>}
      <p className="muted small">Your name, the time and your reason are saved in the activity log.</p>
    </aside>
  );
}

type Props = { claim: Claim; user: User; onChange: (claim: Claim) => void };

export default function Review({ claim, user, onChange }: Props) {
  const [error, setError] = useState("");
  const [back, backLabel] = BACK[user.role] ?? ["/", "Back"];
  const assessment = claim.assessment;
  const stalled = ["VERIFIED", "CHECK_IN_PROGRESS"].includes(claim.status) && ["verifier", "assessor"].includes(user.role);

  const closable = ["APPROVED", "REJECTED"].includes(claim.status) && ["manager", "head"].includes(user.role);

  async function act(action: "checks" | "close") {
    setError("");
    try {
      onChange(await post<Claim>(`/claims/${claim.id}/${action}`));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <>
      <Link to={back}>{backLabel}</Link>
      <header className="page-head ruled">
        <div>
          <h1>{claim.claimant_name}, {claim.claim_type.toLowerCase()} claim</h1>
          <p className="muted">
            <span className="mono">{claim.id}</span>, policy {claim.policy_number}, incident on {formatDate(claim.incident_date)}{" "}
            <StatusPill status={claim.status} />
          </p>
        </div>
        <dl className="amounts">
          <div><dt>Claimed</dt><dd>{money(claim.claimed_amount)}</dd></div>
          <div><dt>Assessed</dt><dd className="strong">{money(claim.assessed_amount)}</dd></div>
        </dl>
      </header>

      <Alert>{error}</Alert>
      {stalled && <Alert tone="info">Claim checks have not finished. <button className="btn small" onClick={() => act("checks")}>Run checks</button></Alert>}
      {closable && <Alert tone="info">A decision is recorded. <button className="btn small" onClick={() => act("close")}>Close claim</button></Alert>}
      {claim.purged_at && <Alert tone="info">Documents and extracted fields were deleted under the retention policy on {formatDate(claim.purged_at)}. The claim record, amounts, check results and history are kept.</Alert>}
      {claim.status === "CLOSED" && <Alert tone="ok">Closed, {statusLabel(claim.outcome).toLowerCase()}.</Alert>}

      <div className={claim.can_decide ? "review with-panel" : "review"}>
        <div className="review-body">
          {claim.summary && (
            <section>
              <h2>Summary</h2>
              <p className="prose">{claim.summary}</p>
              <p className="muted small">{claim.summary_source === "ai" ? "Written by AI" : "Prepared automatically"} from the verified fields and <a href="#evidence">evidence below</a>. Advisory only; the decision is yours.</p>
            </section>
          )}

          {assessment && (
            <>
              <section>
                <h2>Claim checks</h2>
                <div className="scroll">
                  <table>
                    <thead><tr><th>Check</th><th>Result</th><th>Reason</th></tr></thead>
                    <tbody>
                      {assessment.results.map((r) => (
                        <tr key={r.id}>
                          <td>{r.name}</td>
                          <td><span className={r.outcome === "review" ? "pill warn" : r.outcome === "fail" ? "pill bad" : ""}>{OUTCOMES[r.outcome] ?? r.outcome}</span></td>
                          <td>{r.reason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p className="muted small">Rules {assessment.rule_version}. {assessment.recommendation}.</p>
              </section>

              <section className="narrow">
                <h2>How the amount was worked out</h2>
                <table>
                  <thead><tr><th>Item</th><th className="num">Amount</th></tr></thead>
                  <tbody>
                    {assessment.breakdown.map((line) => (
                      <tr key={line.label} className={line.total ? "strong" : ""}>
                        <td>{line.label}</td><td className="num">{signed(line.amount)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            </>
          )}

          <section id="evidence">
            <DocumentViewer documents={claim.documents} highlight={null} title="Evidence" />
          </section>
          <Changes claim={claim} />
          <History claimId={claim.id} version={claim.version} />
        </div>

        {claim.can_decide && <DecisionPanel claim={claim} onDecided={onChange} />}
      </div>
      {!claim.can_decide && <p className="muted small">Current status: {statusLabel(claim.status)}.</p>}
    </>
  );
}
