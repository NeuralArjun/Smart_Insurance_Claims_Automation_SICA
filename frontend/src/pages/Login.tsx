import { useState, type FormEvent } from "react";
import { ApiError, post, ROLE_LABELS, useLoad, type User } from "../api";
import { Alert } from "../components/ui";

const DEMO_ROLES = ["verifier", "manager", "head", "field", "assessor", "admin"];
const STEPS = [
  ["Verify", "Check the auto-filled claim against its documents"],
  ["Approve", "Manager decides claims above 10,000"],
  ["Oversee", "Every action is recorded in the activity log"],
];

type Props = { onSignedIn: (token: string, user: User) => void; startError?: string };

export default function Login({ onSignedIn, startError = "" }: Props) {
  const { data: config } = useLoad<{ demo_mode: boolean; sso_enabled: boolean }>("/config");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [needsCode, setNeedsCode] = useState(false);
  const [error, setError] = useState(startError);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  async function signIn(path: string, body: unknown) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await post<{ token: string; user: User }>(path, body);
      onSignedIn(result.token, result.user);
    } catch (e) {
      if (e instanceof ApiError && e.mfaRequired) setNeedsCode(true);
      setError((e as Error).message);
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    signIn("/auth/login", { email, password, code });
  }

  function singleSignOn() {
    if (config?.sso_enabled) window.location.assign("/api/v1/auth/sso/start");
    else setNotice("Company single sign-on is not set up on this installation.");
  }

  return (
    <div className="login">
      <section className="login-intro">
        <div className="brand">Insurance Claims</div>
        <div>
          <h1>Claims intake and approval</h1>
          <dl>{STEPS.map(([term, text]) => <div key={term}><dt>{term}</dt><dd>{text}</dd></div>)}</dl>
        </div>
        <p className="muted">Authorised users only. Sign-ins are recorded.</p>
      </section>

      <main className="login-form">
        <form onSubmit={submit}>
          <h2>Sign in</h2>
          <Alert>{error}</Alert>
          <Alert tone="info">{notice}</Alert>
          <label htmlFor="email">Work email</label>
          <input id="email" type="email" autoComplete="username" required placeholder="name@company.com"
            value={email} onChange={(e) => setEmail(e.target.value)} />
          <div className="label-row">
            <label htmlFor="password">Password</label>
            <button type="button" className="link" onClick={() => setNotice("Ask your administrator to reset your password.")}>Forgot password?</button>
          </div>
          <input id="password" type="password" autoComplete="current-password" required placeholder="Enter password"
            value={password} onChange={(e) => setPassword(e.target.value)} />
          {needsCode && (
            <>
              <label htmlFor="code">Authenticator code</label>
              <input id="code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} required autoFocus
                value={code} onChange={(e) => setCode(e.target.value)} />
            </>
          )}
          <button className="btn primary wide" disabled={busy}>Sign in</button>
          <button type="button" className="btn wide" onClick={singleSignOn}>Use company single sign-on</button>

          {config?.demo_mode && (
            <div className="demo">
              <span className="muted">Demo only: open as</span>
              {DEMO_ROLES.map((role) => (
                <button key={role} type="button" className="link underline" disabled={busy}
                  onClick={() => signIn("/auth/demo", { role })}>{ROLE_LABELS[role]}</button>
              ))}
            </div>
          )}
        </form>
      </main>
    </div>
  );
}
