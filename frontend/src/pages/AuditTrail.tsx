// Audit events with hash-chain verification, record-type filter, before/after, paging and CSV export.
import { useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation } from "@tanstack/react-query";

import { api } from "@/api/client";
import { useAuditEvents, useAuditVerify } from "@/api/hooks";
import { ErrorNote, inputClass, ist, PageHeader, Pending } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

const RECORD_TYPES = ["case", "case_version", "compliance_test", "document", "exception", "field", "ic_note_section", "output", "snapshot"];

export default function AuditTrail() {
  const { caseId = "" } = useParams();
  const [type, setType] = useState("");
  const q = useAuditEvents(caseId, type);
  const verify = useAuditVerify(caseId);
  const exportCsv = useMutation({ mutationFn: () => api.exportAudit(caseId) });
  if (!q.data) return <Pending q={q} />;
  const events = q.data.pages.flatMap((p) => p.items);
  const v = verify.data;
  return (
    <div className="space-y-4">
      <PageHeader title="Audit trail" sub={v && (
        <span className={v.ok ? "text-emerald-700" : "text-red-700"}>
          {v.ok ? `Hash chain verified (${v.events_checked} events)` : `Chain broken at event ${v.first_bad_seq}`}
        </span>)}>
        <select className={cn(inputClass, "w-48")} value={type} onChange={(e) => setType(e.target.value)} aria-label="Record type">
          <option value="">All record types</option>
          {RECORD_TYPES.map((t) => <option key={t}>{t}</option>)}
        </select>
        <Button variant="outline" disabled={exportCsv.isPending} onClick={() => exportCsv.mutate()}>Export CSV</Button>
      </PageHeader>
      <ErrorNote error={exportCsv.error} />
      <Table>
        <TableHeader><TableRow>
          <TableHead>#</TableHead><TableHead>Time (IST)</TableHead><TableHead>Actor</TableHead><TableHead>Action</TableHead><TableHead>Reason and change</TableHead><TableHead>Hash</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {events.map((e) => (
            <TableRow key={e.event_id}>
              <TableCell className="align-top">{e.seq}</TableCell>
              <TableCell className="align-top">{ist(e.timestamp)}</TableCell>
              <TableCell className="align-top">{e.actor}</TableCell>
              <TableCell className="align-top">{e.action}</TableCell>
              <TableCell className="max-w-md whitespace-normal align-top text-xs">
                {e.reason}
                {(e.before != null || e.after != null) && (
                  <details>
                    <summary className="cursor-pointer text-muted-foreground">Before and after</summary>
                    <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-all">{JSON.stringify({ before: e.before, after: e.after }, null, 2)}</pre>
                  </details>
                )}
              </TableCell>
              <TableCell className="align-top font-mono text-xs" title={e.hash}>{e.hash.slice(0, 10)}…</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {q.hasNextPage && (
        <Button variant="outline" disabled={q.isFetchingNextPage} onClick={() => q.fetchNextPage()}>Load more</Button>
      )}
    </div>
  );
}
