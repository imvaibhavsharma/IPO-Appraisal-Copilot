// Case overview: stages, exception counts, conclusion banner, documents.
// Status: starter (data wired; design to do). See docs/file-ownership.md
import { useParams } from "react-router-dom";

import { useCase, useDocuments } from "@/api/hooks";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export default function Overview() {
  const { caseId = "" } = useParams();
  const { data: c, isLoading } = useCase(caseId);
  const { data: docs } = useDocuments(caseId);
  if (isLoading || !c) return <p>Loading…</p>;
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-3xl font-semibold">{c.issuer_name}</h1>
        <p className="text-muted-foreground">
          {c.ipo_type} · {c.issue_type?.toUpperCase()} · price band {c.price_band.display} · state {c.state}
        </p>
      </div>
      <Card className="border-brand-accent/40">
        <CardHeader><CardTitle>Eligibility (never a recommendation)</CardTitle></CardHeader>
        <CardContent className="space-y-1">
          <p className="text-xl font-heading">{c.conclusion.text}</p>
          <ul className="list-disc pl-5 text-sm text-muted-foreground">{c.conclusion.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
        </CardContent>
      </Card>
      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Stages</CardTitle></CardHeader>
          <CardContent className="space-y-1 text-sm">
            {c.stages.map((s) => <div key={s.name} className="flex justify-between"><span>{s.name}</span><span className="text-muted-foreground">{s.status}</span></div>)}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Open exceptions ({c.exception_counts.open_blocking} blocking)</CardTitle></CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            {Object.entries(c.exception_counts.by_severity).map(([sev, n]) => <StatusBadge key={sev} status={sev} label={`${sev}: ${n}`} />)}
          </CardContent>
        </Card>
      </div>
      <Card>
        <CardHeader><CardTitle>Documents</CardTitle></CardHeader>
        <CardContent className="space-y-1 text-sm">
          {docs?.items.map((d) => (
            <div key={d.document_id} className="flex items-center justify-between gap-2">
              <span>{d.file_name} <span className="text-muted-foreground">({d.doc_type}, {d.confidentiality})</span></span>
              <span className="flex gap-2">{d.snapshot?.stale && <StatusBadge status="Stale" />}<SimulatedBadge show={d.simulated} /></span>
            </div>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}
