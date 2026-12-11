// Three-pane review: record list, value detail with candidates, source page with highlight. Basis toggle.
// Status: starter (data wired; design and correction dialogs to do). See docs/file-ownership.md
import { useState } from "react";
import { useParams } from "react-router-dom";

import { useCandidates, useFields } from "@/api/hooks";
import type { Citation, ExtractedField, FinancialBasis } from "@/api/types";
import { BasisToggle } from "@/components/BasisToggle";
import { PdfViewer } from "@/components/PdfViewer";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { cn } from "@/lib/utils";

export default function ReviewWorkspace() {
  const { caseId = "" } = useParams();
  const [basis, setBasis] = useState<FinancialBasis>("Consolidated");
  const [selected, setSelected] = useState<ExtractedField | null>(null);
  const [citation, setCitation] = useState<Citation | null>(null);
  const { data: fields } = useFields(caseId, basis);
  const { data: candidates } = useCandidates(caseId, selected?.record_id ?? null);

  const pick = (f: ExtractedField) => { setSelected(f); setCitation(f.source); };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Review workspace</h1>
        <BasisToggle value={basis} onChange={(b) => { setBasis(b); setSelected(null); setCitation(null); }} />
      </div>
      <div className="grid grid-cols-[minmax(260px,1fr)_minmax(300px,1.2fr)_auto] gap-4">
        <ul className="max-h-[80vh] divide-y overflow-auto rounded-md border bg-card text-sm">
          {fields?.items.map((f) => (
            <li key={f.record_id}>
              <button onClick={() => pick(f)} className={cn("w-full px-3 py-2 text-left hover:bg-accent", selected?.record_id === f.record_id && "bg-accent")}>
                <div className="flex justify-between gap-2">
                  <span>{f.label}{f.period ? ` · ${f.period.label}` : ""}</span>
                  {f.validation_status === "Conflict" && <StatusBadge status="Conflict" />}
                </div>
                <div className="text-muted-foreground">{f.display_value ?? f.availability}</div>
              </button>
            </li>
          ))}
        </ul>
        <div className="space-y-3 rounded-md border bg-card p-4 text-sm">
          {!selected ? <p className="text-muted-foreground">Select a field.</p> : (
            <>
              <h2 className="text-lg font-semibold">{selected.label}</h2>
              <p className="text-2xl font-heading">{selected.display_value ?? "—"}</p>
              <div className="flex flex-wrap gap-2">
                <StatusBadge status={selected.validation_status} />
                <StatusBadge status={selected.availability} />
                {selected.confidence && <StatusBadge status={`${selected.confidence} confidence`} />}
                <SimulatedBadge show={selected.simulated} />
              </div>
              {selected.note && <p className="text-muted-foreground">{selected.note}</p>}
              <h3 className="pt-2 font-semibold">Candidates ({candidates?.items.length ?? 0})</h3>
              <ul className="space-y-2">
                {candidates?.items.map((c) => (
                  <li key={c.candidate_id}>
                    <button onClick={() => setCitation(c.source)} className="w-full rounded border p-2 text-left hover:bg-accent">
                      <div className="flex justify-between"><span>{c.display_value}</span><span className="text-muted-foreground">{c.method} · rank {c.source_rank}{c.chosen ? " · chosen" : ""}</span></div>
                      <div className="text-xs text-muted-foreground">“{c.raw_text}” — {c.source.file_name}, {c.source.page_label ? `p. ${c.source.page_label}` : `index ${c.source.page_index}`}</div>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
        <PdfViewer citation={citation} />
      </div>
    </div>
  );
}
