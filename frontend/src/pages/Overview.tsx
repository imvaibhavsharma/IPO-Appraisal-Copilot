// Case overview: conclusion, what blocks approval, pipeline stages and run, exception counts, documents and upload.
import { type FormEvent, type ReactNode, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Check, Columns3, Download, FileText, LoaderCircle, Play, RotateCw, Sheet, Upload, UserRoundCheck, X } from "lucide-react";

import { api } from "@/api/client";
import { useCase, useDocuments, useExceptions, useJob, useLocked, useResolveException } from "@/api/hooks";
import type { Case, Citation, ConclusionText, DocType, ExceptionRecord, RunStage, Severity } from "@/api/types";
import {
  ActionDialog, Banner, BlocksChip, CitationChip, DOC_TYPE_LABEL, ErrorNote, inputClass, istShort, PageHeader, Pending,
  ScopeNote, SectionCard, SourceDialog, Tag,
} from "@/components/common";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { SEVERITY_BG, SEVERITY_TEXT, SeverityMark, StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

const DOC_TYPES = Object.keys(DOC_TYPE_LABEL) as DocType[];
const RUN_FROM: RunStage[] = ["Extraction", "Analytics", "Compliance", "Output"];
const SEVERITIES: Severity[] = ["Critical", "High", "Medium", "Low"];
const CONCLUSION_TONE: Record<ConclusionText, { rule: string; text: string }> = {
  "Manual review required": { rule: "border-t-manual", text: "text-manual" },
  "Eligible subject to conditions": { rule: "border-t-pass", text: "text-pass" },
  "Eligible only under approved deviation": { rule: "border-t-conditional", text: "text-conditional" },
  "Not eligible under policy": { rule: "border-t-fail", text: "text-fail" },
};

function Labelled({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return (
    <label className={cn("block space-y-1.5", className)}>
      <span className="text-[13px] font-semibold">{label}</span>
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
    <form ref={form} onSubmit={submit} className="m-5 space-y-4 rounded-lg border border-dashed border-ink-300 bg-ink-50 p-5">
      <div className="flex items-start gap-4">
        <span className="grid size-10 shrink-0 place-items-center rounded-md border bg-card shadow-xs"><Upload className="size-4" /></span>
        <div>
          <p className="text-[14.5px] font-semibold">Add a document to this case</p>
          <p className="text-[13px] text-ink-600">Set the document type, source owner and confidentiality before it uploads. Internal and Confidential files are read only by a model inside the bank.</p>
        </div>
      </div>
      <div className="grid gap-3 md:grid-cols-4">
        <Labelled label="File"><input className={cn(inputClass, "py-1 file:mr-3 file:h-6 file:rounded file:border-0 file:bg-ink-100 file:px-2 file:text-xs")} type="file" name="file" required aria-label="File" /></Labelled>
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
        <Button type="submit" disabled={upload.isPending}><Upload />{upload.isPending ? "Uploading…" : "Upload document"}</Button>
        {upload.data?.duplicate && <span className="text-[13px] text-ink-600">That file is already on this case.</span>}
      </div>
      <ErrorNote error={upload.error} />
    </form>
  );
}

function StepIcon({ status, review }: { status: Case["stages"][number]["status"]; review: boolean }) {
  if (review && status === "running") return <UserRoundCheck className="size-4 text-cobalt-600" />;
  if (status === "done") return <span className="grid size-4 place-items-center rounded-full bg-ink-950 text-white"><Check className="size-2.5" strokeWidth={3} /></span>;
  if (status === "failed") return <span className="grid size-4 place-items-center rounded-full bg-fail text-white"><X className="size-2.5" strokeWidth={3} /></span>;
  if (status === "running") return <LoaderCircle className="size-4 animate-spin text-cobalt-600" />;
  return <span className="size-4 rounded-full border-[1.5px] border-ink-300" />;
}

function Pipeline({ c }: { c: Case }) {
  return (
    <ol className="grid gap-2 sm:grid-cols-4 lg:grid-cols-7">
      {c.stages.map((s, i) => {
        const review = s.name === "Review";
        const active = s.status === "running";
        const note = review && active ? "With reviewers"
          : s.status === "pending" ? "Not run" : `${s.status[0].toUpperCase()}${s.status.slice(1)}${s.finished_at ? ` · ${istShort(s.finished_at).split(",")[0].replace(/ \d{4}$/, "")}` : ""}`;
        return (
          <li key={s.name} title={s.note} className={cn("rounded-md border bg-card px-3 py-2.5",
            active && "border-cobalt-300 bg-cobalt-50 shadow-[0_0_0_1px_var(--color-cobalt-200)]",
            s.status === "failed" && "border-[#e7a9ad] bg-[#fdf2f2]",
            s.status === "pending" && "border-dashed bg-ink-50 text-ink-500")}>
            <div className={cn("flex items-center gap-2 text-xs text-ink-500", active && "text-cobalt-600", s.status === "failed" && "text-fail")}>
              <StepIcon status={s.status} review={review} />Step {i + 1}
            </div>
            <div className={cn("mt-1.5 text-[14px] font-semibold", s.status === "pending" && "font-medium text-ink-500")}>{s.name}</div>
            <div className={cn("text-[13px] text-ink-500", active && "text-cobalt-600", s.status === "failed" && "text-fail")}>{note}</div>
          </li>
        );
      })}
    </ol>
  );
}

/** Open blocking exceptions, most severe first, with the same actions as the exception report. */
function Blocking({ caseId, locked }: { caseId: string; locked: boolean }) {
  const q = useExceptions(caseId);
  const resolve = useResolveException(caseId);
  const [action, setAction] = useState<{ record: ExceptionRecord; kind: "resolve" | "accept_as_risk" } | null>(null);
  const [source, setSource] = useState<Citation | null>(null);
  const items = (q.data?.items ?? []).filter((e) => e.status === "Open" && e.blocking)
    .sort((a, b) => SEVERITIES.indexOf(a.severity) - SEVERITIES.indexOf(b.severity));
  if (items.length === 0) return null;
  return (
    <SectionCard title="What blocks approval" count={items.length} sub="Each needs a resolution or a reasoned acceptance before the case can be approved."
      action={<Link to={`/cases/${caseId}/exceptions`} className="text-[13.5px] font-medium text-cobalt-600 no-underline hover:underline">View all {items.length}</Link>}>
      <ul className="divide-y">
        {items.slice(0, 4).map((e) => {
          const field = e.linked_records.find((l) => l.record_type === "field");
          return (
            <li key={e.exception_id} className="flex flex-wrap items-center gap-x-5 gap-y-2 px-5 py-3.5">
              <SeverityMark severity={e.severity} className="w-16" />
              <div className="min-w-0 flex-1">
                <p className="text-[14.5px] font-semibold">{e.type}{e.linked_records[0] ? ` · ${e.linked_records[0].label}` : ""}</p>
                <p className="text-[13.5px] text-ink-600">{e.description}</p>
              </div>
              <div className="flex items-center gap-2">
                {e.source && <CitationChip citation={e.source} onClick={() => setSource(e.source)} />}
                {e.type === "Conflicting value"
                  ? field && <Button asChild size="sm" variant="outline"><Link to={`/cases/${caseId}/review?field=${field.record_id}`} className="no-underline">Choose a reading</Link></Button>
                  : !locked && <>
                      <Button size="sm" variant="outline" onClick={() => setAction({ record: e, kind: "accept_as_risk" })}>Accept as risk</Button>
                      <Button size="sm" onClick={() => setAction({ record: e, kind: "resolve" })}>Resolve</Button>
                    </>}
              </div>
            </li>
          );
        })}
      </ul>
      <SourceDialog citation={source} onClose={() => setSource(null)} />
      {action && (
        <ActionDialog
          eyebrow={`${action.record.severity} · ${action.record.type}`}
          title={action.kind === "resolve" ? "Resolve exception" : "Accept as known risk"}
          description={action.record.description}
          fields={[{ name: "rationale", label: "Reason", multiline: true }]}
          submitLabel="Save" onClose={() => setAction(null)}
          onSubmit={({ rationale }) => resolve.mutateAsync({
            exceptionId: action.record.exception_id,
            body: { base_version: action.record.version, action: action.kind, rationale },
          }).catch((err) => { void q.refetch(); throw err; })}
        />
      )}
    </SectionCard>
  );
}

export default function Overview() {
  const { caseId = "" } = useParams();
  const q = useCase(caseId);
  const docs = useDocuments(caseId);
  const [from, setFrom] = useState<RunStage>("Extraction");
  const [adding, setAdding] = useState(false);
  const run = useJob(caseId, (stage) => api.runCase(caseId, stage));
  const locked = useLocked(caseId);
  const c = q.data;
  if (!c) return <Pending q={q} />;
  const done = c.stages.filter((s) => s.status === "done").length;
  const failed = c.stages.find((s) => s.status === "failed");
  const retry = failed && (RUN_FROM as string[]).includes(failed.name) ? failed.name as RunStage : null;
  const tone = CONCLUSION_TONE[c.conclusion.text];
  const counts = c.exception_counts;
  const max = Math.max(1, ...SEVERITIES.map((s) => counts.by_severity[s] ?? 0));
  const docCount = docs.data?.items.length ?? 0;

  return (
    <div className="space-y-5">
      <PageHeader title="Where this appraisal stands" sub="The eligibility conclusion, what blocks approval, the analysis steps and the source documents.">
        <Button asChild variant="outline"><Link to={`/cases/${caseId}/outputs`} className="no-underline"><Download />Outputs</Link></Button>
        <Button asChild><Link to={`/cases/${caseId}/review`} className="no-underline"><Columns3 />Open review workspace</Link></Button>
      </PageHeader>

      {failed && (
        <Banner tone="error" title={`${failed.name} stopped.`}
          action={retry && <Button variant="danger" size="sm" disabled={locked || run.running} onClick={() => run.begin.mutate(retry)}><RotateCw />Retry {retry}</Button>}>
          {failed.note ?? "The step failed."}
          <span className="mt-0.5 block text-[13px] text-ink-600">Completed steps are kept. Nothing after {failed.name} ran, so no later figures, rules or outputs changed.</span>
        </Banner>
      )}

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
        <section className={cn("rounded-lg border border-t-[3px] bg-card px-6 py-5 shadow-sm", tone.rule)}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="label-caps">Eligibility under policy</span>
            <Tag>Never a recommendation</Tag>
            <SimulatedBadge show={c.simulated_inputs.length > 0} className="ml-auto" />
          </div>
          <div className="mt-3 flex items-center gap-3">
            <span className={cn("grid size-9 shrink-0 place-items-center rounded-full border-[1.75px] border-current", tone.text)}><UserRoundCheck className="size-4" /></span>
            <p className="font-heading text-[36px] leading-[44px] text-ink-950">{c.conclusion.text}</p>
          </div>
          <p className="mt-3 text-[14.5px] leading-relaxed text-ink-700">
            The best result the system can reach on its own is <strong className="text-ink-950">Eligible subject to conditions</strong>.
            The investment recommendation is written and signed by the Investment Committee.
          </p>
          {c.conclusion.reasons.length > 0 && (
            <div className="mt-4">
              <p className="label-caps pb-1">Why</p>
              <ul className="divide-y">
                {c.conclusion.reasons.map((r) => (
                  <li key={r} className="flex items-start gap-2.5 py-2.5 text-[14px]">
                    <span className={cn("mt-1 size-3.5 shrink-0 rounded-full border-[1.75px] border-current", tone.text)} />{r}
                  </li>
                ))}
              </ul>
              <Link to={`/cases/${caseId}/policy`} className="mt-1 inline-flex items-center gap-1 text-[13.5px] font-medium text-cobalt-600 no-underline hover:underline">
                Policy checks<ArrowRight className="size-3.5" />
              </Link>
            </div>
          )}
        </section>

        <SectionCard title="Open exceptions" action={counts.open_blocking > 0 && <BlocksChip text={`${counts.open_blocking} block approval`} />}>
          <div className="px-5 py-4">
            <p className="flex items-baseline gap-2"><span className="font-heading text-[40px] leading-none">{counts.open}</span><span className="text-[13.5px] text-ink-600">open on this case</span></p>
            <ul className="mt-3 divide-y">
              {SEVERITIES.map((s) => {
                const n = counts.by_severity[s] ?? 0;
                return (
                  <li key={s}>
                    <Link to={`/cases/${caseId}/exceptions`} className="flex items-center gap-4 py-2.5 text-ink-950 no-underline hover:bg-ink-50">
                      <span className={cn("flex w-20 items-center gap-2 text-[13.5px] font-medium", SEVERITY_TEXT[s])}><span className={cn("h-3.5 w-[3px] rounded-full", SEVERITY_BG[s])} />{s}</span>
                      <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-ink-100">
                        <span className={cn("block h-full rounded-full", SEVERITY_BG[s])} style={{ width: `${(n / max) * 100}%`, minWidth: n ? 8 : 0 }} />
                      </span>
                      <span className="w-8 text-right font-semibold">{n}</span>
                    </Link>
                  </li>
                );
              })}
            </ul>
            <Link to={`/cases/${caseId}/exceptions`} className="mt-2 inline-flex items-center gap-1 text-[13.5px] font-medium text-cobalt-600 no-underline hover:underline">
              Open the exception report<ArrowRight className="size-3.5" />
            </Link>
          </div>
        </SectionCard>
      </div>

      <Blocking caseId={caseId} locked={locked} />

      <SectionCard title="Pipeline"
        sub={`${done} of ${c.stages.length} steps done${failed ? ` · failed at ${failed.name}` : ""}. A re-run makes new versions and never overwrites earlier results.`}
        action={(
          <>
            <span className="text-[13.5px] text-ink-600">Run from</span>
            <select className={cn(inputClass, "w-36")} value={from} onChange={(e) => setFrom(e.target.value as RunStage)} aria-label="Run from">
              {RUN_FROM.map((s) => <option key={s}>{s}</option>)}
            </select>
            <Button variant="outline" disabled={locked || run.running} onClick={() => run.begin.mutate(from)}>
              {run.running ? <LoaderCircle className="animate-spin" /> : <Play />}{run.running ? "Running…" : "Run"}
            </Button>
          </>
        )}>
        <div className="space-y-3 px-5 py-4">
          <Pipeline c={c} />
          {run.job && (
            <div role="status" className="rounded-md bg-ink-100 px-4 py-3 font-mono text-[12.5px] leading-relaxed">
              <div className="text-ink-950">{run.job.status}{run.job.stage ? ` · ${run.job.stage}` : ""}</div>
              {run.job.notes.slice(-6).map((n, i) => <div key={i} className="text-ink-600">{n}</div>)}
            </div>
          )}
          {run.job?.error && <ErrorNote error={new Error(run.job.error)} />}
          <ErrorNote error={run.error} />
          <p className="text-xs text-ink-500">A full run on an RHP takes about 5 to 9 minutes. Each step's results are kept.</p>
        </div>
      </SectionCard>

      <SectionCard title="Documents" count={docCount} sub="Every file is fingerprinted when added. Figures cite these files page by page."
        action={!locked && <Button size="sm" variant="outline" onClick={() => setAdding(!adding)}><Upload />{adding ? "Close" : "Add a document"}</Button>}>
        {docs.error ? <div className="p-5"><ErrorNote error={docs.error} /></div> : docs.data && docCount > 0 ? (
          <Table>
            <TableHeader><TableRow>
              <TableHead>File</TableHead><TableHead>Type</TableHead><TableHead className="text-right">Pages</TableHead><TableHead>Access</TableHead><TableHead>Added (IST)</TableHead><TableHead />
            </TableRow></TableHeader>
            <TableBody>
              {docs.data.items.map((d) => {
                const Icon = d.file_name.toLowerCase().endsWith(".pdf") ? FileText : Sheet;
                return (
                  <TableRow key={d.document_id}>
                    <TableCell><span className="flex items-center gap-2.5 font-semibold"><Icon className="size-4 text-ink-600" />{d.file_name}</span></TableCell>
                    <TableCell>
                      {DOC_TYPE_LABEL[d.doc_type] ?? d.doc_type}
                      {d.ocr_page_indexes.length > 0 && <span className="text-[13px] text-ink-500"> · OCR</span>}
                    </TableCell>
                    <TableCell className="text-right">{d.page_count ?? <span className="text-ink-400">—</span>}</TableCell>
                    <TableCell><StatusBadge status={d.confidentiality} /></TableCell>
                    <TableCell className="text-ink-600">{istShort(d.ingested_at)}</TableCell>
                    <TableCell>
                      <span className="flex justify-end gap-2">
                        {d.snapshot?.stale && <StatusBadge status="Stale" />}
                        {d.snapshot?.post_decision && <StatusBadge status="Post-decision" />}
                        <SimulatedBadge show={d.simulated} />
                      </span>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        ) : docs.data ? (
          <div className="space-y-3 p-5">
            <p className="text-[13.5px] text-ink-600">No documents yet. Upload the RHP and the other IPO documents, then Run from Extraction.</p>
            <ScopeNote />
          </div>
        ) : null}
        {!locked && (adding || docCount === 0) && <UploadForm caseId={caseId} />}
      </SectionCard>
    </div>
  );
}
