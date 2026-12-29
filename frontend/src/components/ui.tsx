import { useEffect, useState, type ReactNode } from "react";
import { blob, statusLabel, type Doc } from "../api";

export function Alert({ children, tone = "error" }: { children: ReactNode; tone?: "error" | "info" | "ok" }) {
  if (!children) return null;
  return <div className={`alert alert-${tone}`} role={tone === "error" ? "alert" : "status"}>{children}</div>;
}

export function Loading({ error }: { error: string }) {
  return error ? <Alert>{error}</Alert> : <p className="muted" role="status">Loading…</p>;
}

const TONES: Record<string, string> = {
  APPROVED: "good", REJECTED: "bad", RETURNED_BY_MANAGER: "warn", RETURNED_BY_VERIFIER: "warn",
  NEEDS_FIELD_ACTION: "warn", SPECIALIST_REVIEW: "warn",
};

export const StatusPill = ({ status }: { status: string }) =>
  <span className={`pill ${TONES[status] ?? ""}`}>{statusLabel(status)}</span>;

export function Stat({ label, value }: { label: string; value: ReactNode }) {
  return <div className="stat"><span>{label}</span><strong>{value}</strong></div>;
}

export function PageHead({ eyebrow, title, subtitle, children }:
  { eyebrow?: string; title: string; subtitle?: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-head">
      <div>
        {eyebrow && <div className="mono muted">{eyebrow}</div>}
        <h1>{title}</h1>
        {subtitle && <p className="muted">{subtitle}</p>}
      </div>
      {children && <div className="actions">{children}</div>}
    </header>
  );
}

/** Page images need the sign-in header, so they are fetched and shown from an object URL. */
function usePageImage(fileId: string | undefined, page: number) {
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    let created = "";
    setUrl("");
    setFailed(false);
    if (fileId) {
      blob(`/documents/${fileId}/pages/${page}`)
        .then((data) => { if (live) { created = URL.createObjectURL(data); setUrl(created); } })
        .catch(() => { if (live) setFailed(true); });
    }
    return () => { live = false; if (created) URL.revokeObjectURL(created); };
  }, [fileId, page]);
  return { url, failed };
}

export type Highlight = { fileId: string; page: number; bbox: number[] | null };

export function DocumentViewer({ documents, highlight, title = "Source document" }:
  { documents: Doc[]; highlight: Highlight | null; title?: string }) {
  const viewable = documents.filter((d) => !["quarantined", "rejected", "deleted"].includes(d.status));
  const [selected, setSelected] = useState("");
  const [page, setPage] = useState(1);
  useEffect(() => {
    if (highlight) { setSelected(highlight.fileId); setPage(highlight.page); }
  }, [highlight]);

  const current = viewable.find((d) => d.id === selected) ?? viewable[0];
  const { url, failed } = usePageImage(current?.id, page);
  const box = highlight && highlight.fileId === current?.id && highlight.page === page ? highlight.bbox : null;

  return (
    <section className="card viewer" aria-label={title}>
      <div className="card-head">
        <h2>{title}</h2>
        <div className="tabs" role="tablist">
          {viewable.map((d) => (
            <button key={d.id} role="tab" aria-selected={d.id === current?.id}
              className={d.id === current?.id ? "tab selected" : "tab"}
              onClick={() => { setSelected(d.id); setPage(1); }}>{d.label}</button>
          ))}
        </div>
      </div>
      <div className="viewer-stage">
        {!current ? <p className="muted">No documents to show.</p>
          : failed ? <p className="muted">This page could not be shown.</p>
          : !url ? <p className="muted">Loading page…</p>
          : (
            <div className="page-image">
              <img src={url} alt={`${current.label}, page ${page}`} />
              {box && <div className="bbox" style={{
                left: `${box[0] * 100}%`, top: `${box[1] * 100}%`,
                width: `${(box[2] - box[0]) * 100}%`, height: `${(box[3] - box[1]) * 100}%`,
              }} />}
            </div>
          )}
      </div>
      {current && (
        <div className="viewer-foot muted">
          <span>Page {page} of {current.pages || 1} · <span className="mono">{current.id}</span></span>
          {current.pages > 1 && (
            <span className="actions">
              <button className="btn small" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
              <button className="btn small" disabled={page >= current.pages} onClick={() => setPage(page + 1)}>Next</button>
            </span>
          )}
        </div>
      )}
    </section>
  );
}
