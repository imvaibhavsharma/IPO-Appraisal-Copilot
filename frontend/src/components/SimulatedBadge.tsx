// "Simulated data" label: required next to anything built from data/simulated/ (CLAUDE.md, design §14).
// Status: done (see docs/file-ownership.md)
import { Badge } from "@/components/ui/badge";

export function SimulatedBadge({ show = true }: { show?: boolean }) {
  if (!show) return null;
  return (
    <Badge variant="outline" className="border-brand-violet text-brand-violet">
      Simulated data
    </Badge>
  );
}
