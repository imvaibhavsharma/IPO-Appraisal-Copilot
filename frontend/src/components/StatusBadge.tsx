// Status marks (design system "Provenance"): policy outcomes have a shape as well as a colour (Pass and Fail a
// filled circle, Conditional a diamond, Manual review an open ring); exception severities a bar; case, section and
// output states a pill with a dot. StatusBadge picks the right one from the status text.
// Status: done (see docs/file-ownership.md)
import { Check, Lock, X } from "lucide-react";
import type { ReactNode } from "react";

import type { Confidence } from "@/api/types";
import { cn } from "@/lib/utils";

const RULE = {
  Pass: "text-pass",
  Fail: "text-fail",
  Conditional: "text-conditional",
  "Manual review": "text-manual",
} as const;
type RuleKey = keyof typeof RULE;

/** The shape of a policy outcome, sized to sit beside text. */
export function RuleIcon({ status, className }: { status: RuleKey; className?: string }) {
  const base = cn("inline-grid size-[15px] shrink-0 place-items-center", className);
  if (status === "Pass") return <span className={cn(base, "rounded-full bg-pass text-white")}><Check className="size-2.5" strokeWidth={3} /></span>;
  if (status === "Fail") return <span className={cn(base, "rounded-full bg-fail text-white")}><X className="size-2.5" strokeWidth={3} /></span>;
  if (status === "Conditional") return <span className={base}><span className="size-[10px] rotate-45 rounded-[2px] bg-conditional" /></span>;
  return <span className={cn(base, "rounded-full border-[1.75px] border-manual")} />;
}

export function RuleMark({ status, label, className }: { status: RuleKey; label?: string; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 font-medium whitespace-nowrap", RULE[status], className)}>
      <RuleIcon status={status} />{label ?? status}
    </span>
  );
}

export const SEVERITY_TEXT = {
  Critical: "text-sev-critical", High: "text-sev-high", Medium: "text-sev-medium", Low: "text-sev-low",
} as const;
export const SEVERITY_BG = {
  Critical: "bg-sev-critical", High: "bg-sev-high", Medium: "bg-sev-medium", Low: "bg-sev-low",
} as const;
type SeverityKey = keyof typeof SEVERITY_TEXT;

export function SeverityMark({ severity, className }: { severity: SeverityKey; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 font-medium whitespace-nowrap", SEVERITY_TEXT[severity], className)}>
      <span className={cn("h-3.5 w-[3px] rounded-full", SEVERITY_BG[severity])} />{severity}
    </span>
  );
}

/** Confidence as three bars: High fills three, Medium-High and Medium two, Low one. */
export function ConfidenceMark({ confidence }: { confidence: Confidence }) {
  const n = confidence === "High" ? 3 : confidence === "Low" ? 1 : 2;
  const tone = n === 3 ? "bg-pass" : n === 2 ? "bg-conditional" : "bg-fail";
  return (
    <span className="inline-flex items-center gap-1.5 text-sm text-ink-600 whitespace-nowrap">
      <span className="inline-flex items-end gap-[2px]">
        {[0, 1, 2].map((i) => <span key={i} className={cn("h-3 w-[3px] rounded-[1px]", i < n ? tone : "bg-ink-200")} />)}
      </span>
      {confidence} confidence
    </span>
  );
}

const PROVENANCE = {
  Extracted: { text: "text-extracted", dot: "bg-extracted" },
  Calculated: { text: "text-calculated", dot: "bg-calculated" },
  "AI narrative": { text: "text-narrative", dot: "bg-narrative" },
  Reviewer: { text: "text-reviewer", dot: "bg-reviewer" },
} as const;
export type Provenance = keyof typeof PROVENANCE;

/** Where a value came from: extracted from a filing, calculated by code, written by AI, or set by a reviewer. */
export function ProvenanceMark({ kind, label, className }: { kind: Provenance; label?: string; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-sm font-medium whitespace-nowrap", PROVENANCE[kind].text, className)}>
      <span className={cn("size-2 rounded-[2px]", PROVENANCE[kind].dot)} />{label ?? kind}
    </span>
  );
}

const BLUE = "bg-cobalt-100 text-cobalt-700";
const GREEN = "bg-[#e3f1e9] text-pass";
const RED = "bg-[#fbe8e9] text-fail";
const AMBER = "bg-sim-bg text-sim";
const VIOLET = "bg-[#efe9fa] text-manual";
const GREY = "bg-ink-100 text-ink-600";

const PILL: Record<string, string> = {
  "In review": BLUE, Ingesting: BLUE, Extracting: BLUE, Analysing: BLUE,
  Approved: GREEN, Draft: AMBER, Archived: GREY,
  "Changes requested": AMBER, "Changes since approval": AMBER, Stale: AMBER, "Post-decision": AMBER,
  Conflict: RED, "Not available critical": RED,
  "Manual review required": VIOLET,
  "Eligible subject to conditions": GREEN,
  "Eligible only under approved deviation": AMBER,
  "Not eligible under policy": RED,
  Available: GREEN, "Not available non-critical": GREY, "Not applicable": GREY, Pending: GREY,
  Final: GREEN,
};
const DOT = new Set(["In review", "Ingesting", "Extracting", "Analysing", "Approved", "Manual review required",
  "Eligible subject to conditions", "Eligible only under approved deviation", "Not eligible under policy", "Conflict"]);

export function Pill({ children, className, dot }: { children: ReactNode; className?: string; dot?: boolean }) {
  return (
    <span className={cn("inline-flex h-[22px] w-fit shrink-0 items-center gap-1.5 rounded-full px-2 text-xs font-medium whitespace-nowrap", className)}>
      {dot && <span className="size-1.5 rounded-full bg-current" />}
      {children}
    </span>
  );
}

/** Access level of a document: Confidential carries a lock. */
function AccessPill({ level }: { level: "Public" | "Internal" | "Confidential" }) {
  if (level === "Confidential") return <Pill className="rounded-sm bg-[#fbe8e9] text-fail"><Lock className="size-3" />Confidential</Pill>;
  if (level === "Internal") return <Pill className="rounded-sm border border-cobalt-200 bg-cobalt-50 text-cobalt-700">Internal</Pill>;
  return <Pill className="rounded-sm border border-ink-200 bg-card text-ink-700">Public</Pill>;
}

export function StatusBadge({ status, label, className }: { status: string; label?: string; className?: string }) {
  if (status in RULE) return <RuleMark status={status as RuleKey} label={label} className={className} />;
  if (status in SEVERITY_TEXT) return <SeverityMark severity={status as SeverityKey} className={className} />;
  if (status === "Public" || status === "Internal" || status === "Confidential") return <AccessPill level={status} />;
  const failed = status.startsWith("Failed");
  return (
    <Pill dot={failed || DOT.has(status)} className={cn(failed ? RED : PILL[status] ?? GREY, className)}>
      {label ?? status}
    </Pill>
  );
}
