// "Simulated data" label: required next to anything built from data/simulated/ (CLAUDE.md, design §14).
// Status: done (see docs/file-ownership.md)
import { cn } from "@/lib/utils";

export function SimulatedBadge({ show = true, short = false, className }: { show?: boolean; short?: boolean; className?: string }) {
  if (!show) return null;
  return (
    <span
      className={cn("inline-flex h-[20px] w-fit shrink-0 items-center rounded-sm border border-sim-border bg-sim-bg px-1.5 text-[11px] font-semibold tracking-[0.04em] whitespace-nowrap text-sim uppercase", className)}
      title="Simulated data: the bank's figures (exposure, limits, policy values) are simulated for this demo; the IPO figures are from the RHP, cited"
    >
      {short ? "Sim" : "Simulated bank data"}
    </span>
  );
}
