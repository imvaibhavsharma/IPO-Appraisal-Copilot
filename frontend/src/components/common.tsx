// Shared screen parts: page header, section card, citation chip, banners, loading/error states, reason dialog,
// source-page dialog, file helpers.
import { type ReactNode, useState } from "react";
import { Calculator, FileText, Info, ShieldCheck, Sheet, TriangleAlert } from "lucide-react";

import { ApiError } from "@/api/client";
import type { ApprovalBlocker, Citation, DocType, ExtractedField } from "@/api/types";
import { PdfViewer } from "@/components/PdfViewer";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

export const inputClass =
  "h-[34px] w-full rounded-md border border-input bg-card px-3 text-[13.5px] shadow-xs outline-none placeholder:text-ink-400 focus-visible:border-cobalt-600 focus-visible:ring-[3px] focus-visible:ring-cobalt-200 disabled:bg-ink-100 disabled:text-ink-400";
export const ist = (iso: string) => new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" });
/** "17 Dec 2026, 19:33" in India time. */
export const istShort = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
export const ISSUE = { fresh: "Fresh issue", ofs: "Offer for sale", both: "Fresh issue and offer for sale" } as const;
/** Document types as a reader names them; the API value stays the code. */
export const DOC_TYPE_LABEL: Record<DocType, string> = {
  rhp: "RHP", drhp: "DRHP", rhp_addendum: "RHP addendum", anchor_filing: "Anchor allocation filing",
  price_band_ad_en: "Price band ad (English)", price_band_ad_hi: "Price band ad (Hindi)", official_filing: "Official filing",
  investment_policy: "Bank investment policy", exposure_summary: "Bank exposure summary", approved_snapshot: "Market data snapshot",
  rating_rationale: "Credit rating rationale", template: "IC Note template", previous_note: "Previous IC Note (format only)",
};
const DOC_SHORT: Partial<Record<DocType, string>> = { rhp: "RHP", drhp: "DRHP", rhp_addendum: "RHP addendum", anchor_filing: "Anchor" };
export const pageName = (c: Citation) => (c.page_label ? `p. ${c.page_label}` : `PDF page ${c.page_index + 1}`);

/** A value needs a reviewer: a conflict, an open exception, low confidence, or a critical field not found. */
export const needsAttention = (f: ExtractedField) =>
  f.validation_status === "Conflict" || f.open_exception_ids.length > 0 || f.confidence === "Low" ||
  f.availability === "Not available critical";

/** The signature element: where a value came from, in mono and cobalt; it always opens the page it names. */
export function CitationChip({ citation, onClick, active, className }: {
  citation: Pick<Citation, "file_name" | "doc_type" | "page_index" | "page_label">; onClick?: () => void; active?: boolean; className?: string;
}) {
  const paged = citation.file_name.toLowerCase().endsWith(".pdf");
  const text = paged
    ? `${DOC_SHORT[citation.doc_type] ?? citation.file_name.replace(/\.pdf$/i, "")} ${citation.page_label ? `p.${citation.page_label}` : `pdf ${citation.page_index + 1}`}`
    : citation.file_name;
  const Icon = paged ? FileText : Sheet;
  const cls = cn(
    "inline-flex h-[20px] max-w-full shrink-0 items-center gap-1 rounded-sm border px-1.5 font-mono text-[11.5px] whitespace-nowrap",
    active ? "border-cobalt-700 bg-cobalt-700 text-white" : "border-cobalt-200 bg-cobalt-50 text-cobalt-700",
    onClick && "cursor-pointer hover:border-cobalt-600", className,
  );
  const body = <><Icon className="size-3" /><span className="truncate">{text}</span></>;
  return onClick
    ? <button type="button" className={cls} onClick={onClick} title="Open the source page">{body}</button>
    : <span className={cls}>{body}</span>;
}

/** A calculated value's mark: teal, mono; opens the metric's formula when clickable. */
export function CalcChip({ text = "calculated", onClick }: { text?: string; onClick?: () => void }) {
  const cls = "inline-flex h-[20px] shrink-0 items-center gap-1 rounded-sm border border-[#b7ddd8] bg-[#eef8f6] px-1.5 font-mono text-[11.5px] whitespace-nowrap text-calculated";
  const body = <><Calculator className="size-3" />{text}</>;
  return onClick ? <button type="button" className={cn(cls, "hover:border-calculated")} onClick={onClick}>{body}</button> : <span className={cls}>{body}</span>;
}

/** A small grey count beside a title: "Documents 8". */
export function Count({ n, className }: { n: ReactNode; className?: string }) {
  return <span className={cn("inline-grid h-[20px] min-w-[20px] place-items-center rounded-sm bg-ink-100 px-1.5 text-xs font-medium text-ink-700", className)}>{n}</span>;
}

/** The red "Blocks approval" chip. */
export function BlocksChip({ text = "Blocks approval" }: { text?: string }) {
  return <span className="inline-flex h-[22px] items-center rounded-sm border border-[#f0c4c7] bg-[#fdf1f1] px-1.5 text-[11px] font-semibold tracking-[0.04em] whitespace-nowrap text-fail uppercase">{text}</span>;
}

/** A plain tag: "Missing field", "Never a recommendation". */
export function Tag({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cn("inline-flex h-[22px] items-center gap-1 rounded-sm border border-ink-200 bg-card px-1.5 text-xs whitespace-nowrap text-ink-700", className)}>{children}</span>;
}

const BANNER = {
  info: { box: "border-cobalt-200 bg-cobalt-50", title: "text-cobalt-700", Icon: Info },
  warn: { box: "border-[#ecd8a8] bg-[#fdf8ec]", title: "text-sim", Icon: TriangleAlert },
  error: { box: "border-[#f0c4c7] bg-[#fdf2f2]", title: "text-fail", Icon: TriangleAlert },
  policy: { box: "border-[#d8cdf1] bg-[#f6f2fd]", title: "text-manual", Icon: ShieldCheck },
  ok: { box: "border-[#bfe0cd] bg-[#eff8f3]", title: "text-pass", Icon: ShieldCheck },
} as const;

/** Banners carry state that changes what someone can do. */
export function Banner({ tone = "info", title, children, action, className, role }: {
  tone?: keyof typeof BANNER; title?: ReactNode; children?: ReactNode; action?: ReactNode; className?: string; role?: string;
}) {
  const b = BANNER[tone];
  return (
    <div role={role} className={cn("flex items-start gap-3 rounded-lg border px-4 py-3 text-[13.5px] leading-relaxed", b.box, className)}>
      <b.Icon className={cn("mt-0.5 size-4 shrink-0", b.title)} />
      <div className="min-w-0 flex-1">
        {title && <span className={cn("font-semibold", b.title)}>{title} </span>}
        {children}
      </div>
      {action && <div className="flex shrink-0 items-center gap-2">{action}</div>}
    </div>
  );
}

/** What a new company's case should expect: how the readers did on RHPs they had not seen (evaluation-report.md §5.1). */
export function ScopeNote() {
  return (
    <Banner tone="info" title="Prototype scope.">
      On 59 RHPs the readers had never seen, 86% of the printed values were read correctly and 0.6% wrongly. Expect
      some fields marked Not available and more exceptions to review: the system flags what it cannot read instead of
      guessing. SME issues read less well, and banks and lenders are not tested. The two AI-written IC Note sections
      (Competitive strengths, Key risks) are written only when a live AI model is configured, and only from Public
      documents.
    </Banner>
  );
}

export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === "version_conflict") return "Someone else changed this record. It has been reloaded; check it and try again.";
    if (e.status === 403) return `Not allowed for the current user: ${e.message}`;
    return e.message;
  }
  return e instanceof Error ? e.message : "Something went wrong";
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  if (error instanceof ApiError && error.code === "approval_blocked") return <Blockers items={(error.details?.blockers ?? []) as ApprovalBlocker[]} />;
  return <Banner role="alert" tone="error">{errorText(error)}</Banner>;
}

/** Everything that stops a case from being approved, as the API lists it. */
function Blockers({ items }: { items: ApprovalBlocker[] }) {
  return (
    <Banner role="alert" tone="error" title="The case cannot be approved yet." className="max-h-72 overflow-auto">
      {items.map((b) => (
        <div key={b.code} className="mt-1">
          <p>{b.message}</p>
          {b.items.length > 0 && <ul className="list-disc pl-5 text-xs">{b.items.map((i) => <li key={i.id}>{i.label}</li>)}</ul>}
        </div>
      ))}
    </Banner>
  );
}

/** Use before reading query data: `if (!q.data) return <Pending q={q} />`. Skeletons keep the layout still. */
export function Pending({ q }: { q: { error: unknown; refetch: () => unknown } }) {
  if (!q.error) {
    return (
      <div className="space-y-3" aria-busy="true" aria-label="Loading">
        <Skeleton className="h-8 w-64 bg-ink-150" />
        <Skeleton className="h-4 w-96 bg-ink-150" />
        <Skeleton className="h-40 w-full bg-ink-150" />
      </div>
    );
  }
  return (
    <div className="space-y-2">
      <ErrorNote error={q.error} />
      <Button variant="outline" size="sm" onClick={() => q.refetch()}>Try again</Button>
    </div>
  );
}

export function PageHeader({ title, sub, children, extra }: { title: ReactNode; sub?: ReactNode; children?: ReactNode; extra?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 pb-1">
      <div className="min-w-0 max-w-3xl">
        <div className="flex flex-wrap items-baseline gap-x-3">
          <h2 className="text-[26px] leading-[34px]">{title}</h2>
          {extra}
        </div>
        {sub && <p className="mt-1 text-[13.5px] text-ink-600">{sub}</p>}
      </div>
      <div className="flex flex-wrap items-center gap-2">{children}</div>
    </header>
  );
}

/** A white card with a titled header row: "Documents 8  Every file is fingerprinted…        [action]". */
export function SectionCard({ title, count, sub, action, children, className, bodyClassName, topRule }: {
  title?: ReactNode; count?: ReactNode; sub?: ReactNode; action?: ReactNode; children: ReactNode; className?: string;
  bodyClassName?: string; topRule?: string;
}) {
  return (
    <section className={cn("overflow-hidden rounded-lg border bg-card shadow-sm", topRule && "border-t-[3px]", topRule, className)}>
      {(title || action) && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b px-5 py-3.5">
          {title && <h3 className="text-[15px]">{title}</h3>}
          {count !== undefined && <Count n={count} />}
          {sub && <span className="text-[13px] text-ink-600">{sub}</span>}
          {action && <div className="ml-auto flex items-center gap-2">{action}</div>}
        </div>
      )}
      <div className={bodyClassName}>{children}</div>
    </section>
  );
}

/** A two-or-more option switch: "Consolidated | Standalone", "Open 42 | Resolved 0 | All". */
export function Segmented<T extends string>({ value, options, onChange, className }: {
  value: T; options: { value: T; label: ReactNode }[]; onChange: (v: T) => void; className?: string;
}) {
  return (
    <div role="tablist" className={cn("inline-flex h-[34px] items-center gap-0.5 rounded-md border border-ink-200 bg-ink-100 p-[3px]", className)}>
      {options.map((o) => (
        <button key={o.value} type="button" role="tab" aria-selected={value === o.value} onClick={() => onChange(o.value)}
          className={cn("inline-flex h-full items-center gap-1.5 rounded-[4px] px-2.5 text-[13px] whitespace-nowrap text-ink-600 hover:text-ink-950",
            value === o.value && "bg-card font-medium text-ink-950 shadow-sm")}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Initials in a round avatar. */
export const initials = (name: string) => name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();

export interface DialogField {
  name: string;
  label: string;
  initial?: string;
  multiline?: boolean;
  hint?: string;
  optional?: boolean;
  placeholder?: string;
}

/** Every write asks for its reason here. Stays open on error; closes on success. */
export function ActionDialog({ title, eyebrow, description, fields, submitLabel, onSubmit, onClose, footnote, children }: {
  title: string;
  eyebrow?: string;
  description?: ReactNode;
  fields: DialogField[];
  submitLabel: string;
  onSubmit: (values: Record<string, string>) => Promise<unknown>;
  onClose: () => void;
  footnote?: ReactNode;
  children?: ReactNode;
}) {
  const [values, setValues] = useState(() => Object.fromEntries(fields.map((f) => [f.name, f.initial ?? ""])));
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const complete = fields.every((f) => f.optional || values[f.name].trim());
  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await onSubmit(values);
      onClose();
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="gap-0 overflow-hidden p-0 sm:max-w-xl">
        <DialogHeader className="gap-1 px-6 pt-5 pb-4">
          {eyebrow && <span className="label-caps">{eyebrow}</span>}
          <DialogTitle className="font-heading text-[22px] font-normal">{title}</DialogTitle>
          <DialogDescription className="text-[13.5px] text-ink-600">{description}</DialogDescription>
        </DialogHeader>
        <div className="space-y-4 px-6 pb-5">
          {children}
          {fields.map((f) => (
            <label key={f.name} className="block space-y-1.5">
              <span className="text-[13.5px] font-semibold">{f.label}{!f.optional && f.label === "Reason" ? " (required)" : ""}</span>
              {f.multiline
                ? <Textarea className="min-h-20 bg-card text-[13.5px] focus-visible:border-cobalt-600 focus-visible:ring-cobalt-200" placeholder={f.placeholder} value={values[f.name]} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
                : <input className={inputClass} placeholder={f.placeholder} value={values[f.name]} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />}
              {f.hint && <span className="block text-xs text-ink-500">{f.hint}</span>}
            </label>
          ))}
          <ErrorNote error={error} />
        </div>
        <DialogFooter className="flex-row items-center border-t bg-ink-50 px-6 py-3.5 sm:justify-between">
          <span className="hidden text-xs text-ink-500 sm:block">{footnote ?? "Written to the audit trail with the reason."}</span>
          <div className="flex gap-2">
            <Button variant="outline" onClick={onClose}>Cancel</Button>
            <Button disabled={!complete || busy} onClick={submit}>{busy ? "Saving…" : submitLabel}</Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function SourceDialog({ citation, onClose }: { citation: Citation | null; onClose: () => void }) {
  return (
    <Dialog open={!!citation} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[92vh] overflow-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle className="font-heading text-xl font-normal">Source page</DialogTitle>
          <DialogDescription>The cited value is outlined.</DialogDescription>
        </DialogHeader>
        <PdfViewer citation={citation} />
      </DialogContent>
    </Dialog>
  );
}

/** "Not available", shown in italics, never blank. */
export function NotAvailable({ text = "Not available" }: { text?: string }) {
  return <span className="text-ink-400 italic">{text}</span>;
}

