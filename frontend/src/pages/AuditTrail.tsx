// Audit events with hash-chain verification badge and export.
// Status: starter (data wired; filters and export to do). See docs/file-ownership.md
import { useParams } from "react-router-dom";

import { useAuditEvents, useAuditVerify } from "@/api/hooks";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const ist = (iso: string) => new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" });

export default function AuditTrail() {
  const { caseId = "" } = useParams();
  const { data } = useAuditEvents(caseId);
  const { data: verify } = useAuditVerify(caseId);
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <h1 className="text-2xl font-semibold">Audit trail</h1>
        {verify && <span className={verify.ok ? "text-emerald-700" : "text-red-700"}>{verify.ok ? `Hash chain verified (${verify.events_checked} events)` : `Chain broken at event ${verify.first_bad_seq}`}</span>}
      </div>
      <Table>
        <TableHeader><TableRow><TableHead>#</TableHead><TableHead>Time (IST)</TableHead><TableHead>Actor</TableHead><TableHead>Action</TableHead><TableHead>Reason</TableHead><TableHead>Hash</TableHead></TableRow></TableHeader>
        <TableBody>
          {data?.items.map((e) => (
            <TableRow key={e.event_id}>
              <TableCell>{e.seq}</TableCell><TableCell>{ist(e.timestamp)}</TableCell><TableCell>{e.actor}</TableCell>
              <TableCell>{e.action}</TableCell><TableCell className="max-w-xs whitespace-normal text-xs">{e.reason}</TableCell>
              <TableCell className="font-mono text-xs">{e.hash.slice(0, 10)}…</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
