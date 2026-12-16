// R1–R7 with status and actuals per price band, limits and headroom, amount tested, deviations.
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/api/client";
import { useConfirmPolicyVersion, useLocked, usePolicyChecks, useSetAmountTested } from "@/api/hooks";
import type { ActualEntry, ComplianceTest } from "@/api/types";
import { ActionDialog, PageHeader, Pending } from "@/components/common";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

export default function PolicyChecks() {
  const { caseId = "" } = useParams();
  const qc = useQueryClient();
  const q = usePolicyChecks(caseId);
  const setAmount = useSetAmountTested(caseId);
  const confirmPolicy = useConfirmPolicyVersion(caseId);
  const locked = useLocked(caseId);
  const [confirming, setConfirming] = useState(false);
  const [amountOpen, setAmountOpen] = useState(false);
  const [deviating, setDeviating] = useState<ComplianceTest | null>(null);
  const deviate = useMutation({
    mutationFn: (v: { rule: ComplianceTest; reference: string; note: string }) =>
      api.recordDeviation(caseId, v.rule.rule_id, v.rule.version, v.reference, v.note),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["case", caseId] }),
  });
  const data = q.data;
  if (!data) return <Pending q={q} />;

  const confirmed = data.policy_confirmation;

  const entry = (v: ActualEntry | string) => {
    if (typeof v === "string") return v;
    const text = v.display_value ?? v.status ?? "—";
    return v.record_id ? <Link className="underline decoration-dotted" to={`/cases/${caseId}/metrics?metric=${v.record_id}`}>{text}</Link> : text;
  };

  return (
    <div className="space-y-6">
      <PageHeader title="Policy checks" sub={`rules ${data.rules_version} · policy ${data.policy_confirmed && data.policy_confirmation ? `${data.policy_confirmation.version_label} (confirmed)` : `${data.policy_version} (not confirmed)`}`}>
        <SimulatedBadge show={data.simulated} />
        {!data.policy_confirmed && <Button disabled={locked} onClick={() => setConfirming(true)}>Confirm policy version</Button>}
      </PageHeader>
      {confirmed && (
        <p className={cn("rounded-md border px-3 py-2 text-sm", confirmed.applies ? "border-emerald-200 bg-emerald-50" : "border-amber-200 bg-amber-50")}>
          {confirmed.applies ? "Policy version confirmed" : "The rules changed after this confirmation, so it no longer applies"}:{" "}
          {confirmed.version_label}{confirmed.effective_date ? `, effective ${confirmed.effective_date}` : ""}, by {confirmed.confirmed_by}. {confirmed.reason}
        </p>
      )}
      <div className="rounded-md border border-brand-accent/40 bg-card p-4">
        <p className="font-heading text-lg">{data.conclusion.text}</p>
        <ul className="list-disc pl-5 text-sm text-muted-foreground">{data.conclusion.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
      </div>
      <Table>
        <TableHeader><TableRow>
          <TableHead>Rule</TableHead><TableHead>Threshold</TableHead><TableHead>Lower band</TableHead><TableHead>Upper band</TableHead><TableHead>Status</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {data.rules.map((r) => {
            const lower = r.actual_value["Lower band"];
            const upper = r.actual_value["Upper band"];
            const others = Object.entries(r.actual_value).filter(([k]) => k !== "Lower band" && k !== "Upper band");
            return (
              <TableRow key={r.rule_id}>
                <TableCell className="max-w-sm whitespace-normal align-top">
                  <div className="font-medium"><span className="mr-1.5 rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] font-normal text-muted-foreground">{r.rule_id}</span>{r.rule_description}</div>
                  <div className="text-xs text-muted-foreground">{r.status_reason}</div>
                  <div className="text-xs text-muted-foreground">Clause: {r.policy_clause}</div>
                  {r.deviation_reference && <div className="text-xs text-brand-accent">Deviation {r.deviation_reference}, approved by {r.deviation_approved_by}</div>}
                  <SimulatedBadge show={r.simulated} />
                </TableCell>
                <TableCell className="max-w-48 whitespace-normal align-top">{r.threshold.display_value ?? "—"}</TableCell>
                {lower && upper && !Array.isArray(lower) && !Array.isArray(upper) ? (
                  <>
                    <TableCell className="align-top">{entry(lower)}</TableCell>
                    <TableCell className="align-top">{entry(upper)}</TableCell>
                  </>
                ) : (
                  <TableCell colSpan={2} className="align-top whitespace-normal">
                    {others.map(([k, v]) => (
                      <div key={k}>{k === "value" ? "" : `${k === "ratings" ? "Ratings tested" : k === "not_tested" ? "Listed, not tested" : k === "applied" ? "Rating applied" : k}: `}{Array.isArray(v) ? v.join(", ") || "none" : entry(v)}</div>
                    ))}
                  </TableCell>
                )}
                <TableCell className="space-y-1 align-top">
                  <StatusBadge status={r.status} />
                  {r.status === "Fail" && !r.deviation_reference && (
                    <Button size="xs" variant="outline" className="block" disabled={locked} onClick={() => setDeviating(r)}>Record deviation</Button>
                  )}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-xl font-semibold">Limits and headroom</h2>
        <span className="text-sm">Amount tested: {data.amount_tested?.display_value ?? "not set"}</span>
        <Button size="sm" variant="outline" disabled={locked} onClick={() => setAmountOpen(true)}>Change amount</Button>
        <SimulatedBadge show={data.simulated} />
      </div>
      <Table>
        <TableHeader><TableRow>
          <TableHead>Table</TableHead><TableHead>Limit</TableHead><TableHead>Cap</TableHead><TableHead>Used</TableHead><TableHead>Pending</TableHead><TableHead>Headroom</TableHead><TableHead>Status</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {data.limits.map((l) => (
            <TableRow key={`${l.table}/${l.name}`}>
              <TableCell>{l.table}</TableCell>
              <TableCell className="whitespace-normal">
                {l.name}{l.clause && ` (${l.clause})`}{l.binding && <strong className="ml-2 text-brand-accent">binding</strong>}
                <div className="text-xs text-muted-foreground">{l.status_reason}</div>
              </TableCell>
              <TableCell>{l.display.limit ?? "Not available"}</TableCell><TableCell>{l.display.utilisation ?? "Not available"}</TableCell>
              <TableCell>{l.display.pending ?? "—"}</TableCell>
              <TableCell>{l.display.headroom ?? "—"}</TableCell><TableCell><StatusBadge status={l.status} /></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {data.limits.length === 0 && <p className="text-sm text-muted-foreground">No limits table in this case's template.</p>}
      {amountOpen && (
        <ActionDialog title="Change amount tested" description="A test input for the limits, not a recommendation."
          fields={[
            { name: "amount", label: "Application amount in rupees", hint: "Digits only, in rupees (not crore)." },
            { name: "reason", label: "Reason", multiline: true },
          ]}
          submitLabel="Re-run checks" onClose={() => setAmountOpen(false)}
          onSubmit={({ amount, reason }) => /^\d+$/.test(amount.trim())
            ? setAmount.mutateAsync({ amount: amount.trim(), reason })
            : Promise.reject(new Error("Enter digits only, with no commas or symbols."))} />
      )}
      {confirming && (
        <ActionDialog title="Confirm policy version"
          description="Records that these rules match the bank's policy. No check changes its status. Outputs already generated must be generated again. The person who made the case cannot confirm it."
          fields={[
            { name: "version", label: "Policy version" },
            { name: "effective", label: "Effective date (if printed)", hint: "YYYY-MM-DD", optional: true },
            { name: "reason", label: "Reason", multiline: true },
          ]}
          submitLabel="Confirm" onClose={() => setConfirming(false)}
          onSubmit={({ version, effective, reason }) =>
            confirmPolicy.mutateAsync({ version_label: version.trim(), effective_date: effective.trim() || null, reason })} />
      )}
      {deviating && (
        <ActionDialog title={`Record a deviation for ${deviating.rule_id}`}
          description="Only an IC member can do this. The rule stays Fail and the deviation is shown beside it."
          fields={[{ name: "reference", label: "Deviation reference" }, { name: "note", label: "Note", multiline: true }]}
          submitLabel="Record" onClose={() => setDeviating(null)}
          onSubmit={({ reference, note }) => deviate.mutateAsync({ rule: deviating, reference, note })} />
      )}
    </div>
  );
}
