import { useState, type FormEvent } from "react";
import { formatDate, post, useLoad } from "../api";
import { Alert, Loading, PageHead } from "../components/ui";

type Policy = {
  number: string; holder: string; vehicle_registration: string; start_date: string; end_date: string;
  status: string; covered_causes: string[]; deductible: string; depreciation_percent: string;
  limit: string; clause: string;
};

const CAUSES = ["collision", "theft", "fire", "flood", "vandalism", "hail"];
const EMPTY = {
  number: "", holder: "", vehicle_registration: "", start_date: "", end_date: "",
  deductible: "", depreciation_percent: "", limit: "", clause: "",
};
type TextKey = keyof typeof EMPTY;

const INPUTS: [TextKey, string, { type?: string; max?: number; optional?: boolean }][] = [
  ["number", "Policy number", { max: 40 }],
  ["holder", "Policy holder", { max: 160 }],
  ["vehicle_registration", "Vehicle registration", { max: 30 }],
  ["start_date", "Cover starts", { type: "date" }],
  ["end_date", "Cover ends", { type: "date" }],
  ["deductible", "Deductible", { type: "number" }],
  ["depreciation_percent", "Depreciation on parts, %", { type: "number" }],
  ["limit", "Policy limit", { type: "number" }],
  ["clause", "Clause reference", { max: 60, optional: true }],
];

function PolicyForm({ onSaved }: { onSaved: (number: string) => void }) {
  const [values, setValues] = useState(EMPTY);
  const [causes, setCauses] = useState<string[]>(CAUSES);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    try {
      const saved = await post<Policy>("/admin/policies", { ...values, covered_causes: causes });
      setValues(EMPTY);
      onSaved(saved.number);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <form className="card form" onSubmit={submit}>
      <Alert>{error}</Alert>
      {INPUTS.map(([key, label, { type = "text", max, optional }]) => (
        <label key={key}>{label}
          <input type={type} required={!optional} maxLength={max} min={type === "number" ? 0 : undefined}
            step={type === "number" ? "0.01" : undefined} value={values[key]}
            onChange={(e) => setValues({ ...values, [key]: e.target.value })} />
        </label>
      ))}
      <fieldset className="full checks">
        <legend>Covered causes</legend>
        {CAUSES.map((cause) => (
          <label key={cause}>
            <input type="checkbox" checked={causes.includes(cause)}
              onChange={() => setCauses(causes.includes(cause) ? causes.filter((c) => c !== cause) : [...causes, cause])} />
            {cause}
          </label>
        ))}
      </fieldset>
      <button className="btn primary full" disabled={!causes.length}>Add policy</button>
    </form>
  );
}

export default function Policies() {
  const { data, error, reload } = useLoad<Policy[]>("/admin/policies");
  const [saved, setSaved] = useState("");
  if (!data) return <Loading error={error} />;
  return (
    <>
      <PageHead title="Policy register"
        subtitle="The claim checks look policies up here, until your policy system is connected." />
      <Alert tone="ok">{saved && `Added policy ${saved}.`}</Alert>
      <PolicyForm onSaved={(number) => { setSaved(number); reload(); }} />
      <div className="card table-card">
        <table>
          <thead>
            <tr><th>Policy</th><th>Holder</th><th>Vehicle</th><th>Cover period</th><th>Causes</th><th className="num">Deductible</th><th className="num">Limit</th></tr>
          </thead>
          <tbody>
            {data.map((p) => (
              <tr key={p.number}>
                <td className="mono">{p.number}</td><td>{p.holder}</td><td>{p.vehicle_registration}</td>
                <td>{formatDate(p.start_date)} to {formatDate(p.end_date)}</td><td>{p.covered_causes.join(", ")}</td>
                <td className="num">{p.deductible}</td><td className="num">{p.limit}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
