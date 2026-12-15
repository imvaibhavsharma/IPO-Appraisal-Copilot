// Three-pane review: fields by group, value detail (candidates, history, actions), source page with highlight.
// The selection is kept as ?field=<record_id> so other screens can link here, and is always re-read from the
// latest list, so a second edit sends the current version. Keys: up/down move through the list.
import { useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";

import { useCandidates, useCorrectField, useExceptions, useFields, useHistory, useLocked } from "@/api/hooks";
import type { Citation, Correction, ExtractedField, FieldCandidate, FieldValue, FinancialBasis } from "@/api/types";
import { BasisToggle } from "@/components/BasisToggle";
import { ActionDialog, inputClass, ist, PageHeader, pageName, Pending } from "@/components/common";
import { PdfViewer } from "@/components/PdfViewer";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const agreement = {
  two_methods: "two methods agree",
  two_documents: "two documents agree",
  two_pages: "printed twice in one document: consistency only",
} as const;

const needsAttention = (f: ExtractedField) =>
  f.validation_status === "Conflict" || f.open_exception_ids.length > 0 || f.confidence === "Low" ||
  f.availability === "Not available critical";

/** Rows with named columns (directors, ratings, peers): typed text cannot replace them, so a reading is chosen. */
const isTable = (v: FieldValue) => Array.isArray(v) && v.some((x) => typeof x === "object");

type Action = { kind: "confirm" } | { kind: "correct" } | { kind: "select"; candidate: FieldCandidate };

export default function ReviewWorkspace() {
  const { caseId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const [basis, setBasis] = useState<FinancialBasis>("Consolidated");
  const [search, setSearch] = useState("");
  const [attentionOnly, setAttentionOnly] = useState(false);
  const [shown, setShown] = useState<{ recordId: string; citation: Citation } | null>(null);
  const [action, setAction] = useState<Action | null>(null);
  const [notice, setNotice] = useState("");

  const fields = useFields(caseId, basis);
  const items = fields.data?.items ?? [];
  const selected = items.find((f) => f.record_id === params.get("field")) ?? null;
  const candidates = useCandidates(caseId, selected?.record_id ?? null);
  const history = useHistory(caseId, selected?.record_id ?? null);
  const exceptions = useExceptions(caseId);
  const locked = useLocked(caseId);
  const correct = useCorrectField(caseId);

  if (!fields.data) return <Pending q={fields} />;

  const term = search.trim().toLowerCase();
  const visible = items.filter((f) =>
    (!attentionOnly || needsAttention(f)) && `${f.label} ${f.group} ${f.display_value ?? ""}`.toLowerCase().includes(term));
  const groups = [...new Set(visible.map((f) => f.group))];
  const ordered = groups.flatMap((g) => visible.filter((f) => f.group === g));
  const citation = selected && shown?.recordId === selected.record_id ? shown.citation : selected?.source ?? null;
  const open = selected ? (exceptions.data?.items ?? []).filter((e) => selected.open_exception_ids.includes(e.exception_id)) : [];

  const table = !!selected && [selected.value, ...(candidates.data?.items ?? []).map((c) => c.value)].some(isTable);

  const pick = (f: ExtractedField) => { setNotice(""); setParams({ field: f.record_id }, { replace: true }); };
  const move = (step: number) => {
    const i = ordered.findIndex((f) => f.record_id === selected?.record_id);
    const next = ordered[Math.min(Math.max(i + step, 0), ordered.length - 1)];
    if (next) { pick(next); document.getElementById(next.record_id)?.focus(); }
  };

  const apply = async (body: Correction) => {
    const res = await correct.mutateAsync({ recordId: selected!.record_id, body }).catch((e) => {
      void fields.refetch();
      throw e;
    });
    const a = res.affected;
    setNotice(`Saved as version ${res.field.version}. Recalculated ${a.metrics} metrics; rules re-run: ${a.rules.join(", ") || "none"}; ` +
      `approvals withdrawn: ${a.sections_withdrawn.length}; exceptions resolved: ${a.exceptions_resolved.length}.`);
  };

  return (
    <div className="space-y-4">
      <PageHeader title="Review workspace" sub={`${items.length} fields · ${items.filter(needsAttention).length} need attention`}>
        <BasisToggle value={basis} onChange={(b) => { setBasis(b); setParams({}, { replace: true }); }} />
      </PageHeader>

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(220px,1fr)_minmax(260px,1.2fr)] xl:grid-cols-[minmax(220px,0.8fr)_minmax(260px,1fr)_minmax(400px,1.4fr)]">
        <div className="rounded-md border bg-card text-sm">
          <div className="space-y-2 border-b p-2">
            <input className={inputClass} placeholder="Search fields or values" value={search} onChange={(e) => setSearch(e.target.value)} />
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={attentionOnly} onChange={(e) => setAttentionOnly(e.target.checked)} />
              Needs attention only
            </label>
          </div>
          <div className="max-h-[72vh] overflow-auto"
            onKeyDown={(e) => { if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); move(e.key === "ArrowDown" ? 1 : -1); } }}>
            {groups.length === 0 && <p className="p-3 text-muted-foreground">No fields match.</p>}
            {groups.map((g) => (
              <section key={g}>
                <h2 className="sticky top-0 bg-secondary px-3 py-1 text-xs font-semibold uppercase">{g}</h2>
                <ul className="divide-y">
                  {visible.filter((f) => f.group === g).map((f) => (
                    <li key={f.record_id}>
                      <button id={f.record_id} onClick={() => pick(f)}
                        className={cn("w-full px-3 py-2 text-left hover:bg-accent", selected?.record_id === f.record_id && "bg-accent")}>
                        <div className="flex justify-between gap-2">
                          <span>{f.label}{f.period ? ` · ${f.period.label}` : ""}</span>
                          {f.validation_status === "Conflict" ? <StatusBadge status="Conflict" />
                            : needsAttention(f) && <span className="text-brand-accent" title="Needs attention">●</span>}
                        </div>
                        <div className="truncate text-muted-foreground">{f.display_value ?? f.availability}</div>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
        </div>

        <div className="max-h-[82vh] space-y-3 overflow-auto rounded-md border bg-card p-4 text-sm">
          {!selected ? <p className="text-muted-foreground">Select a field to see its readings, history and source.</p> : (
            <>
              <h2 className="text-lg font-semibold">{selected.label}{selected.period ? ` · ${selected.period.label}` : ""}</h2>
              <p className="font-heading text-2xl break-words">{selected.display_value ?? "—"}</p>
              <div className="flex flex-wrap gap-2">
                <StatusBadge status={selected.validation_status} />
                <StatusBadge status={selected.availability} />
                {selected.confidence && <StatusBadge status={selected.confidence} label={`${selected.confidence} confidence`} />}
                <SimulatedBadge show={selected.simulated} />
              </div>
              {selected.validation_basis && <p className="text-xs text-muted-foreground">{agreement[selected.validation_basis]}</p>}
              {selected.note && <p className="text-muted-foreground">{selected.note}</p>}
              {open.map((e) => (
                <p key={e.exception_id} className="rounded-md border border-amber-200 bg-amber-50 p-2 text-xs">
                  <strong>{e.type} ({e.severity}).</strong> {e.description}
                </p>
              ))}
              {notice && <p role="status" className="rounded-md border border-emerald-200 bg-emerald-50 p-2 text-xs">{notice}</p>}
              <div className="flex gap-2">
                <Button size="sm" disabled={locked || selected.value === null} onClick={() => setAction({ kind: "confirm" })}>Confirm</Button>
                <Button size="sm" variant="outline" disabled={locked || table} onClick={() => setAction({ kind: "correct" })}>Correct value</Button>
              </div>
              {table && <p className="text-xs text-muted-foreground">This value is a table of rows. Choose one of its readings instead of typing it.</p>}

              <h3 className="pt-2 font-semibold">Readings ({candidates.data?.items.length ?? 0})</h3>
              <ul className="space-y-2">
                {candidates.data?.items.map((c) => (
                  <li key={c.candidate_id} className={cn("rounded border p-2", c.suggested && "border-brand-accent")}>
                    <button className="w-full text-left" onClick={() => setShown({ recordId: selected.record_id, citation: c.source })}>
                      <div className="flex justify-between gap-2">
                        <span className="font-medium">{c.display_value}</span>
                        <span className="text-xs text-muted-foreground">{c.method} · rank {c.source_rank}{c.chosen ? " · chosen" : c.suggested ? " · suggested" : ""}</span>
                      </div>
                      <div className="text-xs text-muted-foreground">“{c.raw_text}” · {c.source.file_name}, {pageName(c.source)}</div>
                      {c.left_out_reason && <div className="text-xs text-brand-accent">Not used: {c.left_out_reason}</div>}
                    </button>
                    {!locked && !c.chosen && !c.left_out_reason && (
                      <Button size="xs" variant="outline" className="mt-1" onClick={() => setAction({ kind: "select", candidate: c })}>Use this reading</Button>
                    )}
                  </li>
                ))}
              </ul>

              {(history.data?.items.length ?? 0) > 0 && (
                <details>
                  <summary className="cursor-pointer font-semibold">History ({history.data!.items.length})</summary>
                  <ul className="mt-2 space-y-1 text-xs">
                    {history.data!.items.map((v) => (
                      <li key={v.version}>v{v.version} · {v.display_value ?? v.availability} · {v.validation_status} · {v.created_by} · {ist(v.created_at)}</li>
                    ))}
                  </ul>
                </details>
              )}
            </>
          )}
        </div>

        <div className="lg:col-span-2 xl:col-span-1">
          <PdfViewer citation={citation} />
        </div>
      </div>

      {selected && action && (
        <ActionDialog
          title={action.kind === "confirm" ? "Confirm this value" : action.kind === "correct" ? "Correct this value" : "Use this reading"}
          description={action.kind === "select" ? `${selected.label}: ${action.candidate.display_value}` : `${selected.label}: ${selected.display_value ?? selected.availability}`}
          submitLabel="Save"
          onClose={() => setAction(null)}
          fields={[
            ...(action.kind === "correct" ? [{
              name: "value", label: "New value", multiline: selected.value_kind === "list",
              initial: Array.isArray(selected.value) ? selected.value.join("\n") : selected.value ?? "",
              hint: selected.value_kind === "list" ? "One item per line."
                : selected.value_kind === "decimal" ? `Enter the exact number in base units (${selected.unit}); ₹ amounts in rupees, not crore.`
                : selected.value_kind === "date" ? "YYYY-MM-DD" : undefined,
            }] : []),
            { name: "reason", label: "Reason", multiline: true },
          ]}
          onSubmit={({ value, reason }) => apply(
            action.kind === "confirm" ? { action: "confirm", base_version: selected.version, reason }
              : action.kind === "select" ? { action: "select_candidate", base_version: selected.version, candidate_id: action.candidate.candidate_id, reason }
              : { action: "correct", base_version: selected.version, reason,
                  value: selected.value_kind === "list" ? value.split("\n").map((v) => v.trim()).filter(Boolean) : value.trim() })}
        />
      )}
    </div>
  );
}
