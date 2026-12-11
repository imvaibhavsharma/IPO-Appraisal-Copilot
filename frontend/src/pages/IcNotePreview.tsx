// IC Note sections with Extracted/Calculated/AI tags and section approval. Numbers are facts with sources.
// Status: starter (data wired; approval actions and fact popovers to do). See docs/file-ownership.md
import { useParams } from "react-router-dom";

import { useIcNote } from "@/api/hooks";
import { SimulatedBadge } from "@/components/SimulatedBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { Badge } from "@/components/ui/badge";

export default function IcNotePreview() {
  const { caseId = "" } = useParams();
  const { data } = useIcNote(caseId);
  if (!data) return <p>Loading…</p>;
  return (
    <div className="max-w-3xl space-y-8">
      <div className="flex items-center gap-3"><h1 className="text-2xl font-semibold">IC Note (first draft)</h1><SimulatedBadge show={data.simulated} /></div>
      {data.sections.map((s) => (
        <section key={s.section_id} className="space-y-2">
          <div className="flex items-center gap-2"><h2 className="text-xl font-semibold">{s.order}. {s.section_name}</h2><StatusBadge status={s.reviewer_status} /></div>
          {s.paragraphs.map((p) => (
            <p key={p.paragraph_id} className="leading-relaxed">
              <Badge variant="secondary" className="mr-2 align-middle">{p.tag}</Badge>
              {p.segments.map((seg, i) => seg.fact_id
                ? <mark key={i} className="rounded bg-brand-accent/10 px-0.5 text-brand-ink" title="Click-to-source (to build)">{seg.text}</mark>
                : <span key={i}>{seg.text}</span>)}
            </p>
          ))}
          {s.empty_reason && <p className="text-sm italic text-muted-foreground">{s.empty_reason}</p>}
        </section>
      ))}
    </div>
  );
}
