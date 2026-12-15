// App shell: case navigation, user switcher and routes. One case per URL: /cases/:caseId/<screen>.
import { Navigate, NavLink, Outlet, Route, Routes, useParams } from "react-router-dom";

import { DEMO_USERS, demoUser, setDemoUser, USE_MOCKS } from "@/api/client";
import { useCase, useCases, useMe } from "@/api/hooks";
import { Pending } from "@/components/common";
import { cn } from "@/lib/utils";
import AuditTrail from "@/pages/AuditTrail";
import Exceptions from "@/pages/Exceptions";
import IcNotePreview from "@/pages/IcNotePreview";
import Metrics from "@/pages/Metrics";
import Outputs from "@/pages/Outputs";
import Overview from "@/pages/Overview";
import PolicyChecks from "@/pages/PolicyChecks";
import ReviewWorkspace from "@/pages/ReviewWorkspace";

// The order follows the pipeline and then the reviewer's work.
const SCREENS = [
  ["overview", "Overview"],
  ["review", "Review workspace"],
  ["metrics", "Metrics"],
  ["policy", "Policy checks"],
  ["exceptions", "Exceptions"],
  ["ic-note", "IC Note"],
  ["outputs", "Outputs"],
  ["audit", "Audit trail"],
] as const;

function CaseLayout() {
  const { caseId = "" } = useParams();
  const me = useMe();
  const { data: c } = useCase(caseId);
  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <nav className="shrink-0 space-y-1 bg-brand-ink p-4 text-brand-paper md:sticky md:top-0 md:h-screen md:w-52 md:overflow-auto">
        <div className="mb-4 font-heading text-lg font-semibold">IPO Appraisal Copilot</div>
        {SCREENS.map(([path, label]) => (
          <NavLink key={path} to={`/cases/${caseId}/${path}`}
            className={({ isActive }) => cn("flex justify-between rounded px-3 py-2 text-sm hover:bg-white/10", isActive && "bg-white/15")}>
            {label}
            {path === "exceptions" && !!c?.exception_counts.open && <span className="text-xs">{c.exception_counts.open}</span>}
          </NavLink>
        ))}
        <div className="pt-4 text-xs text-brand-paper/70">{me.data ? `${me.data.user.name} · ${me.data.user.role}` : me.error ? "Not signed in" : ""}</div>
        {USE_MOCKS ? <div className="text-xs text-brand-paper">Mock data (illustrative)</div> : (
          <select aria-label="Demo user" value={demoUser()} onChange={(e) => setDemoUser(e.target.value)}
            className="w-full rounded border border-white/30 bg-brand-ink px-2 py-1 text-xs">
            <option value="" disabled>Choose a demo user</option>
            {DEMO_USERS.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
          </select>
        )}
      </nav>
      <main className="min-w-0 flex-1 p-4 md:p-6">
        {c && <p className="mb-3 text-xs text-muted-foreground">{c.issuer_name} · {c.state} · <strong>{c.conclusion.text}</strong></p>}
        <Outlet />
      </main>
    </div>
  );
}

function FirstCase() {
  const q = useCases();
  const first = q.data?.items[0];
  if (first) return <Navigate to={`/cases/${first.case_id}/overview`} replace />;
  if (q.data) return <p className="p-6">No cases yet.</p>;
  return (
    <div className="max-w-md space-y-3 p-6">
      <Pending q={q} />
      {!USE_MOCKS && q.error && (
        <select aria-label="Demo user" value={demoUser()} onChange={(e) => setDemoUser(e.target.value)} className="rounded border px-2 py-1 text-sm">
          <option value="" disabled>Choose a demo user</option>
          {DEMO_USERS.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
        </select>
      )}
    </div>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<FirstCase />} />
      <Route path="/cases/:caseId" element={<CaseLayout />}>
        <Route index element={<Navigate to="overview" replace />} />
        <Route path="overview" element={<Overview />} />
        <Route path="review" element={<ReviewWorkspace />} />
        <Route path="metrics" element={<Metrics />} />
        <Route path="policy" element={<PolicyChecks />} />
        <Route path="exceptions" element={<Exceptions />} />
        <Route path="ic-note" element={<IcNotePreview />} />
        <Route path="outputs" element={<Outputs />} />
        <Route path="audit" element={<AuditTrail />} />
      </Route>
    </Routes>
  );
}
