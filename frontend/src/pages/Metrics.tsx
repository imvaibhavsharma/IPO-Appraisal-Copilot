// Calculated metrics with formula and inputs; price-dependent metrics show both bands. ?metric=<record_id>.
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { useMetrics } from "@/api/hooks";
import type { CalculatedMetric, Citation } from "@/api/types";
import { inputClass, PageHeader, Pending, SourceDialog } from "@/components/common";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export default function Metrics() {
  const { caseId = "" } = useParams();
  const [params] = useSearchParams();
  const focus = params.get("metric");
  const [search, setSearch] = useState("");
  const [source, setSource] = useState<Citation | null>(null);
  const q = useMetrics(caseId);
  if (!q.data) return <Pending q={q} />;

  const rows = new Map<string, CalculatedMetric[]>();
  for (const m of q.data.items) {
    if (!`${m.label} ${m.metric}`.toLowerCase().includes(search.toLowerCase())) continue;
    const key = `${m.metric}|${m.period?.label ?? ""}|${m.reporting_basis}`;
    rows.set(key, [...(rows.get(key) ?? []), m]);
  }

  return (
    <div className="space-y-4">
      <PageHeader title="Calculated metrics" sub="Computed by code from reviewed values. Open a row for its formula and inputs.">
        <input className={cn(inputClass, "w-64")} placeholder="Search metrics" value={search} onChange={(e) => setSearch(e.target.value)} />
      </PageHeader>
      <div className="divide-y rounded-md border bg-card text-sm">
        {[...rows.entries()].map(([key, group]) => {
          const m = group[0];
          return (
            <details key={key} open={group.some((g) => g.record_id === focus) || undefined}
              className={cn(group.some((g) => g.record_id === focus) && "bg-accent")}>
              <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-3 px-4 py-2">
                <span className="font-medium">
                  {m.label}{m.period ? ` · ${m.period.label}` : ""}
                  {m.reporting_basis !== "Not applicable" && <span className="text-muted-foreground"> · {m.reporting_basis}</span>}
                </span>
                <span className="flex flex-wrap items-center gap-4">
                  {group.map((g) => (
                    <span key={g.record_id}>
                      {g.price_basis !== "None" && <span className="text-xs text-muted-foreground">{g.price_basis}: </span>}
                      {g.display_value ?? (g.is_nm ? "NM" : "—")}
                    </span>
                  ))}
                  {m.exception_status !== "None" && <StatusBadge status={m.exception_status} />}
                  <SimulatedBadge show={m.simulated} />
                </span>
              </summary>
              <div className="space-y-2 border-t px-4 py-3 text-xs">
                <p><strong>Formula:</strong> {m.formula}</p>
                <p className="font-mono break-all">{m.excel_formula}</p>
                <p className="flex flex-wrap gap-2">
                  <strong>Inputs:</strong>
                  {m.inputs.map((i, n) => i.kind === "field" && i.record_id
                    ? <Link key={n} className="underline" to={`/cases/${caseId}/review?field=${i.record_id}`}>{i.key}</Link>
                    : <span key={n}>{i.key}</span>)}
                </p>
                {m.note && <p className="text-muted-foreground">{m.note}</p>}
                {m.issuer_reported && (
                  <p>
                    {m.issuer_reported.label}: {m.issuer_reported.display_value} ({m.issuer_reported.caveat}){" "}
                    <Button size="xs" variant="outline" onClick={() => setSource(m.issuer_reported!.source)}>Source</Button>
                  </p>
                )}
              </div>
            </details>
          );
        })}
      </div>
      <SourceDialog citation={source} onClose={() => setSource(null)} />
    </div>
  );
}
