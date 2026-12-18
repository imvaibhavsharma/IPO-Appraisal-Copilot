// Case overview: conclusion, pipeline stages and run, exception counts, documents and upload.
import { type FormEvent, type ReactNode, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Circle, CircleCheck, CircleX, ClipboardCheck, FileText, LoaderCircle, Upload } from "lucide-react";

import { api } from "@/api/client";
import { useCase, useDocuments, useJob, useLocked } from "@/api/hooks";
import type { Case, DocType, RunStage, Severity } from "@/api/types";
import { DOC_TYPE_LABEL, ErrorNote, inputClass, ist, PageHeader, Pending, ScopeNote } from "@/components/common";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

const DOC_TYPES = Object.keys(DOC_TYPE_LABEL) as DocType[];
const RUN_FROM: RunStage[] = ["Extraction", "Analytics", "Compliance", "Output"];
const SEVERITY_TONE: Record<Severity, string> = {
  Critical: "border-l-red-500", High: "border-l-orange-500", Medium: "border-l-amber-400", Low: "border-l-slate-300",
};

function Labelled({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return (
    <label className={cn("space-y-1", className)}>
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      {children}
    </label>
  );
}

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
    <form ref={form} onSubmit={submit} className="space-y-3 rounded-lg border border-dashed bg-muted/40 p-4">
      <p className="flex items-center gap-2 text-sm font-medium"><Upload className="size-4" />Add a document</p>
      <div className="grid gap-3 md:grid-cols-4">
        <Labelled label="File"><input className={inputClass} type="file" name="file" required aria-label="File" /></Labelled>
        <Labelled label="Document type">
          <select className={inputClass} name="doc_type" value={docType} onChange={(e) => setDocType(e.target.value as DocType)} aria-label="Document type">
            {DOC_TYPES.map((t) => <option key={t} value={t}>{DOC_TYPE_LABEL[t]}</option>)}
          </select>
        </Labelled>
        <Labelled label="Source owner"><input className={inputClass} name="source_owner" placeholder="For example SEBI filing, Treasury" required /></Labelled>
        <Labelled label="Confidentiality">
          <select className={inputClass} name="confidentiality" defaultValue="Confidential" aria-label="Confidentiality">
            <option>Public</option><option>Internal</option><option>Confidential</option>
          </select>
        </Labelled>
        {docType === "approved_snapshot" && (
          <Labelled label="Captured at" className="md:col-span-2"><input className={inputClass} type="datetime-local" name="retrieved_at" required /></Labelled>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button size="sm" type="submit" disabled={upload.isPending}>{upload.isPending ? "Uploading…" : "Upload document"}</Button>
        <span className="text-xs text-muted-foreground">Confidentiality decides which AI model may read the file: Internal and Confidential files reach only a model inside the bank.</span>
      </div>
      {upload.data?.duplicate && <p className="text-xs">That file is already on this case.</p>}
      <ErrorNote error={upload.error} />
    </form>
  );
}

const STAGE_ICON = {
  done: <CircleCheck className="size-5 text-emerald-600" />,
  running: <LoaderCircle className="size-5 animate-spin text-amber-600" />,
  failed: <CircleX className="size-5 text-red-600" />,
  pending: <Circle className="size-5 text-slate-300" />,
};

function Pipeline({ c }: { c: Case }) {
  return (
    <ol className="grid gap-2 sm:grid-cols-4 lg:grid-cols-7">
      {c.stages.map((s, i) => (
        <li key={s.name} className={cn("relative rounded-md border bg-card px-3 py-2.5",
          s.status === "running" && s.name !== "Review" && "border-amber-300 bg-amber-50", s.name === "Review" && s.status === "running" && "border-sky-200 bg-sky-50", s.status === "failed" && "border-red-300 bg-red-50")}>
          <div className="flex items-center gap-2">
            {s.name === "Review" && s.status === "running" ? <ClipboardCheck className="size-5 text-sky-700" /> : STAGE_ICON[s.status]}
            <span className="text-xs text-muted-foreground">Step {i + 1}</span>
          </div>
          <div className="mt-1 text-sm font-medium">{s.name}</div>
          <div className="text-xs text-muted-foreground">{s.name === "Review" && s.status === "running" ? "With reviewers" : `${s.status[0].toUpperCase()}${s.status.slice(1)}`}{s.finished_at ? ` · ${ist(s.finished_at).split(",")[0]}` : ""}</div>
        </li>
      ))}
    </ol>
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
  const done = c.stages.filter((s) => s.status === "done").length;
  return (
    <div className="space-y-6">
      <PageHeader title="Overview" sub="Where this appraisal stands: the eligibility conclusion, the analysis steps, open problems and the documents." />

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="border-t-4 border-t-brand-violet lg:col-span-2">
          <CardHeader>
            <CardTitle>Eligibility (never a recommendation)</CardTitle>
            <p className="text-xs text-muted-foreground">The best automated conclusion is "Eligible subject to conditions". The Recommendation is left to the Investment Committee.</p>
          </CardHeader>
          <CardContent className="space-y-2">
            <p className="text-2xl font-semibold text-brand-ink">{c.conclusion.text}</p>
            {c.conclusion.reasons.length > 0 && (
              <div>
                <p className="text-xs font-medium text-muted-foreground uppercase">Why</p>
                <ul className="list-disc space-y-0.5 pl-5 text-sm">{c.conclusion.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex items-center justify-between">
            <CardTitle>Open exceptions ({c.exception_counts.open_blocking} blocking)</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid grid-cols-2 gap-2">
              {(Object.entries(c.exception_counts.by_severity) as [Severity, number][]).map(([sev, n]) => (
                <Link key={sev} to={`/cases/${caseId}/exceptions`}
                  className={cn("rounded-md border border-l-4 bg-card px-3 py-2 hover:bg-muted/50", SEVERITY_TONE[sev])}>
                  <div className="text-xs text-muted-foreground">{sev}</div>
                  <div className="text-xl font-semibold">{n}</div>
                </Link>
              ))}
            </div>
            <Link className="inline-flex items-center gap-1 text-sm text-brand-violet hover:underline" to={`/cases/${caseId}/exceptions`}>
              Open the exception report<ChevronRight className="size-4" />
            </Link>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Pipeline</CardTitle>
          <p className="text-sm text-muted-foreground">{done} of {c.stages.length} steps done. Each step's results are kept; a re-run makes new versions and never overwrites.</p>
        </CardHeader>
        <CardContent className="space-y-4 text-sm">
          <Pipeline c={c} />
          <div className="flex flex-wrap items-center gap-2 border-t pt-4">
            <span>Run from</span>
            <select className={cn(inputClass, "w-40")} value={from} onChange={(e) => setFrom(e.target.value as RunStage)}>
              {RUN_FROM.map((s) => <option key={s}>{s}</option>)}
            </select>
            <Button size="sm" disabled={locked || run.running} onClick={() => run.begin.mutate(from)}>{run.running ? "Running…" : "Run"}</Button>
            {run.job && <span role="status" className="text-muted-foreground">{run.job.status}{run.job.stage ? `: ${run.job.stage}` : ""}</span>}
            <span className="text-xs text-muted-foreground">A full run on an RHP takes about 5 to 9 minutes.</span>
          </div>
          {run.job?.error && <ErrorNote error={new Error(run.job.error)} />}
          <ErrorNote error={run.error} />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Documents</CardTitle>
          <p className="text-sm text-muted-foreground">Every file is fingerprinted when it is added. Figures are cited back to these files, page by page.</p>
        </CardHeader>
        <CardContent className="space-y-4 text-sm">
          {docs.error ? <ErrorNote error={docs.error} /> : docs.data && docs.data.items.length > 0 ? (
            <Table>
              <TableHeader><TableRow>
                <TableHead>File</TableHead><TableHead>Type</TableHead><TableHead>Pages</TableHead><TableHead>Access</TableHead><TableHead>Added (IST)</TableHead><TableHead />
              </TableRow></TableHeader>
              <TableBody>
                {docs.data.items.map((d) => (
                  <TableRow key={d.document_id}>
                    <TableCell><span className="flex items-center gap-2"><FileText className="size-4 text-muted-foreground" />{d.file_name}</span></TableCell>
                    <TableCell>{DOC_TYPE_LABEL[d.doc_type] ?? d.doc_type}</TableCell>
                    <TableCell>{d.page_count ?? "—"}</TableCell>
                    <TableCell><StatusBadge status={d.confidentiality} /></TableCell>
                    <TableCell className="text-muted-foreground">{ist(d.ingested_at)}</TableCell>
                    <TableCell>
                      <span className="flex justify-end gap-2">
                        {d.snapshot?.stale && <StatusBadge status="Stale" />}
                        {d.snapshot?.post_decision && <StatusBadge status="Post-decision" />}
                        <SimulatedBadge show={d.simulated} />
                      </span>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : docs.data ? (
            <div className="space-y-3">
              <p className="text-muted-foreground">No documents yet. Upload the RHP and the other IPO documents, then Run from Extraction.</p>
              <ScopeNote />
            </div>
          ) : null}
          {!locked && <UploadForm caseId={caseId} />}
        </CardContent>
      </Card>
    </div>
  );
}
