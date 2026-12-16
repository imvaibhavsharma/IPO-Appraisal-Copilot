// Case list and new case: every case the user may read, newest first. An Analyst creates a case here; documents
// are then uploaded and the run started on the new case's Overview.
import { type FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { USE_MOCKS } from "@/api/client";
import { useCases, useCreateCase, useMe } from "@/api/hooks";
import type { CreateCaseRequest } from "@/api/types";
import { ErrorNote, inputClass, ist, PageHeader, Pending, UserPicker } from "@/components/common";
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
      <CardHeader><CardTitle>New case</CardTitle></CardHeader>
      <CardContent>
        <form onSubmit={submit} className="grid gap-3 text-sm md:grid-cols-2">
          <label className="space-y-1 md:col-span-2">
            <span>Company name</span>
            <input className={inputClass} name="issuer_name" required maxLength={200} placeholder="As printed on the RHP cover" />
          </label>
          <label className="space-y-1">
            <span>IPO type</span>
            <select className={inputClass} name="ipo_type" defaultValue="Mainboard">
              <option>Mainboard</option><option>SME</option>
            </select>
          </label>
          <label className="space-y-1">
            <span>Issue type</span>
            <select className={inputClass} name="issue_type" defaultValue="">
              <option value="">Not known yet</option>
              {Object.entries(ISSUE_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label className="space-y-1 md:col-span-2">
            <span>Appraisal as of (India time)</span>
            <input className={inputClass} type="datetime-local" name="appraisal_as_of" required defaultValue={nowIst()} />
            <span className="block text-xs text-muted-foreground">Documents and data published after this time are left out of the appraisal.</span>
          </label>
          <div className="flex flex-wrap items-center gap-2 md:col-span-2">
            <Button size="sm" type="submit" disabled={create.isPending}>{create.isPending ? "Creating…" : "Create case"}</Button>
            <Button size="sm" type="button" variant="outline" onClick={onCancel}>Cancel</Button>
            <span className="text-xs text-muted-foreground">Next: upload the RHP and the other documents on the case's Overview, then Run.</span>
          </div>
          <div className="md:col-span-2"><ErrorNote error={create.error} /></div>
        </form>
      </CardContent>
    </Card>
  );
}

export default function Cases() {
  const q = useCases();
  const me = useMe();
  const [adding, setAdding] = useState(false);
  const analyst = me.data?.user.role === "Analyst";
  return (
    <div className="mx-auto max-w-6xl space-y-6 p-4 md:p-6">
      <PageHeader title="IPO cases" sub="Each case is one IPO appraisal. The system drafts; a human reviews and approves.">
        {me.data && <span className="text-xs text-muted-foreground">{me.data.user.name} · {me.data.user.role}</span>}
        {!USE_MOCKS && <UserPicker className="w-44" />}
        {!adding && (
          <Button size="sm" disabled={!analyst} onClick={() => setAdding(true)}
            title={analyst ? undefined : "Only an Analyst can create a case"}>New case</Button>
        )}
      </PageHeader>
      {me.data && !analyst && <p className="text-xs text-muted-foreground">Only an Analyst can create a case. Switch to Demo Analyst to add one.</p>}

      {adding && <NewCaseForm onCancel={() => setAdding(false)} />}

      {!q.data ? <Pending q={q} /> : q.data.items.length === 0 ? (
        <p className="text-sm text-muted-foreground">No cases yet. An Analyst creates one with New case.</p>
      ) : (
        <Table>
          <TableHeader><TableRow>
            <TableHead>Company</TableHead><TableHead>IPO</TableHead><TableHead>As of (IST)</TableHead><TableHead>State</TableHead>
            <TableHead>Conclusion</TableHead><TableHead>Blocking open</TableHead><TableHead>Updated (IST)</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {q.data.items.map((c) => (
              <TableRow key={c.case_id}>
                <TableCell><Link className="font-medium underline" to={`/cases/${c.case_id}/overview`}>{c.issuer_name}</Link></TableCell>
                <TableCell>{c.ipo_type}{c.issue_type ? ` · ${ISSUE_LABEL[c.issue_type]}` : ""}</TableCell>
                <TableCell>{ist(c.appraisal_as_of)}</TableCell>
                <TableCell><StatusBadge status={c.state} /></TableCell>
                <TableCell>{c.conclusion}</TableCell>
                <TableCell>{c.open_blocking}</TableCell>
                <TableCell>{ist(c.updated_at)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}
