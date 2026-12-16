// Colour-coded status chip for rule, exception, validation and section statuses.
// Status: done (see docs/file-ownership.md)
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const tone: Record<string, string> = {
  Pass: "bg-emerald-50 text-emerald-800 border-emerald-200",
  Fail: "bg-red-50 text-red-800 border-red-200",
  Conditional: "bg-amber-50 text-amber-900 border-amber-200",
  "Manual review": "bg-violet-50 text-brand-violet border-violet-200",
  Conflict: "bg-red-50 text-red-800 border-red-200",
  Critical: "bg-red-50 text-red-800 border-red-200",
  High: "bg-orange-50 text-brand-accent border-orange-200",
  "Medium-High": "bg-lime-50 text-lime-900 border-lime-200",
  Medium: "bg-amber-50 text-amber-900 border-amber-200",
  Low: "bg-slate-50 text-slate-700 border-slate-200",
  "Not available critical": "bg-red-50 text-red-800 border-red-200",
  Stale: "bg-amber-50 text-amber-900 border-amber-200",
  "Post-decision": "bg-amber-50 text-amber-900 border-amber-200",
  "Changes requested": "bg-amber-50 text-amber-900 border-amber-200",
  Approved: "bg-emerald-50 text-emerald-800 border-emerald-200",
  "Changes since approval": "bg-orange-50 text-brand-accent border-orange-200",
  Draft: "bg-slate-50 text-slate-700 border-slate-200",
  Ingesting: "bg-amber-50 text-amber-900 border-amber-200",
  Extracting: "bg-amber-50 text-amber-900 border-amber-200",
  Analysing: "bg-amber-50 text-amber-900 border-amber-200",
  "In review": "bg-sky-50 text-sky-800 border-sky-200",
  Archived: "bg-slate-100 text-slate-600 border-slate-200",
  "Manual review required": "bg-violet-50 text-brand-violet border-violet-200",
  "Eligible subject to conditions": "bg-emerald-50 text-emerald-800 border-emerald-200",
  "Eligible only under approved deviation": "bg-amber-50 text-amber-900 border-amber-200",
  "Not eligible under policy": "bg-red-50 text-red-800 border-red-200",
  Public: "bg-slate-50 text-slate-700 border-slate-200",
  Internal: "bg-sky-50 text-sky-800 border-sky-200",
  Confidential: "bg-rose-50 text-rose-800 border-rose-200",
};

export function StatusBadge({ status, label, className }: { status: string; label?: string; className?: string }) {
  return (
    <Badge variant="outline" className={cn(tone[status] ?? (status.startsWith("Failed") ? tone.Fail : "bg-muted text-muted-foreground"), className)}>
      {label ?? status}
    </Badge>
  );
}
