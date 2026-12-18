// Calculated metrics; price-dependent metrics show both bands. Selecting a row (?metric=<record_id>) opens its
// formula, Excel formula and inputs beside the table.
import { type ReactNode, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { Search, X } from "lucide-react";

import { useCase, useMetrics } from "@/api/hooks";
import type { CalculatedMetric, Citation, FinancialBasis } from "@/api/types";
import { BasisToggle } from "@/components/BasisToggle";
import { CalcChip, CitationChip, Count, inputClass, NotAvailable, PageHeader, Pending, SourceDialog } from "@/components/common";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { ProvenanceMark, StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const shown = (m: CalculatedMetric | undefined) =>
  !m ? <span className="text-ink-300">—</span> : m.display_value ?? (m.is_nm ? <span className="text-ink-500" title="not meaningful">NM</span> : <NotAvailable />);

function Tile({ label, children, foot, sim }: { label: string; children: ReactNode; foot?: ReactNode; sim?: boolean }) {
  return (
    <div className="rounded-lg border bg-card px-5 py-4 shadow-sm">
      <div className="flex items-center gap-2 text-[13.5px] text-ink-600">{label}<SimulatedBadge show={!!sim} short /></div>
      <div className="mt-1 font-heading text-[30px] leading-10">{children}</div>
      {foot && <div className="mt-1 flex items-center gap-2 text-[13px] text-ink-500">{foot}</div>}
    </div>
  );
}

function Detail({ m, caseId, onClose, onSource, onMetric, byId }: {
  m: CalculatedMetric; caseId: string; onClose: () => void; onSource: (c: Citation) => void; onMetric: (id: string) => void;
  byId: Map<string, CalculatedMetric>;
}) {
  return (
    <aside className="overflow-hidden rounded-lg border bg-card shadow-sm">
      <div className="flex items-start justify-between gap-3 border-b px-5 py-3.5">
        <div>
          <p className="label-caps">Metric</p>
          <p className="text-[15px] font-semibold">{m.label}{m.price_basis !== "None" ? ` · ${m.price_basis}` : ""}</p>
          {m.period && <p className="text-xs text-ink-500">{m.period.label}{m.reporting_basis !== "Not applicable" ? ` · ${m.reporting_basis}` : ""}</p>}
        </div>
        <Button size="icon-sm" variant="ghost" onClick={onClose} aria-label="Close"><X /></Button>
      </div>
      <div className="space-y-4 px-5 py-4 text-[13.5px]">
        <p className="font-heading text-[34px] leading-10">{shown(m)}</p>
        <div className="flex flex-wrap items-center gap-2">
          <ProvenanceMark kind="Calculated" />
          <span className="text-xs text-ink-500">· metric <span className="font-mono">{m.metric}</span> · v{m.version}</span>
          {m.exception_status !== "None" && <StatusBadge status={m.exception_status} className="rounded-sm" />}
          <SimulatedBadge show={m.simulated} />
        </div>
        <div>
          <p className="label-caps pb-1.5">Formula</p>
          <div className="space-y-1 rounded-md bg-ink-950 px-4 py-3 font-mono text-[12.5px] leading-relaxed text-ink-200">
            <p>{m.formula}</p>
            <p className="break-all text-[#8fd4c6]">{m.excel_formula}</p>
          </div>
        </div>
        <div>
          <p className="label-caps border-b pb-1.5">Inputs</p>
          <ul className="divide-y">
            {m.inputs.map((i, n) => {
              const other = i.kind === "metric" && i.record_id ? byId.get(i.record_id) : undefined;
              return (
                <li key={n} className="flex items-center justify-between gap-3 py-2.5">
                  <span className="min-w-0">
                    <span className="block font-semibold">{other?.label ?? i.key}</span>
                    <span className="block text-xs text-ink-500">
                      {i.arg ? <span className="font-mono">{i.arg}</span> : null}{i.arg ? " · " : ""}
                      {i.kind === "field" ? "Extracted field" : i.kind === "metric" ? "Calculated metric" : "Case input"}
                    </span>
                  </span>
                  {i.kind === "field" && i.record_id
                    ? <Button asChild size="xs" variant="outline"><Link to={`/cases/${caseId}/review?field=${i.record_id}`} className="no-underline">Open field</Link></Button>
                    : i.kind === "metric" && i.record_id ? <CalcChip text={other?.display_value ?? "open"} onClick={() => onMetric(i.record_id!)} />
                    : i.kind === "assumption" ? <SimulatedBadge show={m.simulated} /> : null}
                </li>
              );
            })}
          </ul>
        </div>
        {m.note && <p className="text-ink-600">{m.note}</p>}
        {m.issuer_reported && (
          <div className="rounded-md border bg-ink-50 px-3.5 py-3">
            <p className="font-semibold">{m.issuer_reported.label}: {m.issuer_reported.display_value}</p>
            <p className="text-xs text-ink-500">{m.issuer_reported.caveat}</p>
            <CitationChip className="mt-2" citation={m.issuer_reported.source} onClick={() => onSource(m.issuer_reported!.source)} />
          </div>
        )}
      </div>
    </aside>
  );
}

export default function Metrics() {
  const { caseId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const focus = params.get("metric");
  const [search, setSearch] = useState("");
  const [basis, setBasis] = useState<FinancialBasis>("Consolidated");
  const [source, setSource] = useState<Citation | null>(null);
  const q = useMetrics(caseId);
  const c = useCase(caseId).data;
  if (!q.data) return <Pending q={q} />;

  const byId = new Map(q.data.items.map((m) => [m.record_id, m]));
  const selected = focus ? byId.get(focus) : undefined;
  const rows = new Map<string, CalculatedMetric[]>();
  for (const m of q.data.items) {
    if (m.reporting_basis !== "Not applicable" && m.reporting_basis !== basis && m.record_id !== focus) continue;
    if (!`${m.label} ${m.metric}`.toLowerCase().includes(search.toLowerCase())) continue;
    const key = `${m.metric}|${m.period?.label ?? ""}|${m.reporting_basis}`;
    rows.set(key, [...(rows.get(key) ?? []), m]);
  }
  const nm = q.data.items.filter((m) => m.is_nm || m.display_value === null).length;
  const open = (id: string) => setParams({ metric: id }, { replace: true });

  return (
    <div className="space-y-5">
      <PageHeader title="Calculated metrics" sub="Computed by code from reviewed values, at both ends of the price band. Open a row for its formula and inputs.">
        <BasisToggle value={basis} onChange={setBasis} />
        <div className="relative w-60">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-400" />
          <input className={cn(inputClass, "pl-9")} placeholder="Search metrics" value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
      </PageHeader>

      <div className="grid gap-4 md:grid-cols-3">
        <Tile label="Application amount (case input)" sim={c?.simulated_inputs.length ? true : false}
          foot={c?.amount_tested ? `Set by ${c.amount_tested.set_by}` : "Set it on Policy checks"}>
          {c?.amount_tested?.display_value ?? <span className="text-ink-400">Not set</span>}
        </Tile>
        <Tile label="Price band" foot="Every price-dependent metric is computed at both ends">
          {c?.price_band.display ?? <span className="text-ink-400">Not available</span>}
        </Tile>
        <Tile label="Metrics computed" foot={<><CalcChip />{nm ? `${nm} not meaningful or not available` : "all have a value"}</>}>
          {q.data.items.length}
        </Tile>
      </div>

      <div className={cn("grid items-start gap-5", selected && "xl:grid-cols-[minmax(0,1.5fr)_minmax(340px,1fr)]")}>
        <div className="overflow-hidden rounded-lg border bg-card shadow-sm">
          <div className="flex items-center gap-3 border-b px-5 py-3.5">
            <h3 className="text-[15px]">Metrics</h3><Count n={rows.size} />
            {c?.price_band.lower && <span className="ml-auto text-[13px] text-ink-500">Lower band ₹{c.price_band.lower} · Upper band ₹{c.price_band.upper}</span>}
          </div>
          <table className="w-full text-[13.5px]">
            <thead className="bg-ink-50 text-xs font-semibold text-ink-600">
              <tr className="border-b">
                <th className="h-10 px-3.5 text-left">Metric</th>
                <th className="h-10 px-3.5 text-right">Lower band</th>
                <th className="h-10 px-3.5 text-right">Upper band</th>
                <th className="h-10 px-3.5 text-left">Note</th>
              </tr>
            </thead>
            <tbody>
              {[...rows.entries()].map(([key, group]) => {
                const m = group[0];
                const lower = group.find((g) => g.price_basis === "Lower band");
                const upper = group.find((g) => g.price_basis === "Upper band");
                const single = !lower && !upper;
                const on = group.some((g) => g.record_id === focus);
                return (
                  <tr key={key} onClick={() => open((upper ?? m).record_id)}
                    className={cn("h-11 cursor-pointer border-b last:border-0 hover:bg-ink-50/70", on && "bg-cobalt-50 shadow-[inset_2px_0_0_var(--color-cobalt-600)] hover:bg-cobalt-50")}>
                    <td className="px-3.5 py-2">
                      <span className="font-medium">{m.label}</span>
                      {(m.period || m.reporting_basis !== "Not applicable") && (
                        <span className="text-ink-500"> · {[m.period?.label, m.reporting_basis !== "Not applicable" ? m.reporting_basis : null].filter(Boolean).join(" · ")}</span>
                      )}
                    </td>
                    {single
                      ? <td colSpan={2} className="px-3.5 py-2 text-right font-medium whitespace-nowrap" onClick={(e) => { e.stopPropagation(); open(m.record_id); }}>{shown(m)}</td>
                      : <>
                          <td className="px-3.5 py-2 text-right whitespace-nowrap" onClick={(e) => { e.stopPropagation(); if (lower) open(lower.record_id); }}>{shown(lower)}</td>
                          <td className="px-3.5 py-2 text-right whitespace-nowrap" onClick={(e) => { e.stopPropagation(); if (upper) open(upper.record_id); }}>{shown(upper)}</td>
                        </>}
                    <td className="px-3.5 py-2">
                      <span className="flex items-center gap-2">
                        {m.exception_status !== "None" && <StatusBadge status={m.exception_status} className="rounded-sm" />}
                        <SimulatedBadge show={m.simulated} short />
                      </span>
                    </td>
                  </tr>
                );
              })}
              {rows.size === 0 && <tr><td colSpan={4} className="px-5 py-8 text-center text-ink-500">No metric matches.</td></tr>}
            </tbody>
          </table>
          <p className="border-t px-5 py-3 text-xs text-ink-500">A dash means the metric is not computed at that end of the band. Every figure is recomputed when an input is confirmed or corrected.</p>
        </div>
        {selected && (
          <Detail m={selected} caseId={caseId} byId={byId} onClose={() => setParams({}, { replace: true })} onSource={setSource} onMetric={open} />
        )}
      </div>
      <SourceDialog citation={source} onClose={() => setSource(null)} />
    </div>
  );
}
