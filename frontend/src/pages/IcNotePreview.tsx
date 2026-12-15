// IC Note sections with Extracted/Calculated/AI tags, click-to-source facts, and section review actions.
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/api/client";
import { useApproveCase, useApproveSection, useCase, useIcNote, useLocked, useRequestSectionChanges } from "@/api/hooks";
import type { Citation, IcNoteSection, Paragraph } from "@/api/types";
import { ActionDialog, ist, pageName, PageHeader, Pending, SourceDialog } from "@/components/common";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

type Action = { section: IcNoteSection } & ({ kind: "approve" | "changes" } | { kind: "edit"; paragraph: Paragraph });
const textOf = (p: Paragraph) => p.segments.map((s) => s.text).join("");

export default function IcNotePreview() {
  const { caseId = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [source, setSource] = useState<Citation | null>(null);
  const [action, setAction] = useState<Action | null>(null);
  const [approving, setApproving] = useState(false);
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

  return (
    <div className="max-w-4xl space-y-6">
      <PageHeader title="IC Note (first draft)" sub={`Case version ${q.data.case_version} · ${approved} of ${toApprove.length} sections approved`}>
        <SimulatedBadge show={q.data.simulated} />
        {appraisal?.state === "Approved" && <StatusBadge status="Approved" />}
        {appraisal?.state === "In review" && version !== null && <Button onClick={() => setApproving(true)}>Approve case</Button>}
      </PageHeader>
      {q.data.sections.map((s) => (
        <section key={s.section_id} className="space-y-3 rounded-md border bg-card p-4">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-lg font-semibold">{s.order}. {s.section_name}</h2>
            <StatusBadge status={s.reviewer_status} />
            {s.locked && <Badge variant="secondary">Edited by reviewer</Badge>}
            {s.requires_human && <Badge variant="outline" className="border-brand-violet text-brand-violet">Needs human sign-off</Badge>}
          </div>
          {s.changes_since_approval.length > 0 && (
            <ul className="rounded-md border border-orange-200 bg-orange-50 p-2 text-xs">
              {s.changes_since_approval.map((c) => (
                <li key={c.record_id}>{c.label} changed (v{c.from_version} → v{c.to_version}): {c.reason}</li>
              ))}
            </ul>
          )}
          {s.withdrawn_because.length > 0 && (
            <p className="rounded-md border border-orange-200 bg-orange-50 p-2 text-xs">
              Approval withdrawn when the outputs were generated again: {s.withdrawn_because.join("; ")}.
            </p>
          )}
          {s.paragraphs.map((p) => (
            <div key={p.paragraph_id} className="text-sm leading-relaxed">
              <Badge variant="secondary" className="mr-2 align-middle">{p.tag}</Badge>
              {p.segments.map((seg, i) => seg.fact_id
                ? <button key={i} className="rounded bg-brand-accent/10 px-0.5 underline decoration-dotted" title="Show source"
                    onClick={() => openFact(s, seg.fact_id!)}>{seg.text}</button>
                : <span key={i}>{seg.text}</span>)}
              {p.tag === "AI narrative" && !locked && (
                <Button size="xs" variant="ghost" className="ml-2" onClick={() => setAction({ kind: "edit", section: s, paragraph: p })}>Edit</Button>
              )}
            </div>
          ))}
          {s.empty_reason && <p className="text-sm text-muted-foreground italic">{s.empty_reason}</p>}
          {s.sources.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {s.sources.map((c, i) => (
                <Button key={i} size="xs" variant="outline" onClick={() => setSource(c)}>{c.file_name}, {pageName(c)}</Button>
              ))}
            </div>
          )}
          {s.approval && <p className="text-xs text-muted-foreground">Approved by {s.approval.approved_by}, {ist(s.approval.approved_at)}</p>}
          {!s.requires_human && !locked && (
            <div className="flex gap-2">
              <Button size="sm" disabled={s.reviewer_status === "Approved"} onClick={() => setAction({ kind: "approve", section: s })}>Approve</Button>
              <Button size="sm" variant="outline" onClick={() => setAction({ kind: "changes", section: s })}>Request changes</Button>
            </div>
          )}
        </section>
      ))}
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
