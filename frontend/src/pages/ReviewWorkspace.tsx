// Three-pane review: fields by group, value detail (candidates, history, actions), source page with highlight.
// The selection is kept as ?field=<record_id> so other screens can link here, and is always re-read from the
// latest list, so a second edit sends the current version. Keys: up/down move through the list.
import { useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { Check, ChevronLeft, ChevronRight, FileText, Search, SquarePen } from "lucide-react";

import { useCandidates, useCorrectField, useExceptions, useFields, useHistory, useLocked } from "@/api/hooks";
import type { Citation, Correction, ExtractedField, FieldCandidate, FieldValue, FinancialBasis } from "@/api/types";
import { BasisToggle } from "@/components/BasisToggle";
import { ActionDialog, Banner, CitationChip, Count, inputClass, istShort, needsAttention, PageHeader, pageName, Pending, Tag } from "@/components/common";
import { PdfViewer } from "@/components/PdfViewer";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { ConfidenceMark, ProvenanceMark, StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const agreement = {
  two_methods: "two methods agree",
  two_documents: "two documents agree",
  two_pages: "printed twice in one document: consistency only",
} as const;

const REVIEWED = ["Reviewer-confirmed", "Overridden", "Reviewer-entered"];

/** The list marker: green confirmed, amber to check, red conflict or a critical gap, a ring when not available. */
function marker(f: ExtractedField) {
  if (f.validation_status === "Conflict" || f.availability === "Not available critical") return "bg-fail";
  if (f.availability !== "Available") return "border-[1.5px] border-ink-300";
  if (needsAttention(f)) return "bg-conditional";
  if (REVIEWED.includes(f.validation_status) || f.validation_status === "Auto-validated") return "bg-pass";
  return "bg-conditional";
}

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
  const attention = items.filter(needsAttention);
  const citation = selected && shown?.recordId === selected.record_id ? shown.citation : selected?.source ?? null;
  const open = selected ? (exceptions.data?.items ?? []).filter((e) => selected.open_exception_ids.includes(e.exception_id)) : [];
  const index = ordered.findIndex((f) => f.record_id === selected?.record_id);

  const table = !!selected && [selected.value, ...(candidates.data?.items ?? []).map((c) => c.value)].some(isTable);

  const pick = (f: ExtractedField) => { setNotice(""); setParams({ field: f.record_id }, { replace: true }); };
  const move = (step: number) => {
    const next = ordered[Math.min(Math.max(index + step, 0), ordered.length - 1)];
    if (next) { pick(next); document.getElementById(next.record_id)?.focus(); }
  };
  const nextAttention = () => {
    const after = ordered.slice(index + 1).find(needsAttention) ?? ordered.find(needsAttention);
    if (after) { pick(after); document.getElementById(after.record_id)?.scrollIntoView({ block: "nearest" }); }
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
      <PageHeader title="Review workspace"
        extra={<span className="text-[14px] text-ink-600"><strong className="text-ink-950">{items.length}</strong> fields · <strong className="text-conditional">{attention.length}</strong> need attention</span>}>
        <span className="text-[13.5px] text-ink-600">Financial basis</span>
        <BasisToggle value={basis} onChange={(b) => { setBasis(b); setParams({}, { replace: true }); }} />
        <Button variant="outline" disabled={index <= 0} onClick={() => move(-1)}><ChevronLeft />Previous</Button>
        <Button variant="outline" disabled={attention.length === 0} onClick={nextAttention}>Next needing attention<ChevronRight /></Button>
      </PageHeader>

      <div className="grid items-start overflow-hidden rounded-lg border bg-card shadow-sm lg:grid-cols-[minmax(240px,270px)_minmax(0,1fr)] xl:grid-cols-[270px_minmax(340px,1fr)_minmax(380px,1.05fr)]">
        <div className="border-b text-[13.5px] lg:border-r lg:border-b-0">
          <div className="space-y-2.5 border-b p-3.5">
            <div className="relative">
              <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-400" />
              <input className={cn(inputClass, "pl-9")} placeholder="Search fields or values" value={search} onChange={(e) => setSearch(e.target.value)} />
            </div>
            <label className="flex items-center gap-2">
              <input type="checkbox" className="size-4 accent-ink-950" checked={attentionOnly} onChange={(e) => setAttentionOnly(e.target.checked)} />
              <span className="flex-1">Needs attention only</span>
              <span className="text-xs text-ink-500">{attentionOnly ? `${visible.length} of ${items.length}` : items.length}</span>
            </label>
            <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-ink-500">
              <span className="flex items-center gap-1"><span className="size-1.5 rounded-full bg-pass" />Confirmed</span>
              <span className="flex items-center gap-1"><span className="size-1.5 rounded-full bg-conditional" />Check</span>
              <span className="flex items-center gap-1"><span className="size-1.5 rounded-full bg-fail" />Conflict</span>
              <span className="flex items-center gap-1"><span className="size-1.5 rounded-full border border-ink-300" />Not available</span>
            </div>
          </div>
          <div className="max-h-[74vh] overflow-auto"
            onKeyDown={(e) => { if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); move(e.key === "ArrowDown" ? 1 : -1); } }}>
            {groups.length === 0 && <p className="p-4 text-ink-500">No fields match.</p>}
            {groups.map((g) => {
              const rows = visible.filter((f) => f.group === g);
              return (
                <section key={g}>
                  <h2 className="label-caps sticky top-0 z-10 flex items-center justify-between bg-card px-3.5 pt-3.5 pb-1.5 font-sans">
                    <span>{g}</span>
                    <span className="flex items-center gap-1.5 font-normal tracking-normal">
                      {rows.some((f) => f.simulated) && <SimulatedBadge short />}{rows.length}
                    </span>
                  </h2>
                  <ul>
                    {rows.map((f) => {
                      const on = selected?.record_id === f.record_id;
                      return (
                        <li key={f.record_id}>
                          <button id={f.record_id} onClick={() => pick(f)}
                            className={cn("flex w-full gap-3 border-l-2 border-transparent px-3.5 py-2.5 text-left hover:bg-ink-50",
                              on && "border-cobalt-600 bg-cobalt-50 hover:bg-cobalt-50")}>
                            <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", marker(f))} />
                            <span className="min-w-0 flex-1">
                              <span className="block text-[12.5px] text-ink-500">{f.label}{f.period ? `, ${f.period.label}` : ""}</span>
                              <span className="block truncate text-ink-950">
                                {f.validation_status === "Conflict" ? `${f.candidate_count} readings disagree` : f.display_value ?? f.availability}
                              </span>
                            </span>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              );
            })}
          </div>
        </div>

        <div className="max-h-[86vh] space-y-4 overflow-auto p-5 text-[13.5px] xl:border-r">
          {!selected ? <p className="text-ink-500">Select a field to see its readings, history and source.</p> : (
            <>
              <div className="flex items-center justify-between gap-3">
                <p className="label-caps">{selected.group} <span className="text-ink-300">/</span> <span className="text-ink-950">{selected.label}</span></p>
                <span className="text-xs whitespace-nowrap text-ink-500">Field {index + 1} of {ordered.length}</span>
              </div>
              <p className="font-heading text-[30px] leading-9 break-words">{selected.display_value ?? <span className="text-ink-400">{selected.availability}</span>}</p>
              {selected.period && <p className="-mt-2 text-ink-500">{selected.period.label} · {selected.reporting_basis}</p>}
              <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                {selected.validation_status === "Conflict" ? <StatusBadge status="Conflict" />
                  : <ProvenanceMark kind={REVIEWED.includes(selected.validation_status) ? "Reviewer" : "Extracted"} label={selected.validation_status} />}
                <StatusBadge status={selected.availability} className="rounded-sm" />
                {selected.confidence && <ConfidenceMark confidence={selected.confidence} />}
                {selected.source && <CitationChip citation={selected.source} active={citation === selected.source} onClick={() => setShown({ recordId: selected.record_id, citation: selected.source! })} />}
                <SimulatedBadge show={selected.simulated} />
              </div>
              {selected.validation_basis && <p className="text-xs text-ink-500">{agreement[selected.validation_basis]}</p>}
              {selected.left_out && selected.left_out.length > 0 && (
                <Banner tone="info" title={selected.left_out.length === 1 ? "One reading was left out." : `${selected.left_out.length} readings were left out.`}>
                  {selected.left_out.map((l) => l.reason).join(" ")}
                </Banner>
              )}
              {selected.note && <p className="text-ink-600">{selected.note}</p>}
              {open.map((e) => (
                <Banner key={e.exception_id} tone={e.blocking ? "error" : "warn"} title={`${e.type} (${e.severity}).`}>{e.description}</Banner>
              ))}
              {notice && <Banner role="status" tone="ok">{notice}</Banner>}
              <div className="flex flex-wrap gap-2">
                <Button variant="approve" disabled={locked || selected.value === null} onClick={() => setAction({ kind: "confirm" })}><Check />Confirm value</Button>
                <Button variant="outline" disabled={locked || table} onClick={() => setAction({ kind: "correct" })}><SquarePen />Correct value</Button>
              </div>
              {table && <p className="text-xs text-ink-500">This value is a table of rows. Choose one of its readings instead of typing it.</p>}

              <div className="flex items-center gap-2 pt-2">
                <h3 className="text-[15px]">Readings</h3><Count n={candidates.data?.items.length ?? 0} />
                <span className="ml-auto text-xs text-ink-500">Best source first</span>
              </div>
              <ul className="space-y-2">
                {candidates.data?.items.map((c) => {
                  const viewing = citation === c.source;
                  return (
                    <li key={c.candidate_id} className={cn("rounded-lg border p-3",
                      c.chosen && "border-cobalt-200 bg-cobalt-50/60", c.suggested && !c.chosen && "border-cobalt-300", c.left_out_reason && "bg-ink-50")}>
                      <div className="flex items-start gap-3">
                        <CitationChip citation={c.source} active={viewing} onClick={() => setShown({ recordId: selected.record_id, citation: c.source })} className="mt-0.5" />
                        <button className="min-w-0 flex-1 text-left" onClick={() => setShown({ recordId: selected.record_id, citation: c.source })}>
                          <span className={cn("block text-[14.5px] font-semibold", c.left_out_reason && "font-medium text-ink-600")}>{c.display_value}</span>
                          <span className="block text-xs text-ink-500">{c.source.section ?? pageName(c.source)} · {c.method} · rank {c.source_rank}</span>
                          <span className="mt-0.5 block text-xs text-ink-500">“{c.raw_text}”</span>
                          {c.note && <span className="mt-1 block text-xs font-medium text-ink-700">{c.note[0].toUpperCase() + c.note.slice(1)}</span>}
                          {c.left_out_reason && <span className="mt-1 block text-xs text-ink-600">Not used: {c.left_out_reason}</span>}
                        </button>
                        {c.chosen ? <span className="flex items-center gap-1 text-xs font-medium text-cobalt-700"><Check className="size-3.5" />Chosen</span>
                          : c.left_out_reason ? <Tag>Not used</Tag>
                          : c.suggested ? <Tag className="border-cobalt-200 text-cobalt-700">Suggested</Tag> : null}
                      </div>
                      {!locked && !c.chosen && !c.left_out_reason && (
                        <Button size="xs" variant="outline" className="mt-2" onClick={() => setAction({ kind: "select", candidate: c })}>Use this reading</Button>
                      )}
                    </li>
                  );
                })}
              </ul>

              {(history.data?.items.length ?? 0) > 0 && (
                <>
                  <div className="flex items-center gap-2 pt-2"><h3 className="text-[15px]">History</h3><Count n={history.data!.items.length} /></div>
                  <ul className="divide-y border-t">
                    {history.data!.items.map((v) => (
                      <li key={v.version} className="flex gap-3 py-2.5">
                        <span className="font-mono text-xs text-ink-500">v{v.version}</span>
                        <span className="min-w-0 flex-1">
                          <span className="block"><strong>{v.validation_status}</strong> by {v.created_by} · {v.display_value ?? v.availability}</span>
                          <span className="block text-xs text-ink-500">{istShort(v.created_at)} IST</span>
                        </span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </>
          )}
        </div>

        <div className="bg-ink-150/60 lg:col-span-2 xl:col-span-1">
          <div className="flex items-center gap-2 border-b bg-card px-4 py-3 text-[13px]">
            <FileText className="size-4 text-ink-600" />
            {citation ? <><span className="font-semibold">{citation.file_name}</span><span className="truncate text-ink-500">· {citation.section ?? pageName(citation)} · PDF index {citation.page_index}</span></>
              : <span className="text-ink-500">Source page</span>}
          </div>
          <div className="p-4"><PdfViewer citation={citation} /></div>
        </div>
      </div>

      {selected && action && (
        <ActionDialog
          eyebrow={`${selected.group} · ${selected.label}`}
          title={action.kind === "confirm" ? "Confirm this value" : action.kind === "correct" ? "Correct this value" : "Use this reading"}
          description={action.kind === "select" ? `${selected.label}: ${action.candidate.display_value}`
            : action.kind === "correct" ? "Your value replaces the extracted one everywhere it is used. The original reading is kept."
            : `${selected.label}: ${selected.display_value ?? selected.availability}`}
          submitLabel={action.kind === "correct" ? "Save correction" : "Save"}
          footnote={action.kind === "correct" ? "Marked Overridden · written to the audit trail" : undefined}
          onClose={() => setAction(null)}
          fields={[
            ...(action.kind === "correct" ? [{
              name: "value", label: "Corrected value", multiline: selected.value_kind === "list",
              initial: Array.isArray(selected.value) ? selected.value.join("\n") : selected.value ?? "",
              hint: selected.value_kind === "list" ? "One item per line."
                : selected.value_kind === "decimal" ? `Enter the exact number in base units (${selected.unit}); ₹ amounts in rupees, not crore.`
                : selected.value_kind === "date" ? "YYYY-MM-DD" : undefined,
            }] : []),
            { name: "reason", label: "Reason", multiline: true, hint: "Written to the audit trail with the before and after values." },
          ]}
          onSubmit={({ value, reason }) => apply(
            action.kind === "confirm" ? { action: "confirm", base_version: selected.version, reason }
              : action.kind === "select" ? { action: "select_candidate", base_version: selected.version, candidate_id: action.candidate.candidate_id, reason }
              : { action: "correct", base_version: selected.version, reason,
                  value: selected.value_kind === "list" ? value.split("\n").map((v) => v.trim()).filter(Boolean) : value.trim() })}>
          {action.kind === "correct" && selected.display_value && (
            <div className="flex items-center gap-3 rounded-md border bg-ink-50 px-3 py-2.5">
              <ProvenanceMark kind="Extracted" />
              <span className="flex-1 truncate text-ink-500 line-through">{selected.display_value}</span>
              {selected.source && <CitationChip citation={selected.source} />}
            </div>
          )}
        </ActionDialog>
      )}
    </div>
  );
}
