// Case list and new case: every case the user may read, newest first. An Analyst creates a case here; documents
// are then uploaded and the run started on the new case's Overview.
import { type FormEvent, type ReactNode, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ChevronRight, FolderOpen, Plus } from "lucide-react";

import { useCases, useCreateCase, useMe } from "@/api/hooks";
import type { CaseSummary, CreateCaseRequest } from "@/api/types";
import { Footer, TopBar } from "@/components/AppShell";
import { ErrorNote, inputClass, ist, PageHeader, Pending, ScopeNote } from "@/components/common";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const ISSUE_LABEL = { fresh: "Fresh issue", ofs: "Offer for sale", both: "Fresh issue and offer for sale" } as const;

/** A datetime-local value typed in India time ("2026-12-16T10:30"), as the zoned time the API requires. */
export function istToIso(local: string): string {
  return `${local.length === 16 ? `${local}:00` : local}+05:30`;
}

/** The current time in India, in the datetime-local format. */
function nowIst(): string {
  return new Date(Date.now() + 330 * 60_000).toISOString().slice(0, 16);
}

function Field({ label, hint, children, wide }: { label: string; hint?: string; children: ReactNode; wide?: boolean }) {
  return (
    <label className={`space-y-1 ${wide ? "md:col-span-2" : ""}`}>
      <span className="text-sm font-medium">{label}</span>
      {children}
      {hint && <span className="block text-xs text-muted-foreground">{hint}</span>}
    </label>
  );
}

function NewCaseForm({ onCancel }: { onCancel: () => void }) {
  const create = useCreateCase();
  const navigate = useNavigate();
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const issue = String(f.get("issue_type") ?? "");
    const body: CreateCaseRequest = {
      issuer_name: String(f.get("issuer_name") ?? "").trim(),
      ipo_type: f.get("ipo_type") === "SME" ? "SME" : "Mainboard",
      appraisal_as_of: istToIso(String(f.get("appraisal_as_of"))),
      ...(issue ? { issue_type: issue as CreateCaseRequest["issue_type"] } : {}),
    };
    create.mutate(body, { onSuccess: (c) => navigate(`/cases/${c.case_id}/overview`) });
  };
  return (
    <Card>
      <CardHeader className="border-b">
        <CardTitle>New case</CardTitle>
        <p className="text-sm text-muted-foreground">One case is one IPO. After creating it you upload the documents and start the analysis.</p>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="grid gap-4 md:grid-cols-2">
          <div className="md:col-span-2"><ScopeNote /></div>
          <Field label="Company name" wide>
            <input className={inputClass} name="issuer_name" required maxLength={200} placeholder="As printed on the RHP cover" />
          </Field>
          <Field label="IPO type">
            <select className={inputClass} name="ipo_type" defaultValue="Mainboard">
              <option>Mainboard</option><option>SME</option>
            </select>
          </Field>
          <Field label="Issue type">
            <select className={inputClass} name="issue_type" defaultValue="">
              <option value="">Not known yet</option>
              {Object.entries(ISSUE_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </Field>
          <Field label="Appraisal as of (India time)" hint="Documents and data published after this time are left out of the appraisal." wide>
            <input className={inputClass} type="datetime-local" name="appraisal_as_of" required defaultValue={nowIst()} />
          </Field>
          <div className="flex flex-wrap items-center gap-2 md:col-span-2">
            <Button type="submit" disabled={create.isPending}>{create.isPending ? "Creating…" : "Create case"}</Button>
            <Button type="button" variant="outline" onClick={onCancel}>Cancel</Button>
            <span className="text-xs text-muted-foreground">Next: upload the RHP and the other documents on the case's Overview, then Run.</span>
          </div>
          <div className="md:col-span-2"><ErrorNote error={create.error} /></div>
        </form>
      </CardContent>
    </Card>
  );
}

function Tile({ label, value, note }: { label: string; value: ReactNode; note?: string }) {
  return (
    <Card className="gap-1 px-5 py-4">
      <span className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{label}</span>
      <span className="text-2xl font-semibold">{value}</span>
      {note && <span className="text-xs text-muted-foreground">{note}</span>}
    </Card>
  );
}

const visible = (items: CaseSummary[], archived: boolean) => items.filter((c) => archived || c.state !== "Archived");
const archivedCount = (items: CaseSummary[]) => items.filter((c) => c.state === "Archived").length;

function Summary({ items }: { items: CaseSummary[] }) {
  const count = (state: string) => items.filter((c) => c.state === state).length;
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <Tile label="Cases" value={items.length} />
      <Tile label="In review" value={count("In review")} note="Waiting for a reviewer" />
      <Tile label="Approved" value={count("Approved")} note="Signed off, read-only" />
      <Tile label="Blocking items open" value={items.reduce((n, c) => n + c.open_blocking, 0)} note="Across all cases" />
    </div>
  );
}

export default function Cases() {
  const q = useCases();
  const me = useMe();
  const [adding, setAdding] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  const analyst = me.data?.user.role === "Analyst";
  return (
    <div className="flex min-h-screen flex-col">
      <TopBar />
      <main className="mx-auto w-full max-w-7xl flex-1 space-y-6 p-4 md:p-8">
        <PageHeader title="IPO cases" sub="Each case is one IPO appraisal. The system drafts; a human reviews and approves.">
          {!adding && (
            <Button disabled={!analyst} onClick={() => setAdding(true)} title={analyst ? undefined : "Only an Analyst can create a case"}>
              <Plus />New case
            </Button>
          )}
        </PageHeader>
        {me.data && !analyst && (
          <p className="text-xs text-muted-foreground">Only an Analyst can create a case. Switch to Demo Analyst in the top bar to add one.</p>
        )}

        {adding && <NewCaseForm onCancel={() => setAdding(false)} />}

        {!q.data ? <Pending q={q} /> : (
          <>
            <Summary items={q.data.items.filter((c) => c.state !== "Archived")} />
            <div className="flex items-center justify-between gap-2 text-sm">
              <span className="text-muted-foreground">
                {visible(q.data.items, showArchived).length} shown{archivedCount(q.data.items) ? ` · ${archivedCount(q.data.items)} archived` : ""}
              </span>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
                Show archived
              </label>
            </div>
            {visible(q.data.items, showArchived).length === 0 ? (
              <Card className="items-center py-12 text-center">
                <FolderOpen className="size-10 text-muted-foreground" />
                <p className="font-medium">No cases yet</p>
                <p className="text-sm text-muted-foreground">An Analyst creates the first one with New case.</p>
              </Card>
            ) : (
              <Table>
                <TableHeader><TableRow>
                  <TableHead>Company</TableHead><TableHead>IPO</TableHead><TableHead>Appraisal as of (IST)</TableHead>
                  <TableHead>State</TableHead><TableHead>Conclusion</TableHead><TableHead className="text-right">Blocking open</TableHead>
                  <TableHead>Last updated (IST)</TableHead><TableHead />
                </TableRow></TableHeader>
                <TableBody>
                  {visible(q.data.items, showArchived).map((c) => (
                    <TableRow key={c.case_id} className={c.state === "Archived" ? "text-muted-foreground" : undefined}>
                      <TableCell className="whitespace-normal"><Link className="font-medium text-brand-ink hover:underline" to={`/cases/${c.case_id}/overview`}>{c.issuer_name}</Link></TableCell>
                      <TableCell className="whitespace-normal">{c.ipo_type}{c.issue_type ? <span className="block text-xs text-muted-foreground">{ISSUE_LABEL[c.issue_type]}</span> : null}</TableCell>
                      <TableCell className="whitespace-normal">{ist(c.appraisal_as_of)}</TableCell>
                      <TableCell><StatusBadge status={c.state} /></TableCell>
                      <TableCell><StatusBadge status={c.conclusion} /></TableCell>
                      <TableCell className="text-right">{c.open_blocking}</TableCell>
                      <TableCell className="whitespace-normal text-muted-foreground">{ist(c.updated_at)}</TableCell>
                      <TableCell className="text-right">
                        <Link to={`/cases/${c.case_id}/overview`} className="inline-flex items-center gap-1 text-sm text-brand-violet hover:underline">
                          Open<ChevronRight className="size-4" />
                        </Link>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </>
        )}
      </main>
      <Footer />
    </div>
  );
}
