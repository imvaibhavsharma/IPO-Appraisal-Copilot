// Generate and download the IPO Working, IC Note and other outputs.
import { Info } from "lucide-react";
import { useParams } from "react-router-dom";
import { useMutation } from "@tanstack/react-query";

import { api, downloadFile } from "@/api/client";
import { useJob, useLocked, useOutputs } from "@/api/hooks";
import type { Output } from "@/api/types";
import { ErrorNote, ist, PageHeader, Pending } from "@/components/common";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

export default function Outputs() {
  const { caseId = "" } = useParams();
  const q = useOutputs(caseId);
  const locked = useLocked(caseId);
  const generate = useJob(caseId, () => api.generateOutputs(caseId));
  const download = useMutation({
    mutationFn: (o: Output) => downloadFile(o.download_url, `v${o.case_version}-${o.kind.replaceAll(" ", "_")}.${o.format}`),
  });
  if (!q.data) return <Pending q={q} />;
  return (
    <div className="space-y-4">
      <PageHeader title="Outputs" sub="Built from one frozen case version. Drafts until blocking exceptions are cleared and sections approved.">
        <Button disabled={locked || generate.running} onClick={() => generate.begin.mutate("Output")}>{generate.running ? "Generating…" : "Generate outputs"}</Button>
      </PageHeader>
      <ErrorNote error={generate.error ?? download.error} />
      {generate.job?.error && <ErrorNote error={new Error(generate.job.error)} />}
      {q.data.notes?.map((n) => (
        <p key={n} className={n.startsWith("Export blocked")
          ? "flex items-start gap-2 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800"
          : "flex items-start gap-2 rounded-md border bg-card px-3 py-2 text-sm"}>
          <Info className="mt-0.5 size-4 shrink-0 text-muted-foreground" />{n}
        </p>
      ))}
      <Table>
        <TableHeader><TableRow>
          <TableHead>Output</TableHead><TableHead>Version</TableHead><TableHead>Status</TableHead><TableHead>Label</TableHead><TableHead>Generated (IST)</TableHead><TableHead>Manifest</TableHead><TableHead />
        </TableRow></TableHeader>
        <TableBody>
          {q.data.items.map((o) => (
            <TableRow key={o.output_id}>
              <TableCell className="font-medium">{o.kind} (.{o.format})</TableCell>
              <TableCell>v{o.case_version}</TableCell>
              <TableCell><StatusBadge status={o.status} /></TableCell>
              <TableCell>{o.label}</TableCell>
              <TableCell>{ist(o.generated_at)}</TableCell>
              <TableCell className="font-mono text-xs" title={o.manifest_hash}>{o.manifest_hash.slice(0, 10)}…</TableCell>
              <TableCell><Button size="sm" variant="outline" onClick={() => download.mutate(o)}>Download</Button></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {q.data.items.length === 0 && <p className="text-sm text-muted-foreground">No outputs generated yet.</p>}
    </div>
  );
}
