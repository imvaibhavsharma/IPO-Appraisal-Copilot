// R1–R7 with status and actuals per price band, limits and headroom, amount tested, deviations.
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { SquarePen } from "lucide-react";

import { api } from "@/api/client";
import { useConfirmPolicyVersion, useLocked, usePolicyChecks, useSetAmountTested } from "@/api/hooks";
import type { ActualEntry, ComplianceTest, RuleStatus } from "@/api/types";
import { ActionDialog, Banner, Count, NotAvailable, PageHeader, Pending, SectionCard } from "@/components/common";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { RuleIcon, StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const STATUSES: RuleStatus[] = ["Pass", "Fail", "Conditional", "Manual review"];
const TONE: Record<RuleStatus, string> = { Pass: "text-pass", Fail: "text-fail", Conditional: "text-conditional", "Manual review": "text-manual" };
const OTHER_KEY: Record<string, string> = { ratings: "Ratings tested", not_tested: "Listed, not tested", applied: "Rating applied", value: "" };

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
  const [tab, setTab] = useState<"needs" | "all" | null>(null);
  const deviate = useMutation({
    mutationFn: (v: { rule: ComplianceTest; reference: string; note: string }) =>
      api.recordDeviation(caseId, v.rule.rule_id, v.rule.version, v.reference, v.note),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["case", caseId] }),
  });
  const data = q.data;
  if (!data) return <Pending q={q} />;

  const confirmed = data.policy_confirmation;
  const needs = data.rules.filter((r) => r.status !== "Pass");
  const view = tab ?? (needs.length ? "needs" : "all");
  const rules = view === "needs" ? needs : data.rules;

  const entry = (v: ActualEntry | string) => {
    if (typeof v === "string") return v;
    const text = v.display_value ?? v.status;
    if (!text) return <NotAvailable text="not numeric" />;
    return v.record_id ? <Link className="text-ink-950 underline decoration-calculated decoration-dotted underline-offset-4" to={`/cases/${caseId}/metrics?metric=${v.record_id}`}>{text}</Link> : text;
  };

  return (
    <div className="space-y-5">
      <PageHeader title="Policy checks"
        sub="Each rule of the bank's IPO investment policy, tested at both ends of the price band. Code computes; rules decide; a reviewer settles the rest." />

      {!data.policy_confirmed && (
        <Banner tone="policy" title="Policy version not confirmed."
          action={<><SimulatedBadge show={data.simulated} />{!locked && <Button size="sm" variant="outline" onClick={() => setConfirming(true)}>Confirm policy version</Button>}</>}>
          Rules <span className="font-mono text-[12.5px]">{data.rules_version}</span> are tested against policy{" "}
          <span className="font-mono text-[12.5px]">{data.policy_version}</span>, which no reviewer has confirmed. A reviewer confirms it once. Until then the overall conclusion is at best Manual review required, and the case cannot be approved.
        </Banner>
      )}
      {confirmed && (
        <Banner tone={confirmed.applies ? "ok" : "warn"}
          title={confirmed.applies ? "Policy version confirmed." : "The rules changed after this confirmation, so it no longer applies."}>
          {confirmed.version_label}{confirmed.effective_date ? `, effective ${confirmed.effective_date}` : ""}, by {confirmed.confirmed_by}. {confirmed.reason}
        </Banner>
      )}

      <div className="grid overflow-hidden rounded-lg border bg-card shadow-sm sm:grid-cols-2 lg:grid-cols-5">
        {STATUSES.map((s, i) => (
          <div key={s} className={cn("px-5 py-4", i > 0 && "border-t sm:border-t-0 sm:border-l", i === 2 && "sm:border-l-0 sm:border-t lg:border-t-0 lg:border-l")}>
            <div className={cn("flex items-center gap-2 text-[14px] font-medium", TONE[s])}><RuleIcon status={s} />{s}</div>
            <div className={cn("mt-1 font-heading text-[32px] leading-10", s === "Manual review" && "text-manual")}>{data.rules.filter((r) => r.status === s).length}</div>
          </div>
        ))}
        <div className="border-t bg-ink-50 px-5 py-4 sm:col-span-2 lg:col-span-1 lg:border-t-0 lg:border-l">
          <div className="label-caps">Overall</div>
          <div className="mt-1"><StatusBadge status={data.conclusion.text} className="h-auto bg-transparent px-0 text-[15px] font-semibold" /></div>
          <div className="mt-1 text-xs text-ink-500">Best automated: Eligible subject to conditions</div>
        </div>
      </div>

      {data.conclusion.reasons.length > 0 && (
        <ul className="space-y-1 text-[13.5px] text-ink-600">{data.conclusion.reasons.map((r) => <li key={r}>· {r}</li>)}</ul>
      )}

      <SectionCard title="Rules" count={`${rules.length} of ${data.rules.length} shown`}
        action={(
          <div className="flex items-center gap-1 text-[13.5px]">
            {([["needs", "Needs a reviewer", needs.length], ["all", "All rules", null]] as const).map(([k, label, n]) => (
              <button key={k} type="button" onClick={() => setTab(k)}
                className={cn("flex h-9 items-center gap-2 border-b-2 border-transparent px-3 text-ink-600", view === k && "border-ink-950 font-medium text-ink-950")}>
                {label}{n !== null && <Count n={n} />}
              </button>
            ))}
          </div>
        )}>
        <table className="w-full text-[13.5px]">
          <thead className="bg-ink-50 text-xs font-semibold text-ink-600">
            <tr className="border-b">
              <th className="h-10 px-5 text-left">Rule</th><th className="h-10 px-3.5 text-left">Threshold</th>
              <th className="h-10 px-3.5 text-right">Lower band</th><th className="h-10 px-3.5 text-right">Upper band</th>
              <th className="h-10 px-3.5 text-left">Status</th><th className="w-28" />
            </tr>
          </thead>
          <tbody>
            {rules.map((r) => {
              const lower = r.actual_value["Lower band"];
              const upper = r.actual_value["Upper band"];
              const others = Object.entries(r.actual_value).filter(([k]) => k !== "Lower band" && k !== "Upper band");
              return (
                <tr key={r.rule_id} className="border-b align-top last:border-0">
                  <td className="max-w-md px-5 py-4">
                    <div className="text-[14.5px] font-semibold">{r.rule_description}</div>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-ink-500">
                      <span className="rounded-sm bg-ink-100 px-1.5 py-0.5 font-mono text-[11px] text-ink-700">{r.rule_id}</span>
                      <span>Clause {r.policy_clause}</span>
                      <SimulatedBadge show={r.simulated} short />
                    </div>
                    <p className="mt-1.5 text-[13px] text-ink-600">{r.status_reason}</p>
                    {r.deviation_reference && <p className="mt-1 text-xs font-medium text-conditional">Deviation {r.deviation_reference}, approved by {r.deviation_approved_by}</p>}
                  </td>
                  <td className="max-w-48 px-3.5 py-4 font-mono text-[12.5px] whitespace-normal">{r.threshold.display_value ?? "—"}</td>
                  {lower && upper && !Array.isArray(lower) && !Array.isArray(upper) ? (
                    <>
                      <td className="px-3.5 py-4 text-right">{entry(lower)}</td>
                      <td className="px-3.5 py-4 text-right">{entry(upper)}</td>
                    </>
                  ) : (
                    <td colSpan={2} className="px-3.5 py-4 text-right whitespace-normal">
                      {others.length === 0 ? <NotAvailable text="not numeric" /> : others.map(([k, v]) => (
                        <div key={k}>{OTHER_KEY[k] ?? k}{(OTHER_KEY[k] ?? k) ? ": " : ""}{Array.isArray(v) ? v.join(", ") || "none" : entry(v)}</div>
                      ))}
                    </td>
                  )}
                  <td className="px-3.5 py-4"><StatusBadge status={r.status} /></td>
                  <td className="px-3.5 py-4 text-right">
                    {r.status === "Fail" && !r.deviation_reference && (
                      <Button size="sm" variant="outline" disabled={locked} onClick={() => setDeviating(r)}>Record deviation</Button>
                    )}
                  </td>
                </tr>
              );
            })}
            {rules.length === 0 && <tr><td colSpan={6} className="px-5 py-8 text-center text-ink-500">Every rule passes.</td></tr>}
          </tbody>
        </table>
      </SectionCard>

      <SectionCard title="Limits and headroom"
        sub={<>Amount tested: <strong className="text-ink-950">{data.amount_tested?.display_value ?? "not set"}</strong></>}
        action={<><SimulatedBadge show={data.simulated} /><Button size="sm" variant="outline" disabled={locked} onClick={() => setAmountOpen(true)}><SquarePen />Change amount</Button></>}>
        {data.limits.length === 0 ? <p className="px-5 py-6 text-[13.5px] text-ink-500">No limits table in this case's template.</p> : (
          <table className="w-full text-[13.5px]">
            <thead className="bg-ink-50 text-xs font-semibold text-ink-600">
              <tr className="border-b">
                <th className="h-10 px-5 text-left">Limit</th><th className="h-10 px-3.5 text-right">Cap</th><th className="h-10 px-3.5 text-right">Used</th>
                <th className="h-10 px-3.5 text-right">Pending</th><th className="h-10 px-3.5 text-right">Headroom</th><th className="h-10 px-3.5 text-left">Status</th>
              </tr>
            </thead>
            <tbody>
              {data.limits.map((l) => (
                <tr key={`${l.table}/${l.name}`} className={cn("border-b align-top last:border-0", l.binding && "bg-cobalt-50/50 shadow-[inset_2px_0_0_var(--color-cobalt-600)]")}>
                  <td className="px-5 py-3">
                    <div className="font-semibold">{l.name}{l.binding && <span className="ml-2 rounded-sm bg-cobalt-100 px-1.5 py-0.5 text-[11px] font-semibold text-cobalt-700 uppercase">binding</span>}</div>
                    <div className="text-xs text-ink-500">{l.table}{l.clause && ` · ${l.clause}`}</div>
                    <div className="mt-0.5 text-[13px] text-ink-600">{l.status_reason}</div>
                  </td>
                  <td className="px-3.5 py-3 text-right">{l.display.limit ?? <NotAvailable />}</td>
                  <td className="px-3.5 py-3 text-right">{l.display.utilisation ?? <NotAvailable />}</td>
                  <td className="px-3.5 py-3 text-right">{l.display.pending ?? <span className="text-ink-300">—</span>}</td>
                  <td className="px-3.5 py-3 text-right font-medium">{l.display.headroom ?? <span className="text-ink-300">—</span>}</td>
                  <td className="px-3.5 py-3"><StatusBadge status={l.status} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </SectionCard>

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
