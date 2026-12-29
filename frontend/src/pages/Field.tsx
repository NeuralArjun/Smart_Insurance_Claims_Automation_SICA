import { useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, formatDate, post, useLoad, type Claim, type ClaimRow, type Doc } from "../api";
import { Alert, DocumentViewer, Loading, PageHead, StatusPill } from "../components/ui";

const EDITABLE = ["DRAFT", "UPLOADED", "RETURNED_BY_VERIFIER", "NEEDS_FIELD_ACTION"];

export function MyClaims() {
  const { data, error } = useLoad<ClaimRow[]>("/claims");
  if (!data) return <Loading error={error} />;
  return (
    <>
      <PageHead title="My claims" subtitle="Claims you captured, newest first.">
        <Link className="btn primary" to="/claims/new">New claim</Link>
      </PageHead>
      <ul className="claim-list">
        {[...data].sort((a, b) => b.created_at.localeCompare(a.created_at)).map((c) => (
          <li key={c.id}>
            <Link to={`/claims/${c.id}`} className="card">
              <span className="mono muted">{c.id}</span>
              <strong>{c.claimant_name}</strong>
              <span className="muted">{c.policy_number} · {formatDate(c.incident_date)}</span>
              <StatusPill status={c.status} />
              {["RETURNED_BY_VERIFIER", "NEEDS_FIELD_ACTION"].includes(c.status) &&<span className="flag-text">{c.return_reason}</span>}
            </Link>
          </li>
        ))}
      </ul>
      {!data.length && <p className="muted">No claims yet. Start with “New claim”.</p>}
    </>
  );
}

const INTAKE: [string, string, { type?: string; required?: boolean; max: number }][] = [
  ["claimant_name", "Claimant name", { required: true, max: 160 }],
  ["contact", "Phone or email", { max: 160 }],
  ["policy_number", "Policy number", { required: true, max: 40 }],
  ["incident_date", "Incident date", { type: "date", required: true, max: 10 }],
  ["reported_date", "Date reported (today if left empty)", { type: "date", max: 10 }],
  ["branch", "Branch (yours if left empty)", { max: 60 }],
  ["location", "Incident location", { required: true, max: 240 }],
  ["vehicle_registration", "Vehicle registration", { required: true, max: 30 }],
  ["workshop_name", "Workshop name", { max: 160 }],
  ["workshop_address", "Workshop address", { max: 240 }],
];

export function NewClaim() {
  const navigate = useNavigate();
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // One key per form, so a double tap or a retry on a weak connection creates one claim.
  const key = useRef(`${Date.now()}-${Math.random().toString(36).slice(2)}`);
  const set = (name: string, value: string) => setValues({ ...values, [name]: value });

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const claim = await post<ClaimRow>("/claims", values, { "Idempotency-Key": key.current });
      navigate(`/claims/${claim.id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="narrow-page">
      <PageHead title="New claim" subtitle="Record the basics. You add photos and documents on the next screen." />
      <form className="card form" onSubmit={submit}>
        <Alert>{error}</Alert>
        {INTAKE.map(([name, label, options]) => (
          <label key={name}>{label}{!options.required && <span className="muted"> (optional)</span>}
            <input type={options.type ?? "text"} required={options.required} maxLength={options.max}
              max={options.type === "date" ? new Date().toISOString().slice(0, 10) : undefined}
              value={values[name] ?? ""} onChange={(e) => set(name, e.target.value)} />
          </label>
        ))}
        <label className="full">What happened <span className="muted">(optional)</span>
          <textarea rows={3} maxLength={4000} value={values.description ?? ""} onChange={(e) => set("description", e.target.value)} />
        </label>
        <button className="btn primary full" disabled={busy}>{busy ? "Saving…" : "Save and add documents"}</button>
      </form>
    </div>
  );
}

export function FieldClaim({ claim, reload }: { claim: Claim; reload: () => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const editable = EDITABLE.includes(claim.status);
  const usable = claim.documents.filter((d: Doc) => !["quarantined", "rejected", "deleted"].includes(d.status));

  async function run(label: string, work: () => Promise<unknown>) {
    setBusy(label);
    setError("");
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
      reload();
    }
  }

  function upload(files: FileList | null) {
    if (!files?.length) return;
    const body = new FormData();
    Array.from(files).forEach((file) => body.append("files", file));
    run("Uploading…", () => api(`/claims/${claim.id}/files`, { method: "POST", body }));
  }

  return (
    <div className="narrow-page">
      <Link to="/claims">Back to my claims</Link>
      <PageHead eyebrow={claim.id} title={claim.claimant_name}
        subtitle={<>{claim.policy_number} · {formatDate(claim.incident_date)} · {claim.location} <StatusPill status={claim.status} /></>} />
      <Alert>{error}</Alert>
      {claim.status === "RETURNED_BY_VERIFIER" && <Alert tone="info">The verifier asked for more evidence: {claim.return_reason}</Alert>}
      {claim.status === "NEEDS_FIELD_ACTION" && <Alert tone="info">{claim.return_reason}</Alert>}
      {claim.status === "PROCESSING" &&<Alert tone="info">Reading your documents. This page updates by itself.</Alert>}
      {!editable && claim.status !== "PROCESSING" && <Alert tone="ok">Submitted. You will see the status change here; no further action is needed.</Alert>}

      <section className="card pad">
        <h2>Documents and photos</h2>
        <p className="muted">Claim form, ID proof, repair estimate, vehicle registration and damage photos. PDF, JPG, PNG or Word.</p>
        {editable && (
          <div className="actions">
            <label className="btn primary file">Take photo
              <input type="file" accept="image/*" capture="environment" onChange={(e) => { upload(e.target.files); e.target.value = ""; }} />
            </label>
            <label className="btn file">Choose files
              <input type="file" multiple accept=".pdf,.jpg,.jpeg,.png,.docx" onChange={(e) => { upload(e.target.files); e.target.value = ""; }} />
            </label>
          </div>
        )}
        <ul className="doc-list">
          {claim.documents.map((d) => (
            <li key={d.id}>
              <span><strong>{d.filename}</strong><small className="muted">{d.status === "processed" ? d.label : d.status}</small></span>
              {d.note && <span className={d.status === "quarantined" || d.status === "rejected" ? "flag-text" : "muted"}>{d.note}</span>}
              {editable && (d.status === "stored" || d.status === "quarantined") && (
                <button type="button" className="link underline" disabled={!!busy} aria-label={`Remove ${d.filename}`}
                  onClick={() => run("Removing…", () => api(`/claims/${claim.id}/files/${d.id}`, { method: "DELETE" }))}>
                  Remove
                </button>
              )}
            </li>
          ))}
          {!claim.documents.length && <li className="muted">Nothing added yet.</li>}
        </ul>
        {editable && (
          <button className="btn primary wide" disabled={!usable.length || !!busy}
            onClick={() => run("Submitting…", () => post(`/claims/${claim.id}/ingestion`))}>
            {busy || `Submit ${usable.length} document${usable.length === 1 ? "" : "s"}`}
          </button>
        )}
      </section>
      {usable.length > 0 && <DocumentViewer documents={usable} highlight={null} title="Preview" />}
    </div>
  );
}
