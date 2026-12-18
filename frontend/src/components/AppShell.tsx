// Site frame shared by every screen: top bar (product mark, signed-in user, switch or sign out), footer, and the
// demo sign-in page shown until a demo user is chosen (docs/api-contract.md §1: the X-Demo-User header).
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Briefcase, ClipboardCheck, Landmark, LogOut, ShieldCheck, UserRound } from "lucide-react";

import { DEMO_USERS, demoUser, setDemoUser, USE_MOCKS } from "@/api/client";
import { useMe } from "@/api/hooks";

/** What each seeded demo user does, in the order a case moves through them (maker, checker, approver, committee). */
const ROLE_CARDS = [
  { name: "Demo Analyst", icon: Briefcase, what: "Prepares the case: creates it, uploads the IPO documents, runs the analysis and generates the drafts." },
  { name: "Demo Reviewer", icon: ShieldCheck, what: "Checks the work: resolves conflicts, decides what the system will not, confirms the policy version." },
  { name: "Second Reviewer", icon: ClipboardCheck, what: "Gives the final sign-off: approves each IC Note section, then the case. Cannot approve their own work." },
  { name: "IC Member", icon: Landmark, what: "Investment Committee: reads the note and records an approved deviation when a policy rule fails." },
];

const initials = (name: string) => name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();

export function BrandMark({ inverted = false }: { inverted?: boolean }) {
  return (
    <Link to="/" className="flex items-center gap-2.5 no-underline">
      <span className={`grid size-8 place-items-center rounded-md font-brand text-sm font-bold ${inverted ? "bg-white text-brand-ink" : "bg-brand-ink text-white"}`}>IA</span>
      <span className="leading-tight">
        <span className={`block font-brand text-[15px] font-semibold ${inverted ? "text-white" : "text-brand-ink"}`}>IPO Appraisal Copilot</span>
        <span className={`block text-[11px] ${inverted ? "text-white/60" : "text-muted-foreground"}`}>DCM desk · IPO investment appraisal</span>
      </span>
    </Link>
  );
}

/** The signed-in user, with a switch for the demo roles and sign out. */
export function UserMenu() {
  const me = useMe();
  if (USE_MOCKS) return <span className="rounded border px-2 py-1 text-xs text-muted-foreground">Mock data (illustrative)</span>;
  const u = me.data?.user;
  return (
    <div className="flex items-center gap-3">
      <span className="grid size-8 place-items-center rounded-full bg-accent text-xs font-semibold text-brand-violet">
        {u ? initials(u.name) : <UserRound className="size-4" />}
      </span>
      <span className="hidden leading-tight sm:block">
        <span className="block text-sm font-medium">{u?.name ?? (me.error ? "Not signed in" : "…")}</span>
        <span className="block text-xs text-muted-foreground">{u ? `${u.role} · ${u.clearance} access` : ""}</span>
      </span>
      <select aria-label="Demo user" value={demoUser()} onChange={(e) => setDemoUser(e.target.value)}
        className="rounded-md border bg-card px-2 py-1.5 text-xs" title="Switch demo user">
        <option value="" disabled>Switch user</option>
        {DEMO_USERS.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
      </select>
      <button type="button" onClick={() => setDemoUser("")} title="Sign out"
        className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground">
        <LogOut className="size-4" /><span className="sr-only">Sign out</span>
      </button>
    </div>
  );
}

export function TopBar({ children }: { children?: ReactNode }) {
  return (
    <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-4 border-b bg-card/95 px-4 backdrop-blur md:px-6">
      <div className="flex min-w-0 items-center gap-6">
        <BrandMark />
        {children}
      </div>
      <UserMenu />
    </header>
  );
}

export function Footer() {
  return (
    <footer className="mt-10 border-t px-4 py-5 text-xs text-muted-foreground md:px-6">
      <div className="flex flex-wrap justify-between gap-2">
        <span>IPO Appraisal Copilot drafts the IPO Working and IC Note for human review. It never recommends or decides.</span>
        <span>Prototype by Team Cipher · Simulated data: the bank's figures in this demo are simulated; the IPO figures are from the RHP</span>
      </div>
    </footer>
  );
}

/** Shown until a demo user is chosen: the four roles, each with what it does. */
export function SignIn() {
  return (
    <div className="flex min-h-screen flex-col bg-brand-paper">
      <div className="grid flex-1 md:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <section className="flex flex-col justify-between bg-brand-ink p-8 text-white md:p-12">
          <BrandMark inverted />
          <div className="my-10 max-w-md space-y-4">
            <h1 className="text-3xl leading-tight text-white">A cited, policy-checked first draft of every IPO appraisal.</h1>
            <p className="text-sm text-white/75">
              Upload the RHP and the bank's files. The system reads them, computes every metric at both ends of the price band,
              checks the investment policy and drafts the IPO Working and IC Note. Every figure links to its source page.
              People review and approve.
            </p>
          </div>
          <ul className="space-y-1.5 text-xs text-white/60">
            <li>The AI extracts, code computes, rules decide, a human approves.</li>
            <li>No figure without a source. Disagreements are flagged, never silently picked.</li>
          </ul>
        </section>
        <section className="flex items-center justify-center p-6 md:p-12">
          <div className="w-full max-w-xl space-y-5">
            <div>
              <h2 className="text-2xl">Sign in</h2>
              <p className="text-sm text-muted-foreground">Prototype sign-in: choose the role you want to work as. You can switch later from the top bar.</p>
            </div>
            <div className="grid gap-3">
              {ROLE_CARDS.map((r) => {
                const user = DEMO_USERS.find((u) => u.name === r.name);
                if (!user) return null;
                return (
                  <button key={user.id} type="button" onClick={() => setDemoUser(user.id)}
                    className="flex items-start gap-4 rounded-lg border bg-card p-4 text-left shadow-[0_1px_2px_rgba(16,24,40,0.05)] transition hover:border-brand-violet hover:shadow-md">
                    <span className="grid size-10 shrink-0 place-items-center rounded-md bg-accent text-brand-violet"><r.icon className="size-5" /></span>
                    <span>
                      <span className="block font-medium">{r.name}</span>
                      <span className="block text-sm text-muted-foreground">{r.what}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </section>
      </div>
      <Footer />
    </div>
  );
}
