import { useState, type FormEvent } from "react";
import { post, useLoad, type User } from "../api";
import { Alert, Loading, PageHead } from "../components/ui";

type Setup = { secret: string; uri: string };

export default function Security() {
  const { data, error, reload } = useLoad<User>("/auth/me");
  const [setup, setSetup] = useState<Setup | null>(null);
  const [code, setCode] = useState("");
  const [problem, setProblem] = useState("");

  async function run(work: () => Promise<unknown>) {
    setProblem("");
    try {
      await work();
    } catch (e) {
      setProblem((e as Error).message);
    }
  }

  function confirm(event: FormEvent) {
    event.preventDefault();
    run(async () => {
      await post(data?.mfa_enabled ? "/auth/mfa/disable" : "/auth/mfa/enable", { code });
      setSetup(null);
      setCode("");
      reload();
    });
  }

  if (!data) return <Loading error={error} />;
  const on = data.mfa_enabled;
  return (
    <div className="narrow-page">
      <PageHead title="Two-step sign-in" subtitle="Ask for a code from an authenticator app as well as your password." />
      <Alert>{problem}</Alert>
      <Alert tone="ok">{on && "Two-step sign-in is on."}</Alert>
      {!on && !setup && (
        <button className="btn primary" onClick={() => run(async () => setSetup(await post<Setup>("/auth/mfa/setup")))}>
          Set up two-step sign-in
        </button>
      )}
      {(on || setup) && (
        <form className="card form" onSubmit={confirm}>
          {setup && (
            <p className="full">
              In your authenticator app, add an account by key and enter <strong className="mono">{setup.secret}</strong>.
              Then type the six-digit code it shows. <a href={setup.uri}>Open in an authenticator app on this device</a>
            </p>
          )}
          <label>Authenticator code
            <input inputMode="numeric" autoComplete="one-time-code" maxLength={6} required
              value={code} onChange={(e) => setCode(e.target.value)} />
          </label>
          <button className="btn primary full">{on ? "Turn off two-step sign-in" : "Turn on two-step sign-in"}</button>
        </form>
      )}
    </div>
  );
}
