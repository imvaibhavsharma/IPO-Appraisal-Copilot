// App shell: case navigation and routes. One case per URL: /cases/:caseId/<screen>.
// Status: starter (see docs/file-ownership.md)
import { Navigate, NavLink, Outlet, Route, Routes, useParams } from "react-router-dom";

import { USE_MOCKS } from "@/api/client";
import { useCases, useMe } from "@/api/hooks";
import { cn } from "@/lib/utils";
import AuditTrail from "@/pages/AuditTrail";
import Exceptions from "@/pages/Exceptions";
import IcNotePreview from "@/pages/IcNotePreview";
import Overview from "@/pages/Overview";
import PolicyChecks from "@/pages/PolicyChecks";
import ReviewWorkspace from "@/pages/ReviewWorkspace";

const SCREENS = [
  ["review", "Review workspace"],
  ["overview", "Overview"],
  ["policy", "Policy checks"],
  ["exceptions", "Exceptions"],
  ["ic-note", "IC Note"],
  ["audit", "Audit trail"],
] as const;

function CaseLayout() {
  const { caseId } = useParams();
  const { data: me } = useMe();
  return (
    <div className="flex min-h-screen">
      <nav className="w-56 shrink-0 space-y-1 bg-brand-ink p-4 text-brand-paper">
        <div className="mb-6 font-heading text-lg font-semibold">IPO Appraisal Copilot</div>
        {SCREENS.map(([path, label]) => (
          <NavLink key={path} to={`/cases/${caseId}/${path}`}
            className={({ isActive }) => cn("block rounded px-3 py-2 text-sm hover:bg-white/10", isActive && "bg-white/15")}>
            {label}
          </NavLink>
        ))}
        <div className="pt-6 text-xs text-brand-paper/70">{me?.user.name} · {me?.user.role}</div>
        {USE_MOCKS && <div className="text-xs text-brand-accent">Mock data (illustrative)</div>}
      </nav>
      <main className="flex-1 p-6"><Outlet /></main>
    </div>
  );
}

function FirstCase() {
  const { data } = useCases();
  const first = data?.items[0];
  return first ? <Navigate to={`/cases/${first.case_id}/review`} replace /> : <p className="p-6">Loading cases…</p>;
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<FirstCase />} />
      <Route path="/cases/:caseId" element={<CaseLayout />}>
        <Route index element={<Navigate to="review" replace />} />
        <Route path="review" element={<ReviewWorkspace />} />
        <Route path="overview" element={<Overview />} />
        <Route path="policy" element={<PolicyChecks />} />
        <Route path="exceptions" element={<Exceptions />} />
        <Route path="ic-note" element={<IcNotePreview />} />
        <Route path="audit" element={<AuditTrail />} />
      </Route>
    </Routes>
  );
}
