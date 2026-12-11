// R1–R7 table with status per price band and limits/headroom.
// Status: starter (data wired; design to do). See docs/file-ownership.md
import { useParams } from "react-router-dom";

import { usePolicyChecks } from "@/api/hooks";
import type { ActualEntry } from "@/api/types";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

function actual(v: ActualEntry | string[]) {
  return Array.isArray(v) ? v.join(", ") || "none" : v.display_value ?? v.status ?? "—";
}

export default function PolicyChecks() {
  const { caseId = "" } = useParams();
  const { data } = usePolicyChecks(caseId);
  if (!data) return <p>Loading…</p>;
  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3">
        <h1 className="text-2xl font-semibold">Policy checks</h1>
        <span className="text-sm text-muted-foreground">rules {data.rules_version} · policy {data.policy_version}</span>
        <SimulatedBadge show={data.simulated} />
      </div>
      <p className="font-heading text-lg">{data.conclusion.text}</p>
      <Table>
        <TableHeader><TableRow><TableHead>Rule</TableHead><TableHead>Threshold</TableHead><TableHead>Actual</TableHead><TableHead>Status</TableHead><TableHead>Reason</TableHead></TableRow></TableHeader>
        <TableBody>
          {data.rules.map((r) => (
            <TableRow key={r.rule_id}>
              <TableCell className="font-medium">{r.rule_id} {r.rule_description} <SimulatedBadge show={r.simulated} /></TableCell>
              <TableCell>{r.threshold.display_value ?? ""}</TableCell>
              <TableCell>{Object.entries(r.actual_value).map(([k, v]) => <div key={k}>{k === "value" ? "" : `${k}: `}{actual(v)}</div>)}</TableCell>
              <TableCell><StatusBadge status={r.status} /></TableCell>
              <TableCell className="max-w-md whitespace-normal text-xs text-muted-foreground">{r.status_reason}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <h2 className="text-xl font-semibold">Limits and headroom (amount tested {data.amount_tested?.display_value}) <SimulatedBadge /></h2>
      <Table>
        <TableHeader><TableRow><TableHead>Limit</TableHead><TableHead>Limit</TableHead><TableHead>Utilisation</TableHead><TableHead>Pending</TableHead><TableHead>Headroom</TableHead><TableHead>Status</TableHead></TableRow></TableHeader>
        <TableBody>
          {data.limits.map((l) => (
            <TableRow key={l.name}>
              <TableCell>{l.name} ({l.clause}){l.binding && <strong className="ml-2 text-brand-accent">binding</strong>}</TableCell>
              <TableCell>{l.display.limit}</TableCell><TableCell>{l.display.utilisation}</TableCell><TableCell>{l.display.pending}</TableCell>
              <TableCell>{l.display.headroom}</TableCell><TableCell><StatusBadge status={l.status} /></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
