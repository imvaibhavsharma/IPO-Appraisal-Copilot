// Exception report grouped by type/severity; resolve or accept with reason.
// Status: starter (data wired; resolve dialog to do). See docs/file-ownership.md
import { useParams } from "react-router-dom";

import { useExceptions } from "@/api/hooks";
import { StatusBadge } from "@/components/StatusBadge";
import { Card, CardContent } from "@/components/ui/card";

export default function Exceptions() {
  const { caseId = "" } = useParams();
  const { data } = useExceptions(caseId);
  if (!data) return <p>Loading…</p>;
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">Exceptions ({data.counts.open} open, {data.counts.open_blocking} blocking)</h1>
      {data.items.map((e) => (
        <Card key={e.exception_id}>
          <CardContent className="space-y-1 pt-6 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge status={e.severity} /><span className="font-medium">{e.type}</span>
              <span className="text-muted-foreground">· {e.status}{e.blocking ? " · blocks approval" : ""}</span>
            </div>
            <p>{e.description}</p>
            {e.rationale && <p className="text-muted-foreground">Resolution: {e.rationale} ({e.resolved_by})</p>}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
