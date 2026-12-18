// Site frame shared by every screen: left sidebar (product mark, navigation, signed-in user with a switch for the demo
// roles and sign out), breadcrumb bar, footer, and the demo sign-in page shown until a demo user is chosen
// (docs/api-contract.md §1: the X-Demo-User header).
import { type ComponentType, type ReactNode, useEffect, useRef, useState } from "react";
import { Link, NavLink } from "react-router-dom";
import { ArrowRight, Check, ChevronDown, Lock, LogOut } from "lucide-react";

import { DEMO_USERS, demoUser, setDemoUser, USE_MOCKS } from "@/api/client";
import { useMe } from "@/api/hooks";
import { initials } from "@/components/common";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/** What each seeded demo user does, in the order a case moves through them (maker, checker, approver, committee). */
const ROLE_CARDS: { name: string; short?: string; tone: string; what: string }[] = [
  { name: "Demo Analyst", tone: "bg-ink-950 text-white", what: "Prepares the case: creates it, uploads the IPO documents, runs the analysis and generates the drafts." },
  { name: "Demo Reviewer", tone: "bg-cobalt-100 text-cobalt-700", what: "Checks the work: resolves conflicts, decides what the system will not, confirms the policy version." },
  { name: "Second Reviewer", tone: "bg-[#e3f1e9] text-pass", what: "Gives the final sign-off: approves each IC Note section, then the case. Cannot approve their own work." },
  { name: "IC Member", short: "IC", tone: "bg-[#efe9fa] text-manual", what: "Investment Committee: reads the note and records an approved deviation when a policy rule fails." },
];

export function BrandMark({ inverted = false, sub = "DCM desk · IPO appraisal" }: { inverted?: boolean; sub?: string }) {
  return (
    <Link to="/" className="flex items-center gap-2.5 no-underline">
      <span className={cn("grid size-8 place-items-center rounded-md font-heading text-[17px] italic",
        inverted ? "bg-white text-ink-950" : "bg-ink-950 text-white")}>IA</span>
      <span className="leading-tight">
        <span className={cn("block text-[14.5px] font-semibold", inverted ? "text-white" : "text-ink-950")}>IPO Appraisal Copilot</span>
        <span className={cn("block text-[11.5px]", inverted ? "text-white/55" : "text-ink-500")}>{sub}</span>
      </span>
    </Link>
  );
}

/** The signed-in user at the foot of the sidebar, with a menu to switch demo role or sign out. */
export function UserMenu() {
  const me = useMe();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  if (USE_MOCKS) return <div className="px-5 py-4 text-xs text-ink-500">Mock data (illustrative)</div>;
  const u = me.data?.user;
  return (
    <div ref={box} className="relative px-3 py-3">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="flex w-full items-center gap-3 rounded-md px-2 py-1.5 text-left hover:bg-ink-100">
        <span className="grid size-8 shrink-0 place-items-center rounded-full bg-ink-950 text-[11px] font-semibold text-white">
          {u ? initials(u.name) : "?"}
        </span>
        <span className="min-w-0 flex-1 leading-tight">
          <span className="block truncate text-[13.5px] font-semibold">{u?.name ?? (me.error ? "Not signed in" : "…")}</span>
          <span className="block truncate text-xs text-ink-500">{u ? `${u.role} · ${u.clearance} access` : ""}</span>
        </span>
        <ChevronDown className="size-4 text-ink-500" />
      </button>
      {open && (
        <div className="absolute right-3 bottom-full left-3 z-40 mb-1 overflow-hidden rounded-lg border bg-card py-1 shadow-lg">
          <p className="label-caps px-3 pt-2 pb-1">Switch role</p>
          {DEMO_USERS.map((x) => (
            <button key={x.id} type="button" onClick={() => setDemoUser(x.id)}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13.5px] hover:bg-ink-50">
              <span className="flex-1">{x.name}</span>{x.id === demoUser() && <Check className="size-4 text-cobalt-600" />}
            </button>
          ))}
          <div className="my-1 border-t" />
          <button type="button" onClick={() => setDemoUser("")} className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13.5px] text-ink-700 hover:bg-ink-50">
            <LogOut className="size-4" />Sign out
          </button>
        </div>
      )}
    </div>
  );
}

/** One sidebar entry: icon, label and an optional count (red when it needs attention). */
export function SideLink({ to, icon: Icon, label, count, alert, end }: {
  to: string; icon: ComponentType<{ className?: string }>; label: string; count?: ReactNode; alert?: boolean; end?: boolean;
}) {
  return (
    <NavLink to={to} end={end}
      className={({ isActive }) => cn(
        "flex h-[34px] items-center gap-2.5 rounded-md border border-transparent px-2.5 text-[14px] text-ink-700 no-underline hover:bg-ink-100 hover:text-ink-950",
        isActive && "border-ink-200 bg-card font-medium text-ink-950 shadow-xs",
      )}>
      <Icon className="size-4 text-ink-600" />
      <span className="flex-1 truncate">{label}</span>
      {count !== undefined && count !== null && (
        <span className={cn("font-mono text-xs", alert ? "font-semibold text-fail" : "text-ink-500")}>{count}</span>
      )}
    </NavLink>
  );
}

export function SideGroup({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="mt-5 first:mt-2">
      <div className="label-caps px-2.5 pb-1.5">{label}</div>
      <div className="space-y-0.5">{children}</div>
    </div>
  );
}

/** The frame: sidebar on the left, breadcrumb bar and page on the right. */
export function Frame({ nav, crumbs, children }: { nav: ReactNode; crumbs: ReactNode[]; children: ReactNode }) {
  return (
    <div className="min-h-screen md:grid md:grid-cols-[248px_minmax(0,1fr)]">
      <aside className="flex flex-col border-b bg-ink-50 md:sticky md:top-0 md:h-screen md:border-r md:border-b-0">
        <div className="px-5 pt-4 pb-2"><BrandMark /></div>
        <nav className="flex-1 overflow-auto px-3 pb-4">{nav}</nav>
        <div className="mx-3 border-t px-2 pt-3 text-xs leading-relaxed text-ink-500">Drafts for human review. It never recommends or decides.</div>
        <UserMenu />
      </aside>
      <div className="flex min-w-0 flex-col">
        <div className="flex h-14 items-center gap-2 border-b px-5 text-[13.5px] md:px-8">
          {crumbs.map((c, i) => (
            <span key={i} className={cn("flex min-w-0 items-center gap-2", i === crumbs.length - 1 ? "font-semibold text-ink-950" : "text-ink-600")}>
              {i > 0 && <span className="text-ink-300">/</span>}
              <span className="truncate">{c}</span>
            </span>
          ))}
        </div>
        {children}
        <Footer />
      </div>
    </div>
  );
}

export function Footer() {
  return (
    <footer className="mt-auto border-t px-5 py-4 text-xs text-ink-500 md:px-8">
      <div className="flex flex-wrap justify-between gap-2">
        <span>IPO Appraisal Copilot drafts the IPO Working and IC Note for human review. It never recommends or decides.</span>
        <span>Prototype by Team Cipher · Simulated data: the bank's figures in this demo are simulated; the IPO figures are from the RHP</span>
      </div>
    </footer>
  );
}

const PRINCIPLES = [
  ["The AI extracts", "every value with its document, page and box"],
  ["Code computes", "every metric at both ends of the price band"],
  ["Rules decide", "the bank's policy, from versioned YAML"],
  ["A person approves", "every section, then the case"],
];

/** Shown until a demo user is chosen: the four roles, each with what it does. */
export function SignIn() {
  const [chosen, setChosen] = useState(DEMO_USERS.find((u) => u.name === ROLE_CARDS[0].name)?.id ?? "");
  const name = DEMO_USERS.find((u) => u.id === chosen)?.name;
  return (
    <div className="grid min-h-screen md:grid-cols-[600fr_840fr]">
      <section className="flex flex-col justify-between bg-ink-950 p-8 text-white md:p-14"
        style={{ backgroundImage: "repeating-linear-gradient(0deg, rgba(255,255,255,0.035) 0 1px, transparent 1px 40px)" }}>
        <BrandMark inverted sub="DCM desk · IPO investment appraisal" />
        <div className="my-12 max-w-md space-y-5">
          <p className="text-[11px] font-semibold tracking-[0.06em] text-white/55 uppercase">For the bank's IPO investment desk</p>
          <h1 className="text-[44px] leading-[52px] text-white">A cited, policy-checked first draft of every IPO appraisal.</h1>
          <p className="text-[15px] leading-relaxed text-white/70">
            The AI extracts, code computes, rules decide, and a person approves. No figure without a source. Disagreements
            are flagged, never silently picked.
          </p>
        </div>
        <div className="space-y-6">
          <div className="max-w-md rounded-lg border border-white/12 bg-white/[0.03] px-5 py-4">
            <p className="pb-2 text-[13px] text-white/55">How every figure is made</p>
            {PRINCIPLES.map(([a, b]) => (
              <div key={a} className="flex items-baseline gap-3 border-t border-white/8 py-2 text-[13.5px]">
                <span className="w-36 shrink-0 font-medium text-white">{a}</span><span className="text-white/60">{b}</span>
              </div>
            ))}
          </div>
          <p className="text-xs text-white/40">Prototype by Team Cipher · Bank figures in the demo are simulated data</p>
        </div>
      </section>
      <section className="flex items-center justify-center bg-ink-50 p-6 md:p-14">
        <div className="w-full max-w-[604px] space-y-6">
          <div className="space-y-2">
            <p className="label-caps">Demo sign-in</p>
            <h2 className="text-[30px] leading-9">Choose a role to continue</h2>
            <p className="text-[13.5px] text-ink-600">Each role sees the same case but can do different things. You can switch roles later from your name in the sidebar.</p>
          </div>
          <div role="radiogroup" className="grid gap-3">
            {ROLE_CARDS.map((r) => {
              const user = DEMO_USERS.find((u) => u.name === r.name);
              if (!user) return null;
              const on = chosen === user.id;
              return (
                <button key={user.id} type="button" role="radio" aria-checked={on} onClick={() => setChosen(user.id)}
                  onDoubleClick={() => setDemoUser(user.id)}
                  className={cn("flex items-center gap-4 rounded-lg border bg-card px-5 py-4 text-left transition",
                    on ? "border-ink-950 shadow-[0_0_0_1px_var(--color-ink-950)]" : "border-ink-200 hover:border-ink-400")}>
                  <span className={cn("grid size-11 shrink-0 place-items-center rounded-md text-sm font-semibold", r.tone)}>{r.short ?? initials(r.name)}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-[15px] font-semibold">{r.name}</span>
                    <span className="block text-[13px] text-ink-600">{r.what}</span>
                  </span>
                  <span className={cn("grid size-[18px] shrink-0 place-items-center rounded-full border-[1.5px]", on ? "border-ink-950" : "border-ink-300")}>
                    {on && <span className="size-2 rounded-full bg-ink-950" />}
                  </span>
                </button>
              );
            })}
          </div>
          <Button size="lg" className="w-full" disabled={!chosen} onClick={() => setDemoUser(chosen)}>
            Continue as {name}<ArrowRight />
          </Button>
          <p className="flex items-center gap-2 text-xs text-ink-500">
            <Lock className="size-3.5" />Demo accounts only. Internal and Confidential bank files are read only by a model inside the bank.
          </p>
        </div>
      </section>
    </div>
  );
}
