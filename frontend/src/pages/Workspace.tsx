import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { formatDate, money, post, type Claim, type Field } from "../api";
import { Alert, DocumentViewer, PageHead, type Highlight } from "../components/ui";

type Draft = { action: "confirm" | "edit" | "na"; value?: string; reason?: string };
type Drafts = Record<string, Draft>;

const DEFAULT_REASON: Record<string, string> = {
  missing: "Entered from the evidence", conflict: "Matches the selected document",
  low: "Checked against the source document", "": "Corrected after checking the source",
};

const display = (field: Field, value: string) =>
  value && field.kind === "money" ? money(value) : value && field.kind === "date" ? formatDate(value) : value;

const isSettled = (field: Field, draft?: Draft) => !!draft || field.review_status !== "pending";

const isComplete = (draft: Draft) =>
  draft.action !== "edit" || (!!draft.value?.trim() && !draft.value.includes("?") && !!draft.reason?.trim());

type RowProps = {
  field: Field; draft?: Draft;
  onDraft: (draft: Draft | null) => void; onSource: () => void;
};

function FieldRow({ field, draft, onDraft, onSource }: RowProps) {
  const [focused, setFocused] = useState(false);
  const flagged = !!field.flag && !isSettled(field, draft);
  const saved = field.reviewed_value ?? (field.flag === "conflict" || field.flag === "missing" ? "" : field.value);
  const raw = draft?.action === "edit" ? draft.value ?? "" : draft?.action === "na" ? "" : saved;
  const id = `field-${field.name}`;
  const settled = isSettled(field, draft);
  const edit = (value: string) =>
    value === saved ? onDraft(null)
      : onDraft({ action: "edit", value, reason: draft?.reason || DEFAULT_REASON[field.flag] });
  const placeholder = draft?.action === "na" || field.review_status === "na" ? "Not applicable"
    : field.flag === "conflict" ? "Choose below" : field.flag === "missing" ? "Missing" : "";

  return (
    <div className={flagged ? "field-row flagged" : "field-row"}>
      <label htmlFor={id}>{field.label}{field.required && <span className="sr-only"> (required)</span>}</label>
      <input id={id} value={focused ? raw : display(field, raw)} placeholder={placeholder}
        onFocus={() => setFocused(true)} onBlur={() => setFocused(false)}
        onChange={(e) => edit(e.target.value)} />
      <div className="source">
        {field.source_file_id
          ? <button className="link" onClick={onSource}>{field.source_label}, p{field.page ?? 1}</button>
          : <span className="muted">No source</span>}
        {field.flag === "conflict" ? <strong>Conflict</strong>
          : field.flag === "missing" ? <strong>Missing</strong>
          : field.flag === "low" ? <strong>Low, {Math.round(field.confidence * 100)}%</strong>
          : <span className="muted">{Math.round(field.confidence * 100)}% confidence</span>}
      </div>
      <button className={settled ? "btn settled" : "btn"} disabled={flagged}
        aria-label={`${settled ? "Settled" : "Confirm"} ${field.label}`}
        onClick={() => onDraft(draft ? null : { action: "confirm" })}>
        {draft ? "Undo" : settled ? "✓ Settled" : "Confirm"}
      </button>

      <div className="field-extra">
        {!!field.flag && field.note && <p>{field.note}</p>}
        {field.flag === "conflict" && (
          <div className="actions">
            {field.options.map((o) => (
              <button key={`${o.file_id}-${o.value}`} className={raw === o.value ? "btn chosen" : "btn"}
                onClick={() => edit(o.value)}>{display(field, o.value)} from {o.label.toLowerCase()}</button>
            ))}
          </div>
        )}
        {field.flag === "missing" && !field.required && !settled && (
          <button className="btn" onClick={() => onDraft({ action: "na" })}>Not applicable</button>
        )}
        {draft?.action === "edit" && (
          <label className="reason">Reason for change
            <input value={draft.reason ?? ""} maxLength={500}
              onChange={(e) => onDraft({ ...draft, reason: e.target.value })} />
          </label>
        )}
      </div>
    </div>
  );
}

type Props = { claim: Claim; onChange: (claim: Claim) => void; reload: () => void };

export default function Workspace({ claim, onChange, reload }: Props) {
  const navigate = useNavigate();
  const [drafts, setDrafts] = useState<Drafts>({});
  const [flaggedOnly, setFlaggedOnly] = useState(false);
  const [highlight, setHighlight] = useState<Highlight | null>(null);
  const [returning, setReturning] = useState(false);
  const [rereading, setRereading] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const flagged = claim.fields.filter((f) => f.flag);
  const settled = claim.fields.filter((f) => isSettled(f, drafts[f.name]));
  const openFlagged = flagged.filter((f) => !isSettled(f, drafts[f.name])).length;
  const openClear = claim.fields.length - settled.length - openFlagged;
  const incomplete = Object.values(drafts).some((d) => !isComplete(d));
  const groups = [...new Set(claim.fields.map((f) => f.group))];
  const visible = flaggedOnly ? flagged : claim.fields;

  const setDraft = (name: string, draft: Draft | null) => setDrafts((current) => {
    const { [name]: _removed, ...rest } = current;
    return draft ? { ...rest, [name]: draft } : rest;
  });

  const confirmClear = () => setDrafts((current) => ({
    ...current,
    ...Object.fromEntries(claim.fields
      .filter((f) => !f.flag && !isSettled(f, current[f.name]))
      .map((f) => [f.name, { action: "confirm" as const }])),
  }));

  async function send(action: "save" | "submit" | "return" | "reprocess") {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      // Reading again replaces the fields, so unsaved edits are not sent with it.
      const updates = action === "reprocess" ? [] : Object.entries(drafts).map(([name, d]) => ({ name, ...d }));
      const result = await post<Claim>(`/claims/${claim.id}/verification`,
        { action, version: claim.version, updates, reason });
      setDrafts({});
      if (action === "save" || action === "reprocess") {
        setRereading(false);
        setHighlight(null);
        onChange(result);
        setNotice(action === "save" ? "Updates saved." : "Documents read again. Check the fields.");
      } else {
        navigate("/verification");
      }
    } catch (e) {
      setError((e as Error).message);
      reload();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="with-actionbar">
      <PageHead eyebrow={claim.id} title="Check the auto-filled claim"
        subtitle={`${claim.claim_type.charAt(0).toUpperCase()}${claim.claim_type.slice(1)} claim, ${claim.claimant_name}. Captured by ${claim.captured_by} on ${formatDate(claim.created_at)}. ${claim.fields.length} fields across ${claim.documents.filter((d) => d.status === "processed").length} documents, ${flagged.length} need attention.`}>
        <button className="btn" aria-pressed={flaggedOnly} onClick={() => setFlaggedOnly(!flaggedOnly)}>
          {flaggedOnly ? "Show all fields" : `Show ${flagged.length} flagged fields`}
        </button>
        <button className="btn" onClick={confirmClear}>Confirm all clear fields</button>
        <button className="btn" disabled={busy} onClick={() => setRereading(true)}>Read documents again</button>
      </PageHead>

      {claim.status === "RETURNED_BY_MANAGER" && <Alert tone="info">Returned by the manager: {claim.return_reason}</Alert>}

      <div className="workspace">
        <DocumentViewer documents={claim.documents} highlight={highlight} />
        <section className="card" aria-label="Extracted fields">
          <div className="card-head row">
            <h2>Extracted fields</h2>
            <span>{settled.length} of {claim.fields.length} settled</span>
          </div>
          {groups.filter((g) => visible.some((f) => f.group === g)).map((group) => (
            <div key={group}>
              <h3 className="group">{group}</h3>
              {visible.filter((f) => f.group === group).map((f) => (
                <FieldRow key={f.name} field={f} draft={drafts[f.name]} onDraft={(d) => setDraft(f.name, d)}
                  onSource={() => setHighlight({ fileId: f.source_file_id!, page: f.page ?? 1, bbox: f.bbox })} />
              ))}
            </div>
          ))}
        </section>
      </div>

      <div className="actionbar">
        {returning && (
          <div className="return-box">
            <label htmlFor="return-reason">What evidence is needed?</label>
            <input id="return-reason" autoFocus value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />
            <button className="btn primary" disabled={busy || !reason.trim()} onClick={() => send("return")}>Send back</button>
            <button className="btn" onClick={() => setReturning(false)}>Cancel</button>
          </div>
        )}
        {rereading && (
          <div className="return-box" role="group" aria-label="Read documents again">
            <span>Fields are filled again from the documents. Confirmations and corrections start over; earlier ones stay in the history.</span>
            <button className="btn primary" disabled={busy} onClick={() => send("reprocess")}>Read again</button>
            <button className="btn" onClick={() => setRereading(false)}>Cancel</button>
          </div>
        )}
        <Alert>{error}</Alert>
        <div className="actionbar-row">
          <p role="status">
            {notice || (settled.length === claim.fields.length ? "Every field is settled. You can submit."
              : `${openFlagged} flagged and ${openClear} clear fields left to settle before you can submit.`)}
          </p>
          <div className="actions">
            <button className="btn" disabled={busy} onClick={() => setReturning(true)}>Return for evidence</button>
            <button className="btn outline" disabled={busy || incomplete || !Object.keys(drafts).length} onClick={() => send("save")}>Save updates</button>
            <button className="btn primary" disabled={busy || incomplete || settled.length < claim.fields.length} onClick={() => send("submit")}>
              {busy ? "Working…" : "Submit for approval"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
