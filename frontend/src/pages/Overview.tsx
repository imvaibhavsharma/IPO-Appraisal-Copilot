// Case overview: conclusion, pipeline stages and run, exception counts, documents and upload.
import { type FormEvent, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/api/client";
import { useCase, useDocuments, useJob, useLocked } from "@/api/hooks";
import type { DocType, RunStage } from "@/api/types";
import { ErrorNote, inputClass, ist, PageHeader, Pending } from "@/components/common";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";

const DOC_TYPES: DocType[] = [
  "rhp", "drhp", "rhp_addendum", "anchor_filing", "price_band_ad_en", "price_band_ad_hi", "official_filing",
  "investment_policy", "exposure_summary", "approved_snapshot", "rating_rationale", "template", "previous_note",
];
const RUN_FROM: RunStage[] = ["Extraction", "Analytics", "Compliance", "Output"];
const stageTone = { done: "border-emerald-300 bg-emerald-50", running: "border-amber-300 bg-amber-50",
  failed: "border-red-300 bg-red-50", pending: "border-border bg-muted" };

function UploadForm({ caseId }: { caseId: string }) {
  const qc = useQueryClient();
  const form = useRef<HTMLFormElement>(null);
  const [docType, setDocType] = useState<DocType>("rhp");
  const upload = useMutation({
    mutationFn: (data: FormData) => api.uploadDocument(caseId, data),
    onSuccess: () => { form.current?.reset(); setDocType("rhp"); void qc.invalidateQueries({ queryKey: ["case", caseId] }); },
  });
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const retrieved = data.get("retrieved_at");
    if (retrieved) data.set("retrieved_at", new Date(String(retrieved)).toISOString());
    upload.mutate(data);
  };
  return (
    <form ref={form} onSubmit={submit} className="grid gap-2 border-t pt-4 md:grid-cols-4">
      <input className={inputClass} type="file" name="file" required aria-label="File" />
      <select className={inputClass} name="doc_type" value={docType} onChange={(e) => setDocType(e.target.value as DocType)} aria-label="Document type">
        {DOC_TYPES.map((t) => <option key={t}>{t}</option>)}
      </select>
      <input className={inputClass} name="source_owner" placeholder="Source owner" required />
      <select className={inputClass} name="confidentiality" defaultValue="Confidential" aria-label="Confidentiality">
        <option>Public</option><option>Internal</option><option>Confidential</option>
      </select>
      {docType === "approved_snapshot" && (
        <label className="text-xs md:col-span-2">Captured at<input className={inputClass} type="datetime-local" name="retrieved_at" required /></label>
      )}
      <div className="space-y-2 md:col-span-4">
        <Button size="sm" type="submit" disabled={upload.isPending}>{upload.isPending ? "Uploading…" : "Upload document"}</Button>
        {upload.data?.duplicate && <p className="text-xs">That file is already on this case.</p>}
        <ErrorNote error={upload.error} />
      </div>
    </form>
  );
}

export default function Overview() {
  const { caseId = "" } = useParams();
  const q = useCase(caseId);
  const docs = useDocuments(caseId);
  const [from, setFrom] = useState<RunStage>("Extraction");
  const run = useJob(caseId, (stage) => api.runCase(caseId, stage));
  const locked = useLocked(caseId);
  const c = q.data;
  if (!c) return <Pending q={q} />;
  return (
    <div className="space-y-6">
      <PageHeader title={c.issuer_name}
        sub={`${c.ipo_type} · ${c.issue_type?.toUpperCase() ?? "—"} · price band ${c.price_band.display ?? "—"} · as of ${ist(c.appraisal_as_of)} IST`}>
        <StatusBadge status={c.state} />
      </PageHeader>

      <Card className="border-brand-accent/40">
        <CardHeader><CardTitle>Eligibility (never a recommendation)</CardTitle></CardHeader>
        <CardContent className="space-y-1">
          <p className="font-heading text-xl">{c.conclusion.text}</p>
          <ul className="list-disc pl-5 text-sm text-muted-foreground">{c.conclusion.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>Pipeline</CardTitle></CardHeader>
        <CardContent className="space-y-3 text-sm">
          <ol className="flex flex-wrap gap-2">
            {c.stages.map((s) => (
              <li key={s.name} className={cn("rounded-md border px-3 py-2", stageTone[s.status])}>
                <div className="font-medium">{s.name}</div>
                <div className="text-xs text-muted-foreground">{s.status}</div>
              </li>
            ))}
          </ol>
          <div className="flex flex-wrap items-center gap-2">
            <span>Run from</span>
            <select className={cn(inputClass, "w-40")} value={from} onChange={(e) => setFrom(e.target.value as RunStage)}>
              {RUN_FROM.map((s) => <option key={s}>{s}</option>)}
            </select>
            <Button size="sm" disabled={locked || run.running} onClick={() => run.begin.mutate(from)}>{run.running ? "Running…" : "Run"}</Button>
            {run.job && <span role="status" className="text-muted-foreground">{run.job.status}{run.job.stage ? `: ${run.job.stage}` : ""}</span>}
          </div>
          {run.job?.error && <ErrorNote error={new Error(run.job.error)} />}
          <ErrorNote error={run.error} />
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>Open exceptions ({c.exception_counts.open_blocking} blocking)</CardTitle></CardHeader>
        <CardContent className="flex flex-wrap items-center gap-2 text-sm">
          {Object.entries(c.exception_counts.by_severity).map(([sev, n]) => <StatusBadge key={sev} status={sev} label={`${sev}: ${n}`} />)}
          <Link className="underline" to={`/cases/${caseId}/exceptions`}>Open the exception report</Link>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>Documents</CardTitle></CardHeader>
        <CardContent className="space-y-2 text-sm">
          {docs.error ? <ErrorNote error={docs.error} /> : docs.data?.items.map((d) => (
            <div key={d.document_id} className="flex flex-wrap items-center justify-between gap-2">
              <span>{d.file_name} <span className="text-muted-foreground">({d.doc_type}, {d.confidentiality})</span></span>
              <span className="flex gap-2">
                {d.snapshot?.stale && <StatusBadge status="Stale" />}
                {d.snapshot?.post_decision && <StatusBadge status="Post-decision" />}
                <SimulatedBadge show={d.simulated} />
              </span>
            </div>
          ))}
          {docs.data?.items.length === 0 && <p className="text-muted-foreground">No documents yet. Upload the RHP and the other IPO documents, then Run from Extraction.</p>}
          {!locked && <UploadForm caseId={caseId} />}
        </CardContent>
      </Card>
    </div>
  );
}
