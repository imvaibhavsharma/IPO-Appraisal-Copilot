// Generate and download the IPO Working, IC Note and other outputs.
import { useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation } from "@tanstack/react-query";
import { Check, Copy, Download, LoaderCircle, RefreshCw } from "lucide-react";

import { api, downloadFile } from "@/api/client";
import { useCase, useJob, useLocked, useOutputs } from "@/api/hooks";
import type { Output } from "@/api/types";
import { Banner, ErrorNote, istShort, PageHeader, Pending, SectionCard } from "@/components/common";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

const TILE: Record<string, string> = { xlsx: "bg-[#1e7b4f]", docx: "bg-cobalt-600", pdf: "bg-fail", csv: "bg-ink-700" };
const WHAT: Record<string, string> = {
  "IPO Working.xlsx": "Every metric as a live Excel formula",
  "IC Note.docx": "Editable Word version for the committee",
  "IC Note.pdf": "Watermarked DRAFT until approved",
  "Exception Report.xlsx": "Every exception with its reason",
  "Exception Report.pdf": "Printable summary for sign-off",
  "Audit Trail.xlsx": "Every event, hash-chained",
  "Audit Trail.csv": "Every event, hash-chained",
};

function CopyHash({ hash }: { hash: string }) {
  const [done, setDone] = useState(false);
  return (
    <button type="button" className="inline-flex items-center gap-1 text-[13px] text-ink-600 hover:text-ink-950"
      onClick={() => { void navigator.clipboard?.writeText(hash); setDone(true); setTimeout(() => setDone(false), 1500); }}>
      {done ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}{done ? "Copied" : "Copy"}
    </button>
  );
}

export default function Outputs() {
  const { caseId = "" } = useParams();
  const q = useOutputs(caseId);
  const c = useCase(caseId).data;
  const locked = useLocked(caseId);
  const generate = useJob(caseId, () => api.generateOutputs(caseId));
  const download = useMutation({
    mutationFn: (o: Output) => downloadFile(o.download_url, `v${o.case_version}-${o.kind.replaceAll(" ", "_")}.${o.format}`),
  });
  if (!q.data) return <Pending q={q} />;
  const items = q.data.items;
  const first = items[0];
  const simulated = (c?.simulated_inputs.length ?? 0) > 0;
  return (
    <div className="space-y-5">
      <PageHeader title="Outputs" sub="Built from one frozen case version. They stay drafts until blocking exceptions are cleared and every section is approved.">
        <Button disabled={locked || generate.running} onClick={() => generate.begin.mutate("Output")}>
          {generate.running ? <LoaderCircle className="animate-spin" /> : <RefreshCw />}{generate.running ? "Generating…" : "Generate outputs"}
        </Button>
      </PageHeader>
      <ErrorNote error={generate.error ?? download.error} />
      {generate.job?.error && <ErrorNote error={new Error(generate.job.error)} />}

      {first && (
        <div className="grid overflow-hidden rounded-lg border bg-card shadow-sm md:grid-cols-[1fr_1.6fr_1fr]">
          <div className="px-5 py-4">
            <div className="label-caps">Frozen version</div>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <span className="font-heading text-[26px]">Case v{first.case_version}</span>
              <StatusBadge status={first.status} className="rounded-sm" />
              <SimulatedBadge show={simulated} />
            </div>
          </div>
          <div className="border-t px-5 py-4 md:border-t-0 md:border-l">
            <div className="label-caps">Manifest hash</div>
            <div className="mt-1.5 flex items-center gap-3">
              <span className="font-mono text-[13px]" title={first.manifest_hash}>{first.manifest_hash.slice(0, 16)}…</span>
              <CopyHash hash={first.manifest_hash} />
            </div>
            <div className="mt-1 text-[13px] text-ink-500">Same inputs and rules always give the same hash.</div>
          </div>
          <div className="border-t px-5 py-4 md:border-t-0 md:border-l">
            <div className="label-caps">Generated</div>
            <div className="mt-1.5 text-[15px] font-semibold">{istShort(first.generated_at)} IST</div>
          </div>
        </div>
      )}

      {q.data.notes?.map((n) => (
        <Banner key={n} tone={n.startsWith("Export blocked") ? "error" : "info"}>{n}</Banner>
      ))}

      <SectionCard title="Files" count={items.length}>
        {items.length === 0 ? <p className="px-5 py-8 text-center text-[13.5px] text-ink-500">No outputs generated yet. Generate outputs builds them from the current case version.</p> : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>Output</TableHead><TableHead>Version</TableHead><TableHead>Status</TableHead><TableHead>Label</TableHead><TableHead>Generated (IST)</TableHead><TableHead />
            </TableRow></TableHeader>
            <TableBody>
              {items.map((o) => (
                <TableRow key={o.output_id} className="h-[62px]">
                  <TableCell>
                    <span className="flex items-center gap-3">
                      <span className={cn("grid size-9 shrink-0 place-items-center rounded-md font-mono text-[10px] font-semibold text-white uppercase", TILE[o.format] ?? "bg-ink-700")}>{o.format}</span>
                      <span>
                        <span className="block text-[14.5px] font-semibold">{o.kind}</span>
                        <span className="block text-[13px] text-ink-500">{WHAT[`${o.kind}.${o.format}`] ?? `.${o.format}`}</span>
                      </span>
                    </span>
                  </TableCell>
                  <TableCell>v{o.case_version}</TableCell>
                  <TableCell><StatusBadge status={o.status} className="rounded-sm" /></TableCell>
                  <TableCell className="whitespace-normal">{o.label}</TableCell>
                  <TableCell className="text-ink-600">{istShort(o.generated_at)}</TableCell>
                  <TableCell className="text-right"><Button size="sm" variant="outline" onClick={() => download.mutate(o)}><Download />Download</Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {first && items.every((o) => o.manifest_hash === first.manifest_hash) && (
          <p className="border-t px-5 py-3 text-xs text-ink-500">
            All {items.length} files share manifest <span className="font-mono">{first.manifest_hash.slice(0, 10)}…</span>, so they describe the same frozen version.
          </p>
        )}
      </SectionCard>
    </div>
  );
}
