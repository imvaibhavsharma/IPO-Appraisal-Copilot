// Audit events with hash-chain verification, record-type filter, before/after, paging and CSV export.
import { useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation } from "@tanstack/react-query";
import { Check, Download, Search, Sparkles, TriangleAlert } from "lucide-react";

import { api } from "@/api/client";
import { useAuditEvents, useAuditVerify } from "@/api/hooks";
import { ErrorNote, initials, inputClass, istShort, PageHeader, Pending } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

const RECORD_TYPES = ["case", "case_version", "compliance_test", "document", "exception", "field", "ic_note_section", "output", "snapshot"];

const show = (v: unknown) => (v == null ? "—" : typeof v === "string" ? v : JSON.stringify(v, null, 2));

export default function AuditTrail() {
  const { caseId = "" } = useParams();
  const [type, setType] = useState("");
  const [search, setSearch] = useState("");
  const q = useAuditEvents(caseId, type);
  const verify = useAuditVerify(caseId);
  const exportCsv = useMutation({ mutationFn: () => api.exportAudit(caseId) });
  if (!q.data) return <Pending q={q} />;
  const term = search.trim().toLowerCase();
  const events = q.data.pages.flatMap((p) => p.items)
    .filter((e) => !term || `${e.action} ${e.reason ?? ""} ${e.actor}`.toLowerCase().includes(term));
  const v = verify.data;
  return (
    <div className="space-y-5">
      <PageHeader title="Audit trail" sub="Every action by a person or the system, in order. Events can be added but never changed; each one carries the hash of the one before it.">
        <Button variant="outline" disabled={exportCsv.isPending} onClick={() => exportCsv.mutate()}><Download />Export CSV</Button>
      </PageHeader>
      <ErrorNote error={exportCsv.error} />
      <div className="flex flex-wrap items-center gap-3">
        {v && (
          <span className={cn("inline-flex h-[38px] items-center gap-2 rounded-lg border px-3.5 text-[13.5px]",
            v.ok ? "border-[#bfe0cd] bg-[#eff8f3] text-ink-700" : "border-[#f0c4c7] bg-[#fdf2f2] text-fail")}>
            {v.ok ? <Check className="size-4 text-pass" /> : <TriangleAlert className="size-4" />}
            {v.ok ? <><strong className="text-pass">Hash chain verified</strong> · {v.events_checked} events</> : <strong>Chain broken at event {v.first_bad_seq}</strong>}
          </span>
        )}
        <div className="relative ml-auto w-64">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-400" />
          <input className={cn(inputClass, "pl-9")} placeholder="Search actions or reasons" value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
        <select className={cn(inputClass, "w-52")} value={type} onChange={(e) => setType(e.target.value)} aria-label="Record type">
          <option value="">All record types</option>
          {RECORD_TYPES.map((t) => <option key={t}>{t}</option>)}
        </select>
      </div>
      <div className="overflow-hidden rounded-lg border bg-card shadow-sm">
        <Table>
          <TableHeader><TableRow>
            <TableHead className="w-12 text-center">#</TableHead><TableHead>Time (IST)</TableHead><TableHead>Actor</TableHead><TableHead>Action</TableHead><TableHead>Reason and change</TableHead><TableHead>Hash</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {events.map((e) => (
              <TableRow key={e.event_id} className="align-top">
                <TableCell className="text-center text-ink-500">{e.seq}</TableCell>
                <TableCell className="text-ink-700">{istShort(e.timestamp)}</TableCell>
                <TableCell>
                  <span className="flex items-center gap-2">
                    {e.actor_type === "user"
                      ? <span className="grid size-6 shrink-0 place-items-center rounded-full bg-ink-950 text-[9.5px] font-semibold text-white">{initials(e.actor)}</span>
                      : <span className="grid size-6 shrink-0 place-items-center rounded-md border bg-ink-50"><Sparkles className="size-3 text-ink-500" /></span>}
                    <span className={cn(e.actor_type === "system" && "font-mono text-[12.5px]")}>{e.actor}</span>
                  </span>
                </TableCell>
                <TableCell className="font-mono text-[12.5px]">{e.action}</TableCell>
                <TableCell className="max-w-lg whitespace-normal">
                  {e.reason && <p>{e.reason}</p>}
                  {(e.before != null || e.after != null) && (
                    <details className="mt-1">
                      <summary className="cursor-pointer text-[13px] font-medium text-cobalt-600">Before and after</summary>
                      <div className="mt-2 grid gap-2 sm:grid-cols-2">
                        <pre className="max-h-48 overflow-auto rounded-md bg-[#fdf2f2] p-2.5 font-mono text-[11.5px] break-all whitespace-pre-wrap text-fail">{show(e.before)}</pre>
                        <pre className="max-h-48 overflow-auto rounded-md bg-[#eff8f3] p-2.5 font-mono text-[11.5px] break-all whitespace-pre-wrap text-pass">{show(e.after)}</pre>
                      </div>
                    </details>
                  )}
                </TableCell>
                <TableCell>
                  <span className="border-l-2 border-cobalt-600 pl-2 font-mono text-[12px] text-ink-600" title={e.hash}>{e.hash.slice(0, 10)}…</span>
                </TableCell>
              </TableRow>
            ))}
            {events.length === 0 && <TableRow><TableCell colSpan={6} className="py-8 text-center text-ink-500">No events match.</TableCell></TableRow>}
          </TableBody>
        </Table>
        <div className="flex items-center justify-between border-t px-5 py-3 text-[13px] text-ink-500">
          <span>Showing {events.length}{v ? ` of ${v.events_checked}` : ""} events</span>
          {q.hasNextPage && <Button size="sm" variant="outline" disabled={q.isFetchingNextPage} onClick={() => q.fetchNextPage()}>Load more</Button>}
        </div>
      </div>
    </div>
  );
}
