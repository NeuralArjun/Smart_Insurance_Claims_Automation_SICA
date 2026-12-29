import { useState, type FormEvent } from "react";
import { formatDateTime, post, ROLE_LABELS, useLoad, type User } from "../api";
import { Alert, Loading, PageHead } from "../components/ui";

type CustomDocument = { key: string; label: string; keywords: string[] };
type Config = {
  threshold: string; threshold_operator: string; threshold_basis: string; tax_rate: string;
  confidence_threshold: number; required_documents: string[]; required_fields: string[];
  max_file_mb: number; max_pages: number;
  custom_documents: CustomDocument[]; specialist_checks: string[]; sla_hours: number; retention_days: number;
};
type ListKey = "required_documents" | "required_fields" | "specialist_checks";
type RuleData = {
  versions: { version: string; config: Config; active: boolean; created_by: string; created_at: string }[];
  document_types: Record<string, string>; fields: Record<string, string>;
  specialist_options: Record<string, string>;
};

const keyFor = (label: string) =>
  `doc_${label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "")}`.slice(0, 30);

function CustomTypes({ items, onChange }: { items: CustomDocument[]; onChange: (items: CustomDocument[]) => void }) {
  const [label, setLabel] = useState("");
  const [words, setWords] = useState("");
  const keywords = words.split(",").map((w) => w.trim()).filter(Boolean);

  function add() {
    onChange([...items, { key: keyFor(label), label: label.trim(), keywords }]);
    setLabel("");
    setWords("");
  }

  return (
    <fieldset className="full checks">
      <legend>Extra document types</legend>
      {items.map((d) => (
        <p key={d.key}>
          <strong>{d.label}</strong> <span className="muted">recognised by: {d.keywords.join(", ")}</span>{" "}
          <button type="button" className="link underline" onClick={() => onChange(items.filter((x) => x.key !== d.key))}>Remove</button>
        </p>
      ))}
      <label>Name<input value={label} maxLength={60} onChange={(e) => setLabel(e.target.value)} /></label>
      <label>Words that identify it, comma separated<input value={words} onChange={(e) => setWords(e.target.value)} /></label>
      <button type="button" className="btn small" disabled={label.trim().length < 2 || !keywords.length || keyFor(label).length < 5} onClick={add}>Add type</button>
    </fieldset>
  );
}

function RuleForm({ rules, canEdit, onSaved }: { rules: RuleData; canEdit: boolean; onSaved: (version: string) => void }) {
  const [config, setConfig] = useState<Config>((rules.versions.find((v) => v.active) ?? rules.versions[0]).config);
  const [error, setError] = useState("");
  const set = <K extends keyof Config>(key: K, value: Config[K]) => setConfig({ ...config, [key]: value });
  const toggle = (key: ListKey, item: string) =>
    set(key, config[key].includes(item) ? config[key].filter((x) => x !== item) : [...config[key], item]);

  async function publish(event: FormEvent) {
    event.preventDefault();
    setError("");
    try {
      onSaved((await post<{ version: string }>("/admin/rules", config)).version);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const documentTypes = {
    ...Object.fromEntries(Object.entries(rules.document_types).filter(([id]) => !id.startsWith("doc_"))),
    ...Object.fromEntries(config.custom_documents.map((d) => [d.key, d.label])),
  };
  const setCustom = (custom_documents: CustomDocument[]) => setConfig({
    ...config, custom_documents,
    required_documents: config.required_documents.filter(
      (id) => !id.startsWith("doc_") || custom_documents.some((d) => d.key === id)),
  });

  const checklist = (key: ListKey, title: string, items: Record<string, string>) => (
    <fieldset className="full checks">
      <legend>{title}</legend>
      {Object.entries(items).map(([id, name]) => (
        <label key={id}><input type="checkbox" checked={config[key].includes(id)} onChange={() => toggle(key, id)} />{name}</label>
      ))}
    </fieldset>
  );

  return (
    <form className="card form" onSubmit={publish}>
      <Alert>{error}</Alert>
      <fieldset className="contents" disabled={!canEdit}>
        <label>Manager approval threshold<input inputMode="decimal" value={config.threshold} onChange={(e) => set("threshold", e.target.value)} /></label>
        <label>Goes to a manager when the amount is
          <select value={config.threshold_operator} onChange={(e) => set("threshold_operator", e.target.value)}>
            <option value=">">above the threshold</option><option value=">=">at or above the threshold</option>
          </select>
        </label>
        <label>Amount compared
          <select value={config.threshold_basis} onChange={(e) => set("threshold_basis", e.target.value)}>
            <option value="assessed">Assessed amount</option><option value="claimed">Claimed amount</option>
          </select>
        </label>
        <label>Tax rate (0.10 is 10%)<input inputMode="decimal" value={config.tax_rate} onChange={(e) => set("tax_rate", e.target.value)} /></label>
        <label>Flag fields below confidence<input type="number" min={0} max={1} step={0.01} value={config.confidence_threshold} onChange={(e) => set("confidence_threshold", Number(e.target.value))} /></label>
        <label>Largest file, MB<input type="number" min={1} max={50} value={config.max_file_mb} onChange={(e) => set("max_file_mb", Number(e.target.value))} /></label>
        <label>Most pages per file<input type="number" min={1} max={200} value={config.max_pages} onChange={(e) => set("max_pages", Number(e.target.value))} /></label>
        <label>Flag claims waiting longer than, hours<input type="number" min={1} max={2000} value={config.sla_hours} onChange={(e) => set("sla_hours", Number(e.target.value))} /></label>
        <label>Delete closed claim data after, days (0 keeps it)<input type="number" min={0} max={36500} value={config.retention_days} onChange={(e) => set("retention_days", Number(e.target.value))} /></label>
        <CustomTypes items={config.custom_documents} onChange={setCustom} />
        {checklist("required_documents", "Required documents", documentTypes)}
        {checklist("required_fields", "Required fields", rules.fields)}
        {checklist("specialist_checks", "A problem in these checks sends the claim to a specialist", rules.specialist_options)}
        {canEdit && <button className="btn primary full">Publish as a new version</button>}
      </fieldset>
    </form>
  );
}

export function Rules({ canEdit }: { canEdit: boolean }) {
  const { data, error, reload } = useLoad<RuleData>("/admin/rules");
  const [saved, setSaved] = useState("");
  if (!data) return <Loading error={error} />;
  return (
    <>
      <PageHead title="Claim rules" subtitle="Publishing creates a new version. Earlier decisions keep the version they were made under." />
      <Alert tone="ok">{saved && `Published rules ${saved}.`}</Alert>
      <RuleForm key={data.versions[0].version} rules={data} canEdit={canEdit} onSaved={(v) => { setSaved(v); reload(); }} />
      <div className="card table-card">
        <table>
          <thead><tr><th>Version</th><th>Published by</th><th>When</th><th>State</th></tr></thead>
          <tbody>
            {data.versions.map((v) => (
              <tr key={v.version}><td className="mono">{v.version}</td><td>{v.created_by}</td><td>{formatDateTime(v.created_at)}</td><td>{v.active ? "Active" : "Retired"}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

const NEW_USER = { name: "", email: "", role: "verifier", password: "", region: "" };

function PasswordReset({ person, onSave, onCancel }: {
  person: User; onSave: (password: string) => void; onCancel: () => void;
}) {
  const [password, setPassword] = useState("");
  return (
    <form className="card form" onSubmit={(e) => { e.preventDefault(); onSave(password); }}>
      <label className="full">New temporary password for {person.name} (10+ characters)
        <input required autoFocus type="password" autoComplete="new-password" minLength={10}
          value={password} onChange={(e) => setPassword(e.target.value)} />
      </label>
      <button className="btn primary">Save password</button>
      <button type="button" className="btn" onClick={onCancel}>Cancel</button>
    </form>
  );
}

export function Users({ me }: { me: number }) {
  const { data, error, reload } = useLoad<User[]>("/admin/users");
  const [form, setForm] = useState(NEW_USER);
  const [actionError, setActionError] = useState("");
  const [resetting, setResetting] = useState<User | null>(null);
  const [done, setDone] = useState("");

  async function resetPassword(person: User, password: string) {
    setDone("");
    if (await run(() => post(`/admin/users/${person.id}/password`, { password }))) {
      setResetting(null);
      setDone(`Password changed for ${person.name}. They are signed out everywhere.`);
    }
  }

  async function run(work: () => Promise<unknown>) {
    setActionError("");
    try {
      await work();
      reload();
      return true;
    } catch (e) {
      setActionError((e as Error).message);
      return false;
    }
  }

  async function add(event: FormEvent) {
    event.preventDefault();
    if (await run(() => post("/admin/users", form))) setForm(NEW_USER);
  }

  if (!data) return <Loading error={error} />;
  return (
    <>
      <PageHead title="Users and roles" subtitle="Each person sees only what their role needs." />
      <Alert>{actionError}</Alert>
      <Alert tone="ok">{done}</Alert>
      {resetting && <PasswordReset key={resetting.id} person={resetting} onCancel={() => setResetting(null)}
        onSave={(password) => resetPassword(resetting, password)} />}
      <form className="card form" onSubmit={add}>
        <label>Name<input required minLength={2} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        <label>Work email<input required type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></label>
        <label>Role
          <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
            {Object.entries(ROLE_LABELS).filter(([k]) => k !== "system").map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label>Temporary password (10+ characters)<input required type="password" autoComplete="new-password" minLength={10} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
        <label>Branch (optional)<input maxLength={60} value={form.region} onChange={(e) => setForm({ ...form, region: e.target.value })} /></label>
        <button className="btn primary full">Add user</button>
      </form>
      <div className="card table-card">
        <table>
          <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Branch</th><th>State</th><th><span className="sr-only">Action</span></th></tr></thead>
          <tbody>
            {data.map((u) => (
              <tr key={u.id}>
                <td>{u.name}</td><td>{u.email}</td><td>{ROLE_LABELS[u.role]}</td><td>{u.region}</td><td>{u.active ? "Active" : "Disabled"}</td>
                <td className="num">{u.id !== me && <button className="btn small" onClick={() => { setDone(""); setResetting(u); }}>Reset password</button>}{" "}{u.id !== me && u.mfa_enabled &&<button className="btn small" onClick={() => run(() => post(`/admin/users/${u.id}/mfa-reset`))}>Reset two-step</button>}{" "}{u.id !== me && <button className="btn small" onClick={() => run(() => post(`/admin/users/${u.id}/toggle`))}>{u.active ? "Disable" : "Enable"}</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
