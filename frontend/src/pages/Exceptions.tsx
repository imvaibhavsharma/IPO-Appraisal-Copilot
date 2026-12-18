// Exception report grouped by severity; resolve or accept as risk with a reason.
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Download } from "lucide-react";

import { useExceptions, useLocked, useResolveException } from "@/api/hooks";
import type { Citation, ExceptionRecord, ExceptionStatus, Severity } from "@/api/types";
import { ActionDialog, BlocksChip, CitationChip, Count, inputClass, istShort, PageHeader, Pending, Segmented, SourceDialog, Tag } from "@/components/common";
import { SEVERITY_BG, SEVERITY_TEXT, StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const SEVERITIES: Severity[] = ["Critical", "High", "Medium", "Low"];
const EDGE: Record<Severity, string> = {
  Critical: "border-l-sev-critical", High: "border-l-sev-high", Medium: "border-l-sev-medium", Low: "border-l-sev-low",
};
type Show = ExceptionStatus | "All";

export default function Exceptions() {
  const { caseId = "" } = useParams();
  const [show, setShow] = useState<Show>("Open");
  const [blockingFirst, setBlockingFirst] = useState(true);
  const [type, setType] = useState("");
  const [source, setSource] = useState<Citation | null>(null);
  const [action, setAction] = useState<{ record: ExceptionRecord; kind: "resolve" | "accept_as_risk"; computed?: boolean } | null>(null);
  const q = useExceptions(caseId);
  const locked = useLocked(caseId);
  const resolve = useResolveException(caseId);
  if (!q.data) return <Pending q={q} />;
  const all = q.data.items;
  const n = (s: ExceptionStatus) => all.filter((e) => e.status === s).length;
  const items = all.filter((e) => (show === "All" || e.status === show) && (!type || e.type === type))
    .sort((a, b) => (blockingFirst ? Number(b.blocking) - Number(a.blocking) : 0));
  const types = [...new Set(all.map((e) => e.type))].sort();

  return (
    <div className="space-y-5">
      <PageHeader title="Exceptions" sub="Anything the system could not settle on its own is listed here for a person to decide, with the reason.">
        <Button asChild variant="outline"><Link to={`/cases/${caseId}/outputs`} className="no-underline"><Download />Exception report</Link></Button>
      </PageHeader>
      <div className="flex flex-wrap items-center gap-3">
        <Segmented<Show> value={show} onChange={setShow} options={[
          { value: "Open", label: <>Open <strong>{n("Open")}</strong></> },
          { value: "Resolved", label: <>Resolved <strong>{n("Resolved")}</strong></> },
          { value: "Accepted as risk", label: <>Accepted as risk <strong>{n("Accepted as risk")}</strong></> },
          { value: "All", label: "All" },
        ]} />
        <label className="ml-auto flex items-center gap-2 text-[13.5px]">
          <input type="checkbox" className="size-4 accent-ink-950" checked={blockingFirst} onChange={(e) => setBlockingFirst(e.target.checked)} />Blocking first
        </label>
        <select aria-label="Type" className={cn(inputClass, "w-56")} value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">Type: any</option>
          {types.map((t) => <option key={t}>{t}</option>)}
        </select>
      </div>
      {items.length === 0 && <p className="rounded-lg border bg-card px-5 py-8 text-center text-[13.5px] text-ink-500 shadow-sm">No exceptions to show.</p>}
      {SEVERITIES.filter((s) => items.some((e) => e.severity === s)).map((severity) => {
        const group = items.filter((e) => e.severity === severity);
        return (
          <section key={severity} className="space-y-2.5">
            <h3 className="flex items-center gap-2 pt-1">
              <span className={cn("flex items-center gap-2 text-[14.5px] font-semibold", SEVERITY_TEXT[severity])}>
                <span className={cn("h-4 w-[3px] rounded-full", SEVERITY_BG[severity])} />{severity}
              </span>
              <Count n={group.length} />
              {group.some((e) => e.blocking && e.status === "Open") && <BlocksChip />}
            </h3>
            {group.map((e) => {
              const field = e.linked_records.find((l) => l.record_type === "field");
              return (
                <article key={e.exception_id} className={cn("rounded-lg border border-l-[3px] bg-card px-5 py-4 shadow-sm", EDGE[e.severity], e.status !== "Open" && "opacity-80")}>
                  <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
                    <div className="min-w-0 flex-1 space-y-1.5">
                      <p className="text-[15px] font-semibold">{e.type}{e.linked_records[0] ? `: ${e.linked_records[0].label}` : ""}</p>
                      <p className="text-[13.5px] text-ink-700">{e.description}</p>
                      <div className="flex flex-wrap items-center gap-2 pt-0.5">
                        <Tag className="bg-ink-50">{e.type}</Tag>
                        {e.blocking && e.status === "Open" && <Tag className="border-[#f0c4c7] text-fail">Blocks approval</Tag>}
                        {e.clear_before_final && !e.blocking && <Tag>Clear before final</Tag>}
                        {e.status !== "Open" && <StatusBadge status={e.status === "Resolved" ? "Approved" : "Draft"} label={e.status} className="rounded-sm" />}
                        {e.source && <CitationChip citation={e.source} onClick={() => setSource(e.source)} />}
                        {e.linked_records.slice(1).map((l) => <span key={l.record_id} className="text-xs text-ink-500">{l.label}</span>)}
                      </div>
                      {e.rationale && (
                        <p className="pt-1 text-[13px] text-ink-600">
                          <strong className="text-ink-950">Reason:</strong> {e.rationale} ({e.resolved_by}{e.resolved_at ? `, ${istShort(e.resolved_at)}` : ""})
                        </p>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {field && <Button asChild size="sm" variant="ghost"><Link to={`/cases/${caseId}/review?field=${field.record_id}`} className="no-underline">Open field</Link></Button>}
                      {e.status === "Open" && !locked && (e.type === "Conflicting value"
                        ? (e.linked_records.length > 0 && e.linked_records.every((l) => l.record_type === "metric")
                          ? <Button size="sm" onClick={() => setAction({ record: e, kind: "resolve", computed: true })}>Use the computed value</Button>
                          : <span className="max-w-48 text-xs text-ink-500">Resolve by choosing a reading in the review workspace.</span>)
                        : <>
                            <Button size="sm" variant="outline" onClick={() => setAction({ record: e, kind: "accept_as_risk" })}>Accept as risk</Button>
                            <Button size="sm" onClick={() => setAction({ record: e, kind: "resolve" })}>Resolve</Button>
                          </>)}
                    </div>
                  </div>
                </article>
              );
            })}
          </section>
        );
      })}
      <SourceDialog citation={source} onClose={() => setSource(null)} />
      {action && (
        <ActionDialog
          eyebrow={`${action.record.severity} · ${action.record.type}`}
          title={action.computed ? "Use the computed value (the bank's method)" : action.kind === "resolve" ? "Resolve exception" : "Accept as known risk"}
          description={action.record.description}
          fields={[{ name: "rationale", label: "Reason", multiline: true }]}
          submitLabel="Save"
          onClose={() => setAction(null)}
          onSubmit={({ rationale }) => resolve.mutateAsync({
            exceptionId: action.record.exception_id,
            body: { base_version: action.record.version, action: action.kind, rationale, ...(action.computed ? { chosen: "computed" as const } : {}) },
          }).catch((err) => { void q.refetch(); throw err; })}
        />
      )}
    </div>
  );
}
