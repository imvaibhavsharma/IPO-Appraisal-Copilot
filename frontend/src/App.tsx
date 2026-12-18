// App shell: sign-in until a demo user is chosen, the case list at /, then one case per URL: /cases/:caseId/<screen>,
// framed by the sidebar (case card and grouped menu with counts), the breadcrumb bar and the case header.
import { useState } from "react";
import { Link, Navigate, Outlet, Route, Routes, useLocation, useNavigate, useParams } from "react-router-dom";
import {
  Archive, ChevronLeft, Calculator, Columns3, History, LayoutGrid, Package, ShieldCheck, SquarePen,
  TriangleAlert,
} from "lucide-react";

import { demoUser, USE_MOCKS } from "@/api/client";
import { useArchiveCase, useCase, useFields, useIcNote, useMe } from "@/api/hooks";
import { Frame, SideGroup, SideLink, SignIn } from "@/components/AppShell";
import { ActionDialog, Banner, ISSUE, istShort, needsAttention } from "@/components/common";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "@/components/StatusBadge";
import AuditTrail from "@/pages/AuditTrail";
import Cases from "@/pages/Cases";
import Exceptions from "@/pages/Exceptions";
import IcNotePreview from "@/pages/IcNotePreview";
import Metrics from "@/pages/Metrics";
import Outputs from "@/pages/Outputs";
import Overview from "@/pages/Overview";
import PolicyChecks from "@/pages/PolicyChecks";
import ReviewWorkspace from "@/pages/ReviewWorkspace";

const SCREEN: Record<string, string> = {
  overview: "Overview", review: "Review workspace", metrics: "Metrics", policy: "Policy checks", exceptions: "Exceptions",
  "ic-note": "IC Note", outputs: "Outputs", audit: "Audit trail",
};

const RUNNING = ["Ingesting", "Extracting", "Analysing"];

/** Archive: Reviewer or Admin, with a reason. The case is kept and read-only; nothing is ever deleted. */
function ArchiveButton({ caseId, issuer }: { caseId: string; issuer: string }) {
  const [open, setOpen] = useState(false);
  const archive = useArchiveCase(caseId);
  const navigate = useNavigate();
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setOpen(true)}><Archive />Archive</Button>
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

function Dot() {
  return <span className="text-ink-300">·</span>;
}

function CaseHeader({ caseId }: { caseId: string }) {
  const { data: c } = useCase(caseId);
  const me = useMe();
  if (!c) return <div className="h-[100px] border-b bg-card" />;
  const canArchive = ["Reviewer", "Admin"].includes(me.data?.user.role ?? "") && c.state !== "Archived" && !RUNNING.includes(c.state);
  return (
    <div className="border-b bg-card px-5 py-5 md:px-8">
      <div className="grid items-end gap-x-8 gap-y-4 lg:grid-cols-[minmax(0,1fr)_auto]">
        <div className="min-w-0">
          <h1 className="truncate text-[30px] leading-9">{c.issuer_name}</h1>
          <p className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[13.5px] text-ink-600">
            <span>{c.ipo_type}</span>
            {c.issue_type && <><Dot /><span>{ISSUE[c.issue_type]}</span></>}
            {c.price_band.display && <><Dot /><span>Price band <span className="text-ink-950">{c.price_band.display}</span></span></>}
            <Dot /><span>Appraisal as of <span className="font-medium text-ink-950">{istShort(c.appraisal_as_of)} IST</span></span>
            <Dot /><span>Rules <span className="font-mono text-[12.5px]">{c.pinned.rules_version}</span></span>
          </p>
        </div>
        <div className="flex flex-wrap items-end gap-6 lg:justify-end">
          <div className="space-y-1"><div className="label-caps">State</div><StatusBadge status={c.state} /></div>
          <div className="space-y-1"><div className="label-caps">Conclusion</div><StatusBadge status={c.conclusion.text} /></div>
          {canArchive && <ArchiveButton caseId={caseId} issuer={c.issuer_name} />}
        </div>
      </div>
      {c.state === "Archived" && (
        <Banner tone="warn" className="mt-4" title="This case is archived.">Read-only, kept for the record. The reason is in the audit trail.</Banner>
      )}
    </div>
  );
}

function CaseNav({ caseId }: { caseId: string }) {
  const { data: c } = useCase(caseId);
  const fields = useFields(caseId, "Consolidated");
  const note = useIcNote(caseId);
  const base = `/cases/${caseId}`;
  const attention = fields.data?.items.filter(needsAttention).length;
  const sections = note.data?.sections.filter((s) => !s.requires_human);
  return (
    <>
      <Link to="/" className="mt-2 flex h-[34px] items-center gap-2 rounded-md px-2.5 text-[14px] text-ink-700 no-underline hover:bg-ink-100">
        <ChevronLeft className="size-4" />All cases
      </Link>
      {c && (
        <div className="mt-2 rounded-lg border bg-card px-3.5 py-3 shadow-xs">
          <div className="label-caps truncate">{c.ipo_type}{c.issue_type ? ` · ${ISSUE[c.issue_type]}` : ""}</div>
          <div className="mt-1 truncate text-[14px] font-semibold">{c.issuer_name}</div>
          <div className="mt-1.5 flex items-center gap-2">
            <StatusBadge status={c.state} className="h-5 rounded-sm" />
            {c.current_version && <span className="font-mono text-xs text-ink-500">Case v{c.current_version.version_number}</span>}
          </div>
        </div>
      )}
      <SideGroup label="Case">
        <SideLink to={`${base}/overview`} icon={LayoutGrid} label="Overview" />
      </SideGroup>
      <SideGroup label="Review">
        <SideLink to={`${base}/review`} icon={Columns3} label="Review workspace" count={attention || undefined} />
        <SideLink to={`${base}/metrics`} icon={Calculator} label="Metrics" />
        <SideLink to={`${base}/policy`} icon={ShieldCheck} label="Policy checks" />
        <SideLink to={`${base}/exceptions`} icon={TriangleAlert} label="Exceptions" count={c?.exception_counts.open || undefined}
          alert={!!c?.exception_counts.open_blocking} />
      </SideGroup>
      <SideGroup label="Deliver">
        <SideLink to={`${base}/ic-note`} icon={SquarePen} label="IC Note"
          count={sections?.length ? `${sections.filter((s) => s.reviewer_status === "Approved").length}/${sections.length}` : undefined} />
        <SideLink to={`${base}/outputs`} icon={Package} label="Outputs" />
        <SideLink to={`${base}/audit`} icon={History} label="Audit trail" />
      </SideGroup>
    </>
  );
}

function CaseLayout() {
  const { caseId = "" } = useParams();
  const { data: c } = useCase(caseId);
  const screen = useLocation().pathname.split("/").pop() ?? "";
  return (
    <Frame
      nav={<CaseNav caseId={caseId} />}
      crumbs={[
        <Link key="cases" to="/" className="no-underline hover:underline">IPO cases</Link>,
        <Link key="case" to={`/cases/${caseId}/overview`} className="no-underline hover:underline">{c?.issuer_name ?? "Case"}</Link>,
        SCREEN[screen] ?? "",
      ]}>
      <CaseHeader caseId={caseId} />
      <main className="w-full max-w-[1500px] flex-1 px-5 py-7 md:px-8"><Outlet /></main>
    </Frame>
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

