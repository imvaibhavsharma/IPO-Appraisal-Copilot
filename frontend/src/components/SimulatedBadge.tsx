// "Simulated data" label: required next to anything built from data/simulated/ (CLAUDE.md, design §14).
// Status: done (see docs/file-ownership.md)
import { Badge } from "@/components/ui/badge";

export function SimulatedBadge({ show = true }: { show?: boolean }) {
  if (!show) return null;
  return (
    <Badge
      variant="outline"
      className="border-brand-violet text-brand-violet"
      title="Simulated data: the bank's figures (exposure, limits, policy values) are simulated for this demo; the IPO figures are from the RHP, cited"
    >
      Simulated bank data
    </Badge>
  );
}
