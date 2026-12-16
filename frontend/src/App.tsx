// App shell: sign-in until a demo user is chosen, the case list at /, then one case per URL: /cases/:caseId/<screen>,
// framed by the top bar, a grouped menu, the case banner and the footer.
import { useState } from "react";
import { Navigate, NavLink, Outlet, Route, Routes, useNavigate, useParams } from "react-router-dom";
import {
  Archive, ArrowLeft, Calculator, ChevronRight, Download, FileSearch, FileText, LayoutDashboard, ScrollText, ShieldCheck,
  TriangleExclamationPoint,
} from "lucide-react";

import { demoUser, USE_MOCKS } from "@/api/client";
import { useArchiveCase, useCase, useMe } from "@/api/hooks";
import { Footer, SignIn, TopBar } from "@/components/AppShell";
import { ActionDialog, ist } from "@/components/common";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "@/components/StatusBadge";
import { cn } from "@/lib/utils";
import AuditTrail from "@/pages/AuditTrail";
import Cases from "@/pages/Cases";
import Exceptions from "@/pages/Exceptions";
import IcNotePreview from "@/pages/IcNotePreview";
import Metrics from "@/pages/Metrics";
import Outputs from "@/pages/Outputs";
import Overview from "@/pages/Overview";
import PolicyChecks from "@/pages/PolicyChecks";
import ReviewWorkspace from "@/pages/ReviewWorkspace";

// The order follows the pipeline and then the reviewer's work.
const MENU = [
  { group: "Case", items: [["overview", "Overview", LayoutDashboard]] },
  { group: "Review", items: [
    ["review", "Review workspace", FileSearch],
    ["metrics", "Metrics", Calculator],
    ["policy", "Policy checks", ShieldCheck],
    ["exceptions", "Exceptions", TriangleExclamationPoint],
  ] },
  { group: "Deliver", items: [
    ["ic-note", "IC Note", FileText],
    ["outputs", "Outputs", Download],
    ["audit", "Audit trail", ScrollText],
  ] },
] as const;

const ISSUE = { fresh: "Fresh issue", ofs: "Offer for sale", both: "Fresh issue and offer for sale" } as const;

const RUNNING = ["Ingesting", "Extracting", "Analysing"];

/** Archive: Reviewer or Admin, with a reason. The case is kept and read-only; nothing is ever deleted. */
function ArchiveButton({ caseId, issuer }: { caseId: string; issuer: string }) {
  const [open, setOpen] = useState(false);
  const archive = useArchiveCase(caseId);
  const navigate = useNavigate();
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setOpen(true)}><Archive />Archive case</Button>
      {open && (
        <ActionDialog
          title={`Archive ${issuer}?`}
          description="The case becomes read-only and leaves the main case list. Nothing is deleted: it stays readable under Show archived, and the reason goes into the audit trail."
          fields={[{ name: "reason", label: "Reason", multiline: true, hint: "For example: test case created by mistake" }]}
          submitLabel="Archive case"
          onClose={() => setOpen(false)}
          onSubmit={({ reason }) => archive.mutateAsync(reason).then(() => navigate("/"))}
        />
      )}
    </>
  );
}

function CaseBanner({ caseId }: { caseId: string }) {
  const { data: c } = useCase(caseId);
  const me = useMe();
  if (!c) return <div className="h-[92px] border-b bg-card" />;
  const canArchive = ["Reviewer", "Admin"].includes(me.data?.user.role ?? "") && c.state !== "Archived" && !RUNNING.includes(c.state);
  const facts = [
    c.ipo_type,
    c.issue_type ? ISSUE[c.issue_type] : null,
    c.price_band.display ? `Price band ${c.price_band.display}` : null,
    `As of ${ist(c.appraisal_as_of)} IST`,
  ].filter(Boolean);
  return (
    <div className="border-b bg-card px-4 py-4 md:px-8">
      <nav className="flex items-center gap-1 text-xs text-muted-foreground">
        <NavLink to="/" className="hover:text-foreground hover:underline">Cases</NavLink>
        <ChevronRight className="size-3" /><span className="truncate">{c.issuer_name}</span>
      </nav>
      <div className="mt-1 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="truncate text-xl">{c.issuer_name}</h1>
          <p className="text-sm text-muted-foreground">{facts.join(" · ")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-muted-foreground">State</span><StatusBadge status={c.state} />
          <span className="ml-2 text-muted-foreground">Conclusion</span><StatusBadge status={c.conclusion.text} />
          {canArchive && <span className="ml-2"><ArchiveButton caseId={caseId} issuer={c.issuer_name} /></span>}
        </div>
      </div>
      {c.state === "Archived" && (
        <p className="mt-3 rounded-md border bg-muted px-3 py-2 text-sm text-muted-foreground">
          This case is archived: read-only, kept for the record. The reason is in the audit trail.
        </p>
      )}
    </div>
  );
}

function CaseLayout() {
  const { caseId = "" } = useParams();
  const { data: c } = useCase(caseId);
  return (
    <div className="flex min-h-screen flex-col">
      <TopBar />
      <div className="flex flex-1 flex-col md:flex-row">
        <nav className="shrink-0 bg-brand-ink px-3 py-4 text-brand-paper md:sticky md:top-16 md:h-[calc(100vh-4rem)] md:w-60 md:overflow-auto">
          <NavLink to="/" end className="mb-3 flex items-center gap-2 rounded-md px-3 py-2 text-sm text-white/80 hover:bg-white/10 hover:text-white">
            <ArrowLeft className="size-4" />All cases
          </NavLink>
          {MENU.map(({ group, items }) => (
            <div key={group} className="mb-3">
              <div className="px-3 pb-1 text-[11px] font-semibold tracking-wider text-white/45 uppercase">{group}</div>
              {items.map(([path, label, Icon]) => (
                <NavLink key={path} to={`/cases/${caseId}/${path}`}
                  className={({ isActive }) => cn(
                    "flex items-center gap-2.5 rounded-md border-l-2 border-transparent px-3 py-2 text-sm text-white/80 hover:bg-white/10 hover:text-white",
                    isActive && "border-brand-accent bg-white/12 font-medium text-white",
                  )}>
                  <Icon className="size-4 opacity-80" />
                  <span className="flex-1">{label}</span>
                  {path === "exceptions" && !!c?.exception_counts.open && (
                    <span className="rounded-full bg-white/15 px-2 py-0.5 text-[11px]">{c.exception_counts.open}</span>
                  )}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
        <main className="flex min-w-0 flex-1 flex-col">
          <CaseBanner caseId={caseId} />
          <div className="w-full max-w-[1500px] flex-1 p-4 md:px-8 md:py-6"><Outlet /></div>
          <Footer />
        </main>
      </div>
    </div>
  );
}

export default function App() {
  if (!USE_MOCKS && !demoUser()) return <SignIn />;
  return (
    <Routes>
      <Route path="/" element={<Cases />} />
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
