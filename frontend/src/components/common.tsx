// Shared screen parts: page header, loading/error states, reason dialog, source-page dialog, file helpers.
import { type ReactNode, useState } from "react";

import { ApiError } from "@/api/client";
import type { ApprovalBlocker, Citation, DocType } from "@/api/types";
import { PdfViewer } from "@/components/PdfViewer";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";

export const inputClass = "w-full rounded-md border border-input bg-card px-3 py-2 text-sm";
export const ist = (iso: string) => new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" });
/** Document types as a reader names them; the API value stays the code. */
export const DOC_TYPE_LABEL: Record<DocType, string> = {
  rhp: "RHP", drhp: "DRHP", rhp_addendum: "RHP addendum", anchor_filing: "Anchor allocation filing",
  price_band_ad_en: "Price band ad (English)", price_band_ad_hi: "Price band ad (Hindi)", official_filing: "Official filing",
  investment_policy: "Bank investment policy", exposure_summary: "Bank exposure summary", approved_snapshot: "Market data snapshot",
  rating_rationale: "Credit rating rationale", template: "IC Note template", previous_note: "Previous IC Note (format only)",
};
export const pageName = (c: Citation) => (c.page_label ? `p. ${c.page_label}` : `PDF page ${c.page_index + 1}`);

/** What a new company's case should expect: the readers are validated on one RHP so far (evaluation-report.md §5.1). */
export function ScopeNote() {
  return (
    <div className="rounded-md border border-sky-200 bg-sky-50 px-3 py-2 text-xs leading-relaxed text-sky-950">
      <span className="font-semibold">Prototype scope.</span> The document readers are validated on one RHP (Tonbo
      Imaging). Another company's RHP goes through the same rules, so expect more fields marked Not available and more
      exceptions to review: the system flags what it cannot read instead of guessing. The two AI-written IC Note
      sections (Competitive strengths, Key risks) are written only when a live AI model is configured, and only from
      Public documents. Reading more RHP layouts is the next step on the roadmap.
    </div>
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
  return <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">{errorText(error)}</p>;
}

/** Everything that stops a case from being approved, as the API lists it. */
function Blockers({ items }: { items: ApprovalBlocker[] }) {
  return (
    <div role="alert" className="max-h-72 space-y-2 overflow-auto rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
      <p className="font-medium">The case cannot be approved yet</p>
      {items.map((b) => (
        <div key={b.code}>
          <p>{b.message}</p>
          {b.items.length > 0 && <ul className="list-disc pl-5 text-xs">{b.items.map((i) => <li key={i.id}>{i.label}</li>)}</ul>}
        </div>
      ))}
    </div>
  );
}

/** Use before reading query data: `if (!q.data) return <Pending q={q} />`. */
export function Pending({ q }: { q: { error: unknown; refetch: () => unknown } }) {
  if (!q.error) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  return (
    <div className="space-y-2">
      <ErrorNote error={q.error} />
      <Button variant="outline" size="sm" onClick={() => q.refetch()}>Try again</Button>
    </div>
  );
}

export function PageHeader({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-3 pb-1">
      <div>
        <h2 className="text-xl">{title}</h2>
        {sub && <p className="mt-0.5 text-sm text-muted-foreground">{sub}</p>}
      </div>
      <div className="flex flex-wrap items-center gap-2">{children}</div>
    </header>
  );
}

export interface DialogField {
  name: string;
  label: string;
  initial?: string;
  multiline?: boolean;
  hint?: string;
  optional?: boolean;
}

/** Every write asks for its reason here. Stays open on error; closes on success. */
export function ActionDialog({ title, description, fields, submitLabel, onSubmit, onClose }: {
  title: string;
  description?: ReactNode;
  fields: DialogField[];
  submitLabel: string;
  onSubmit: (values: Record<string, string>) => Promise<unknown>;
  onClose: () => void;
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
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {fields.map((f) => (
          <label key={f.name} className="space-y-1 text-sm font-medium">
            <span>{f.label}</span>
            {f.multiline
              ? <Textarea value={values[f.name]} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
              : <input className={inputClass} value={values[f.name]} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />}
            {f.hint && <span className="block text-xs font-normal text-muted-foreground">{f.hint}</span>}
          </label>
        ))}
        <ErrorNote error={error} />
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button disabled={!complete || busy} onClick={submit}>{busy ? "Saving…" : submitLabel}</Button>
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
          <DialogTitle>Source page</DialogTitle>
          <DialogDescription>The cited value is outlined.</DialogDescription>
        </DialogHeader>
        <PdfViewer citation={citation} />
      </DialogContent>
    </Dialog>
  );
}
