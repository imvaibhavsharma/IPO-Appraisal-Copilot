// Case list and new case: every case the user may read, newest first. An Analyst creates a case here; documents
// are then uploaded and the run started on the new case's Overview.
import { type FormEvent, type ReactNode, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Briefcase, ChevronRight, Eye, History, Plus, Search, Sparkles, UserCheck } from "lucide-react";

import { useCases, useCreateCase, useMe } from "@/api/hooks";
import type { CaseSummary, CreateCaseRequest } from "@/api/types";
import { Frame, SideGroup, SideLink } from "@/components/AppShell";
import { BlocksChip, ErrorNote, inputClass, ISSUE, istShort, PageHeader, Pending, ScopeNote, SectionCard } from "@/components/common";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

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
    <label className={cn("block space-y-1.5", wide && "md:col-span-2")}>
      <span className="text-[13.5px] font-semibold">{label}</span>
      {children}
      {hint && <span className="block text-xs text-ink-500">{hint}</span>}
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
    <SectionCard title="New case" sub="One case is one IPO. After creating it you upload the documents and start the analysis.">
      <form onSubmit={submit} className="grid gap-4 p-5 md:grid-cols-2">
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
            {Object.entries(ISSUE).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </Field>
        <Field label="Appraisal as of (India time)" hint="Documents and data published after this time are left out of the appraisal." wide>
          <input className={inputClass} type="datetime-local" name="appraisal_as_of" required defaultValue={nowIst()} />
        </Field>
        <div className="flex flex-wrap items-center gap-2 md:col-span-2">
          <Button type="submit" disabled={create.isPending}>{create.isPending ? "Creating…" : "Create case"}</Button>
          <Button type="button" variant="outline" onClick={onCancel}>Cancel</Button>
          <span className="text-xs text-ink-500">Next: upload the RHP and the other documents on the case's Overview, then Run.</span>
        </div>
        <div className="md:col-span-2"><ErrorNote error={create.error} /></div>
      </form>
    </SectionCard>
  );
}

function Summary({ items }: { items: CaseSummary[] }) {
  const count = (state: string) => items.filter((c) => c.state === state).length;
  const blocking = items.reduce((n, c) => n + c.open_blocking, 0);
  const tiles: [string, number, string, string?][] = [
    ["Cases", items.length, "Not archived"],
    ["In review", count("In review"), "Waiting for a reviewer", "text-cobalt-600"],
    ["Approved", count("Approved"), "Signed off, read-only"],
    ["Blocking items open", blocking, "Across all cases", blocking ? "text-fail" : undefined],
  ];
  return (
    <div className="grid overflow-hidden rounded-lg border bg-card shadow-sm sm:grid-cols-2 lg:grid-cols-4">
      {tiles.map(([label, n, note, tone], i) => (
        <div key={label} className={cn("px-5 py-4", i > 0 && "border-t sm:border-t-0 lg:border-l", i === 2 && "sm:border-t lg:border-t-0", i === 3 && "sm:border-t sm:border-l lg:border-t-0")}>
          <div className="label-caps">{label}</div>
          <div className="mt-1 flex items-center gap-2">
            <span className={cn("font-heading text-[36px] leading-[44px]", tone)}>{n}</span>
            {label === "Blocking items open" && n > 0 && <BlocksChip text="Block approval" />}
          </div>
          {items.length > 0 && <div className="text-[13px] text-ink-500">{note}</div>}
        </div>
      ))}
    </div>
  );
}

const STEPS = [
  ["01", "Create the case", "Company, IPO type and the appraisal date."],
  ["02", "Add documents", "RHP, price band ads, anchor filings and bank files."],
  ["03", "Run and review", "About 5 to 9 minutes for an RHP, then you review."],
];

function Empty({ analyst, onNew, onArchived, archived }: { analyst: boolean; onNew: () => void; onArchived: () => void; archived: number }) {
  return (
    <section className="rounded-lg border bg-card px-6 py-14 text-center shadow-sm">
      <h2 className="text-[26px]">Start your first appraisal</h2>
      <p className="mx-auto mt-2 max-w-xl text-[14px] text-ink-600">
        Create a case for an upcoming IPO, add its RHP, and the system drafts a cited, policy-checked first version for your review.
      </p>
      <div className="mt-5 flex justify-center gap-2">
        {analyst && <Button onClick={onNew}><Plus />New case</Button>}
        {archived > 0 && <Button variant="outline" onClick={onArchived}><Eye />Show archived</Button>}
      </div>
      <div className="mx-auto mt-10 grid max-w-3xl gap-3 text-left sm:grid-cols-3">
        {STEPS.map(([n, t, d]) => (
          <div key={n} className="rounded-lg border px-4 py-3.5">
            <div className="font-mono text-xs font-medium text-cobalt-600">{n}</div>
            <div className="mt-1 text-[14px] font-semibold">{t}</div>
            <div className="text-[13px] text-ink-600">{d}</div>
          </div>
        ))}
      </div>
    </section>
  );
}

const EXPLAIN = [
  [Sparkles, "The system drafts", "AI reads the filings; code computes every metric; rules test the bank's policy."],
  [UserCheck, "People decide", "A reviewer confirms facts and conflicts. A second reviewer approves. The IC records any deviation."],
  [History, "Everything is kept", "Every change is written to a hash-chained audit trail. Re-runs add versions and never overwrite."],
] as const;

export default function Cases() {
  const q = useCases();
  const me = useMe();
  const [adding, setAdding] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  const [search, setSearch] = useState("");
  const [state, setState] = useState("");
  const [conclusion, setConclusion] = useState("");
  const analyst = me.data?.user.role === "Analyst";
  const all = q.data?.items ?? [];
  const live = all.filter((c) => c.state !== "Archived");
  const archived = all.length - live.length;
  const rows = all.filter((c) => (showArchived || c.state !== "Archived")
    && (!state || c.state === state) && (!conclusion || c.conclusion === conclusion)
    && c.issuer_name.toLowerCase().includes(search.trim().toLowerCase()));
  const states = [...new Set(all.map((c) => c.state))];
  const conclusions = [...new Set(all.map((c) => c.conclusion))];

  return (
    <Frame crumbs={["IPO cases"]} nav={(
      <>
        <SideGroup label="Workspace">
          <SideLink to="/" end icon={Briefcase} label="IPO cases" count={q.data ? live.length : undefined} />
        </SideGroup>
        {live.length > 0 && (
          <SideGroup label="Recent">
            {live.slice(0, 6).map((c) => (
              <Link key={c.case_id} to={`/cases/${c.case_id}/overview`}
                className="flex h-[34px] items-center gap-2.5 rounded-md px-2.5 text-[14px] text-ink-700 no-underline hover:bg-ink-100">
                <span className="size-1.5 shrink-0 rounded-full bg-cobalt-600" /><span className="truncate">{c.issuer_name}</span>
              </Link>
            ))}
          </SideGroup>
        )}
      </>
    )}>
      <main className="w-full max-w-[1500px] flex-1 space-y-6 px-5 py-7 md:px-8">
        <PageHeader title={<span className="text-[32px] leading-10">IPO cases</span>} sub="Each case is one IPO appraisal. The system drafts; a person reviews and approves.">
          {!adding && (
            <Button size="lg" disabled={!analyst} onClick={() => setAdding(true)} title={analyst ? undefined : "Only an Analyst can create a case"}>
              <Plus />New case
            </Button>
          )}
        </PageHeader>
        {me.data && !analyst && (
          <p className="text-xs text-ink-500">Only an Analyst can create a case. Switch to Demo Analyst from your name in the sidebar to add one.</p>
        )}

        {adding && <NewCaseForm onCancel={() => setAdding(false)} />}

        {!q.data ? <Pending q={q} /> : (
          <>
            <Summary items={live} />
            {all.length === 0 || (live.length === 0 && !showArchived) ? (
              <Empty analyst={analyst && !adding} onNew={() => setAdding(true)} onArchived={() => setShowArchived(true)} archived={archived} />
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative w-full max-w-[300px]">
                    <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-400" />
                    <input className={cn(inputClass, "pl-9")} placeholder="Search company" value={search} onChange={(e) => setSearch(e.target.value)} />
                  </div>
                  <select aria-label="State" className={cn(inputClass, "w-auto")} value={state} onChange={(e) => setState(e.target.value)}>
                    <option value="">State: any</option>
                    {states.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                  <select aria-label="Conclusion" className={cn(inputClass, "w-auto")} value={conclusion} onChange={(e) => setConclusion(e.target.value)}>
                    <option value="">Conclusion: any</option>
                    {conclusions.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                  <span className="ml-auto text-[13.5px] text-ink-500">{rows.length} shown{archived ? ` · ${archived} archived` : ""}</span>
                  <label className="flex items-center gap-2 text-[13.5px]">
                    <input type="checkbox" className="size-4 accent-ink-950" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
                    Show archived
                  </label>
                </div>
                <div className="overflow-hidden rounded-lg border bg-card shadow-sm">
                  <Table>
                    <TableHeader><TableRow>
                      <TableHead>Company</TableHead><TableHead>IPO</TableHead><TableHead>Appraisal as of</TableHead>
                      <TableHead>State</TableHead><TableHead>Conclusion</TableHead><TableHead className="text-right">Blocking</TableHead>
                      <TableHead>Last updated</TableHead><TableHead />
                    </TableRow></TableHeader>
                    <TableBody>
                      {rows.map((c) => (
                        <TableRow key={c.case_id} className={cn("h-[72px]", c.state === "Archived" && "text-ink-500")}>
                          <TableCell className="whitespace-normal">
                            <Link to={`/cases/${c.case_id}/overview`} className="flex items-center gap-3 no-underline">
                              <span className="grid size-8 shrink-0 place-items-center rounded-md border bg-ink-50 font-heading text-[15px]">{c.issuer_name[0]}</span>
                              <span className="font-semibold text-ink-950 hover:underline">{c.issuer_name}</span>
                            </Link>
                          </TableCell>
                          <TableCell className="whitespace-normal">{c.ipo_type}{c.issue_type ? <span className="block text-[13px] text-ink-500">{ISSUE[c.issue_type]}</span> : null}</TableCell>
                          <TableCell className="whitespace-normal">{istShort(c.appraisal_as_of)} IST</TableCell>
                          <TableCell><StatusBadge status={c.state} /></TableCell>
                          <TableCell><StatusBadge status={c.conclusion} className="bg-transparent px-0" /></TableCell>
                          <TableCell className={cn("text-right font-medium", c.open_blocking ? "text-fail" : "text-ink-500")}>{c.open_blocking}</TableCell>
                          <TableCell className="whitespace-normal text-ink-600">{istShort(c.updated_at)}</TableCell>
                          <TableCell className="text-right">
                            <Button asChild size="sm" variant="outline">
                              <Link to={`/cases/${c.case_id}/overview`} className="no-underline">Open<ChevronRight /></Link>
                            </Button>
                          </TableCell>
                        </TableRow>
                      ))}
                      {rows.length === 0 && (
                        <TableRow><TableCell colSpan={8} className="py-8 text-center text-ink-500">No case matches these filters.</TableCell></TableRow>
                      )}
                    </TableBody>
                  </Table>
                </div>
                <div className="grid gap-4 md:grid-cols-3">
                  {EXPLAIN.map(([Icon, title, text]) => (
                    <div key={title} className="rounded-lg bg-ink-100 px-5 py-4">
                      <p className="flex items-center gap-2 text-[14.5px] font-semibold"><Icon className="size-4" />{title}</p>
                      <p className="mt-1.5 text-[13.5px] text-ink-600">{text}</p>
                    </div>
                  ))}
                </div>
              </>
            )}
          </>
        )}
      </main>
    </Frame>
  );
}
