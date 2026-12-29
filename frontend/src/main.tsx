import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-mono/400.css";
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate, useParams } from "react-router-dom";
import { api, formatDateTime, getToken, post, ROLE_LABELS, setToken, useLoad, type Claim, type Role, type User } from "./api";
import { Loading } from "./components/ui";
import Activity from "./pages/Activity";
import { Rules, Users } from "./pages/Admin";
import Dashboard from "./pages/Dashboard";
import Retention from "./pages/Retention";
import Security from "./pages/Security";
import { FieldClaim, MyClaims, NewClaim } from "./pages/Field";
import Login from "./pages/Login";
import Policies from "./pages/Policies";
import Queue from "./pages/Queues";
import Review from "./pages/Review";
import Search from "./pages/Search";
import Workspace from "./pages/Workspace";
import "./styles.css";

const NAV: Record<Role, [string, string][]> = {
  field: [["/claims", "My claims"], ["/claims/new", "New claim"]],
  verifier: [["/verification", "Verification"], ["/all-claims", "All claims"]],
  assessor: [["/specialist", "Specialist review"], ["/delegated", "Delegated approvals"], ["/all-claims", "All claims"]],
  manager: [["/approvals", "Approvals"], ["/all-claims", "All claims"], ["/dashboard", "Dashboard"]],
  head: [["/activity", "Activity log"], ["/all-claims", "All claims"], ["/dashboard", "Dashboard"]],
  auditor: [["/activity", "Activity log"], ["/all-claims", "All claims"], ["/dashboard", "Dashboard"], ["/rules", "Rules"]],
  admin: [["/rules", "Rules"], ["/users", "Users"], ["/policies", "Policies"], ["/retention", "Retention"], ["/dashboard", "Dashboard"]],
};

type Note = { id: number; claim_id: string; message: string; read: boolean; at: string };

function Notifications() {
  const { data, reload } = useLoad<Note[]>("/notifications");
  const [open, setOpen] = useState(false);
  const location = useLocation();
  useEffect(() => { setOpen(false); reload(); }, [location.pathname, reload]);
  const unread = data?.filter((n) => !n.read).length ?? 0;

  async function toggle() {
    setOpen(!open);
    if (!open && unread) await post("/notifications/read").catch(() => undefined);
    else reload();
  }

  return (
    <div className="notes">
      <button className="link" aria-expanded={open} onClick={toggle}>
        Notifications{unread > 0 && <span className="badge">{unread}</span>}
      </button>
      {open && (
        <div className="notes-panel">
          {!data?.length && <p className="muted">Nothing yet.</p>}
          {data?.map((n) => (
            <Link key={n.id} to={`/claims/${n.claim_id}`}>
              <span>{n.message}</span><small className="muted">{formatDateTime(n.at)}</small>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

/** One claim URL; the screen shown depends on who is looking and where the claim is. */
function ClaimRoute({ user }: { user: User }) {
  const { id = "" } = useParams();
  const { data, error, reload, setData } = useLoad<Claim>(`/claims/${id}`, (c) => c.status === "PROCESSING");
  if (!data || data.id !== id) return <Loading error={error} />;
  if (user.role === "field") return <FieldClaim claim={data} reload={reload} />;
  if (user.role === "verifier" && ["PENDING_VERIFICATION", "RETURNED_BY_MANAGER"].includes(data.status))
    return <Workspace key={data.id} claim={data} onChange={setData} reload={reload} />;
  return <Review key={data.id} claim={data} user={user} onChange={setData} />;
}

function Shell({ user, onSignOut }: { user: User; onSignOut: () => void }) {
  const home = NAV[user.role][0][0];
  // A claim opened from a queue keeps that queue highlighted.
  const { pathname } = useLocation();
  const onClaim = /^\/claims\/CLM-/.test(pathname);
  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <header className="topbar">
        <Link to={home} className="brand">Insurance Claims</Link>
        <nav aria-label="Main">
          {NAV[user.role].map(([to, label]) => (
            <NavLink key={to} to={to} end className={({ isActive }) => (isActive || (onClaim && to === home) ? "active" : "")}>{label}</NavLink>
          ))}
        </nav>
        <div className="who">
          {user.role !== "admin" && <Notifications />}
          <span>{user.name} <span className="muted">{ROLE_LABELS[user.role]}</span></span>
          <Link to="/security">Security</Link>
          <button className="link underline" onClick={onSignOut}>Sign out</button>
        </div>
      </header>
      <main id="main">
        <Routes>
          <Route path="/claims" element={<MyClaims />} />
          <Route path="/claims/new" element={<NewClaim />} />
          <Route path="/claims/:id" element={<ClaimRoute user={user} />} />
          <Route path="/verification" element={<Queue key="verification" kind="verification" />} />
          <Route path="/approvals" element={<Queue key="approvals" kind="approvals" />} />
          <Route path="/specialist" element={<Queue key="specialist" kind="specialist" />} />
          <Route path="/delegated" element={<Queue key="delegated" kind="delegated" />} />
          <Route path="/all-claims" element={<Search />} />
          <Route path="/activity" element={<Activity />} />
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/rules" element={<Rules canEdit={user.role === "admin"} />} />
          <Route path="/users" element={<Users me={user.id} />} />
          <Route path="/policies" element={<Policies />} />
          <Route path="/retention" element={<Retention />} />
          <Route path="/security" element={<Security />} />
          <Route path="*" element={<Navigate to={home} replace />} />
        </Routes>
      </main>
    </>
  );
}

/** Single sign-on returns its result in the URL fragment, which is removed straight away. */
function takeSignOnResult(): string {
  const result = new URLSearchParams(window.location.hash.slice(1));
  const token = result.get("sso");
  const problem = result.get("sso_error") ?? "";
  if (token) setToken(token);
  if (token || problem) window.history.replaceState(null, "", "/");
  return problem;
}

const signOnError = takeSignOnResult();

function App() {
  const navigate = useNavigate();
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(!getToken());

  useEffect(() => {
    if (getToken()) api<User>("/auth/me").then(setUser).catch(() => setToken(null)).finally(() => setReady(true));
  }, []);

  if (!ready) return <p className="muted" role="status">Loading…</p>;
  if (!user) {
    return <Login startError={signOnError} onSignedIn={(token, signedIn) => {
      setToken(token);
      navigate("/", { replace: true });
      setUser(signedIn);
    }} />;
  }
  return <Shell user={user} onSignOut={() => { setToken(null); setUser(null); }} />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode><BrowserRouter><App /></BrowserRouter></StrictMode>,
);
