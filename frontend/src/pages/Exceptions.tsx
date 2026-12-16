// Exception report grouped by severity; resolve or accept as risk with a reason.
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { useExceptions, useLocked, useResolveException } from "@/api/hooks";
import type { Citation, ExceptionRecord, Severity } from "@/api/types";
import { ActionDialog, inputClass, ist, pageName, PageHeader, Pending, SourceDialog } from "@/components/common";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { cn } from "@/lib/utils";

const SEVERITIES: Severity[] = ["Critical", "High", "Medium", "Low"];
const EDGE: Record<Severity, string> = {
  Critical: "border-l-red-500", High: "border-l-orange-500", Medium: "border-l-amber-400", Low: "border-l-slate-300",
};

export default function Exceptions() {
  const { caseId = "" } = useParams();
  const [show, setShow] = useState<"Open" | "All">("Open");
  const [source, setSource] = useState<Citation | null>(null);
  const [action, setAction] = useState<{ record: ExceptionRecord; kind: "resolve" | "accept_as_risk"; computed?: boolean } | null>(null);
  const q = useExceptions(caseId);
  const locked = useLocked(caseId);
  const resolve = useResolveException(caseId);
  if (!q.data) return <Pending q={q} />;
  const items = q.data.items.filter((e) => show === "All" || e.status === "Open");

  return (
    <div className="space-y-4">
      <PageHeader title="Exceptions" sub={`${q.data.counts.open} open · ${q.data.counts.open_blocking} blocking approval. Anything the system could not settle on its own is listed here for a person to decide, with a reason.`}>
        <select className={cn(inputClass, "w-40")} value={show} onChange={(e) => setShow(e.target.value as "Open" | "All")}>
          <option value="Open">Open only</option>
          <option value="All">All</option>
        </select>
      </PageHeader>
      {items.length === 0 && <p className="text-sm text-muted-foreground">No exceptions to show.</p>}
      {SEVERITIES.filter((s) => items.some((e) => e.severity === s)).map((severity) => (
        <section key={severity} className="space-y-2">
          <h3 className="pt-2 text-sm font-semibold tracking-wide text-muted-foreground uppercase">{severity} · {items.filter((e) => e.severity === severity).length}</h3>
          {items.filter((e) => e.severity === severity).map((e) => (
            <Card key={e.exception_id} className={cn("border-l-4 py-4", EDGE[e.severity], e.status !== "Open" && "opacity-75")}>
              <CardContent className="space-y-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge status={e.severity} /><span className="font-medium">{e.type}</span>
                  <span className="text-muted-foreground">· {e.status}{e.blocking ? " · blocks approval" : ""}</span>
                </div>
                <p>{e.description}</p>
                {e.rationale && (
                  <p className="text-muted-foreground">Resolution: {e.rationale} ({e.resolved_by}{e.resolved_at ? `, ${ist(e.resolved_at)}` : ""})</p>
                )}
                <div className="flex flex-wrap items-center gap-2">
                  {e.linked_records.map((l) => l.record_type === "field"
                    ? <Link key={l.record_id} className="text-xs underline" to={`/cases/${caseId}/review?field=${l.record_id}`}>Open {l.label}</Link>
                    : <span key={l.record_id} className="text-xs text-muted-foreground">{l.label}</span>)}
                  {e.source && <Button size="xs" variant="outline" onClick={() => setSource(e.source)}>Source {pageName(e.source)}</Button>}
                  {e.status === "Open" && !locked && (e.type === "Conflicting value"
                    ? (e.linked_records.length > 0 && e.linked_records.every((l) => l.record_type === "metric")
                      ? <Button size="xs" onClick={() => setAction({ record: e, kind: "resolve", computed: true })}>Use the computed value</Button>
                      : <span className="text-xs text-muted-foreground">Resolve by choosing a reading in the review workspace.</span>)
                    : <>
                        <Button size="xs" onClick={() => setAction({ record: e, kind: "resolve" })}>Resolve</Button>
                        <Button size="xs" variant="outline" onClick={() => setAction({ record: e, kind: "accept_as_risk" })}>Accept as risk</Button>
                      </>)}
                </div>
              </CardContent>
            </Card>
          ))}
        </section>
      ))}
      <SourceDialog citation={source} onClose={() => setSource(null)} />
      {action && (
        <ActionDialog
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
