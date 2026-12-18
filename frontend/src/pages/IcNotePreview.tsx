// IC Note sections with Extracted/Calculated/AI tags, click-to-source facts, and section review actions.
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, SquarePen } from "lucide-react";

import { api } from "@/api/client";
import { useApproveCase, useApproveSection, useCase, useIcNote, useLocked, useRequestSectionChanges } from "@/api/hooks";
import type { Citation, IcNoteSection, Paragraph } from "@/api/types";
import { ActionDialog, Banner, CitationChip, istShort, PageHeader, Pending, SourceDialog, Tag } from "@/components/common";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { type Provenance, ProvenanceMark, StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type Action = { section: IcNoteSection } & ({ kind: "approve" | "changes" } | { kind: "edit"; paragraph: Paragraph });
const textOf = (p: Paragraph) => p.segments.map((s) => s.text).join("");
const pad = (n: number) => String(n).padStart(2, "0");

function sectionDot(s: IcNoteSection) {
  if (s.reviewer_status === "Approved") return "bg-pass";
  if (s.reviewer_status === "Changes requested" || s.reviewer_status === "Changes since approval") return "bg-conditional";
  if (s.requires_human) return "border-[1.5px] border-manual";
  return "border-[1.5px] border-ink-300";
}

export default function IcNotePreview() {
  const { caseId = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [source, setSource] = useState<Citation | null>(null);
  const [action, setAction] = useState<Action | null>(null);
  const [approving, setApproving] = useState(false);
  const [current, setCurrent] = useState<string | null>(null);
  const q = useIcNote(caseId);
  const appraisal = useCase(caseId).data;
  const locked = useLocked(caseId);
  const approveCase = useApproveCase(caseId);
  const approve = useApproveSection(caseId);
  const requestChanges = useRequestSectionChanges(caseId);
  const edit = useMutation({
    mutationFn: (v: { section: IcNoteSection; paragraphId: string; text: string; reason: string }) =>
      api.editSection(caseId, v.section.section_id, v.section.version, v.paragraphId, v.text, v.reason),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["case", caseId] }),
  });
  if (!q.data) return <Pending q={q} />;
  const toApprove = q.data.sections.filter((s) => !s.requires_human);
  const approved = toApprove.filter((s) => s.reviewer_status === "Approved").length;
  const version = q.data.case_version;

  const openFact = (s: IcNoteSection, factId: string) => {
    const field = s.verified_facts.find((f) => f.record_id === factId);
    if (field?.source) setSource(field.source);
    else if (field) navigate(`/cases/${caseId}/review?field=${factId}`);
    else navigate(`/cases/${caseId}/metrics?metric=${factId}`);
  };

  const submit = (a: Action, v: Record<string, string>) => {
    const base = { sectionId: a.section.section_id, baseVersion: a.section.version };
    const done = a.kind === "edit"
      ? edit.mutateAsync({ section: a.section, paragraphId: a.paragraph.paragraph_id, text: v.text, reason: v.reason })
      : a.kind === "approve" ? approve.mutateAsync({ ...base, note: v.note || undefined })
      : requestChanges.mutateAsync({ ...base, note: v.note });
    return done.catch((e) => { void q.refetch(); throw e; });
  };

  const jump = (id: string) => { setCurrent(id); document.getElementById(`sec-${id}`)?.scrollIntoView({ behavior: "smooth", block: "start" }); };

  return (
    <div className="space-y-5">
      <PageHeader title="IC Note · first draft"
        sub={(
          <span className="flex flex-wrap items-center gap-3">
            <span>Case version {version} · <strong className="text-ink-950">{approved} of {toApprove.length}</strong> sections approved</span>
            <span className="h-1.5 w-32 overflow-hidden rounded-full bg-ink-150"><span className="block h-full rounded-full bg-pass" style={{ width: `${toApprove.length ? (approved / toApprove.length) * 100 : 0}%` }} /></span>
            {appraisal?.state === "In review" && <span className="text-xs text-ink-500">Approve case unlocks when every section is approved and no blocking exception remains.</span>}
          </span>
        )}>
        {q.data.simulated && <SimulatedBadge />}
        {appraisal?.state === "Approved" && <StatusBadge status="Approved" />}
        {appraisal?.state === "In review" && version !== null && <Button variant="approve" onClick={() => setApproving(true)}><Check />Approve case</Button>}
      </PageHeader>
      {q.data.simulated_label && <p className="text-xs text-ink-500">{q.data.simulated_label}</p>}

      <div className="grid items-start gap-5 lg:grid-cols-[250px_minmax(0,1fr)]">
        <nav className="space-y-4 lg:sticky lg:top-4">
          <div>
            <p className="label-caps px-2.5 pb-1.5">Sections</p>
            <ul className="space-y-0.5">
              {q.data.sections.map((s) => (
                <li key={s.section_id}>
                  <button type="button" onClick={() => jump(s.section_id)}
                    className={cn("flex h-[34px] w-full items-center gap-2.5 rounded-md border border-transparent px-2.5 text-left text-[13.5px] text-ink-700 hover:bg-ink-100",
                      current === s.section_id && "border-ink-200 bg-card font-semibold text-ink-950 shadow-xs")}>
                    <span className="font-mono text-[11.5px] text-ink-400">{pad(s.order)}</span>
                    <span className="flex-1 truncate">{s.section_name}</span>
                    <span className={cn("size-2 shrink-0 rounded-full", sectionDot(s))} title={s.requires_human ? "Needs human sign-off" : s.reviewer_status} />
                  </button>
                </li>
              ))}
            </ul>
          </div>
          <div className="space-y-1.5 rounded-lg bg-ink-100 px-4 py-3 text-xs text-ink-600">
            <p className="flex items-center gap-2"><span className="w-5 border-b-2 border-dotted border-extracted" />Extracted from a filing</p>
            <p className="flex items-center gap-2"><span className="w-5 border-b-2 border-dotted border-calculated" />Calculated by code</p>
            <p className="flex items-center gap-2"><span className="h-3 w-5 border-l-2 border-narrative" />Written by AI, guarded</p>
            <p className="flex items-center gap-2"><span className="ml-1.5 size-2 rounded-full border-[1.5px] border-manual" /><span className="ml-1.5">Needs human sign-off</span></p>
          </div>
        </nav>

        <article className="overflow-hidden rounded-lg border bg-card shadow-sm">
          <div className="flex items-center justify-between border-b px-8 py-4">
            <span className="label-caps">Investment Committee Note</span>
            <Tag>First draft · not for circulation</Tag>
          </div>
          {q.data.sections.map((s) => {
            const verified = new Set(s.verified_facts.map((f) => f.record_id));
            const tags = [...new Set(s.paragraphs.map((p) => p.tag))] as Provenance[];
            return (
              <section key={s.section_id} id={`sec-${s.section_id}`} className="scroll-mt-4 space-y-4 border-b px-8 py-6 last:border-0">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                  <span className="font-mono text-xs text-ink-400">{pad(s.order)}</span>
                  <h2 className="text-[24px] leading-8">{s.section_name}</h2>
                  <StatusBadge status={s.reviewer_status} className="rounded-sm" />
                  {tags.map((t) => <ProvenanceMark key={t} kind={t} className="text-[13px]" />)}
                  {s.locked && <Tag>Edited by reviewer</Tag>}
                  {s.requires_human && <Tag className="border-[#d8cdf1] text-manual">Needs human sign-off</Tag>}
                  {!s.requires_human && !locked && (
                    <span className="ml-auto flex gap-2">
                      <Button size="sm" variant="ghost" onClick={() => setAction({ kind: "changes", section: s })}>Request changes</Button>
                      <Button size="sm" variant="outline" disabled={s.reviewer_status === "Approved"} onClick={() => setAction({ kind: "approve", section: s })}><Check />Approve section</Button>
                    </span>
                  )}
                </div>
                {s.changes_since_approval.length > 0 && (
                  <Banner tone="warn" title="Changed since approval.">
                    <ul>{s.changes_since_approval.map((c) => <li key={c.record_id}>{c.label} (v{c.from_version} → v{c.to_version}): {c.reason}</li>)}</ul>
                  </Banner>
                )}
                {s.withdrawn_because.length > 0 && (
                  <Banner tone="warn" title="Approval withdrawn.">When the outputs were generated again: {s.withdrawn_because.join("; ")}.</Banner>
                )}
                {s.paragraphs.map((p) => (
                  <div key={p.paragraph_id} className={cn("font-heading text-[16.5px] leading-[30px] text-ink-900", p.tag === "AI narrative" && "border-l-2 border-narrative pl-4")}>
                    {p.segments.map((seg, i) => seg.fact_id
                      ? <button key={i} title="Show source" onClick={() => openFact(s, seg.fact_id!)}
                          className={cn("underline decoration-dotted decoration-[1.5px] underline-offset-[5px] hover:bg-cobalt-50",
                            verified.has(seg.fact_id) ? "decoration-extracted" : "decoration-calculated")}>{seg.text}</button>
                      : <span key={i}>{seg.text}</span>)}
                    {p.tag === "AI narrative" && !locked && (
                      <Button size="xs" variant="ghost" className="ml-2 font-sans" onClick={() => setAction({ kind: "edit", section: s, paragraph: p })}><SquarePen />Edit</Button>
                    )}
                  </div>
                ))}
                {s.empty_reason && <Banner tone="warn">{s.empty_reason}</Banner>}
                {s.sources.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs text-ink-500">Sources</span>
                    {s.sources.map((c, i) => <CitationChip key={i} citation={c} onClick={() => setSource(c)} />)}
                  </div>
                )}
                {s.approval && <p className="text-xs text-ink-500">Approved by {s.approval.approved_by}, {istShort(s.approval.approved_at)} IST</p>}
              </section>
            );
          })}
        </article>
      </div>

      <SourceDialog citation={source} onClose={() => setSource(null)} />
      {approving && version !== null && (
        <ActionDialog title={`Approve case version ${version}`}
          description="Approves this version of the note and locks the case. The person who made the case cannot approve it. This is not a recommendation to invest."
          fields={[]} submitLabel="Approve case" onClose={() => setApproving(false)} onSubmit={() => approveCase.mutateAsync(version).catch((e) => { void q.refetch(); throw e; })} />
      )}
      {action?.kind === "approve" && (
        <ActionDialog title={`Approve “${action.section.section_name}”`}
          description="Approval binds to the record versions shown. The person who made the case cannot approve it."
          fields={[]} submitLabel="Approve" onClose={() => setAction(null)} onSubmit={(v) => submit(action, v)} />
      )}
      {action?.kind === "changes" && (
        <ActionDialog title={`Request changes to “${action.section.section_name}”`}
          fields={[{ name: "note", label: "What needs to change", multiline: true }]}
          submitLabel="Send" onClose={() => setAction(null)} onSubmit={(v) => submit(action, v)} />
      )}
      {action?.kind === "edit" && (
        <ActionDialog title={`Edit narrative: ${action.section.section_name}`}
          description="The edit is saved as typed and locks the section text. Numbers you type are not linked to a source, so change figures by correcting the field instead."
          fields={[
            { name: "text", label: "Narrative", multiline: true, initial: textOf(action.paragraph) },
            { name: "reason", label: "Reason", multiline: true },
          ]}
          submitLabel="Save" onClose={() => setAction(null)} onSubmit={(v) => submit(action, v)} />
      )}
    </div>
  );
}
