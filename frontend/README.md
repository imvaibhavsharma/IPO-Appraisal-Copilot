# Frontend: IPO Appraisal Copilot

Owner: **Rashmi**. Built against [`docs/api-contract.md`](../docs/api-contract.md) with mocks, so it never waits for
the backend. We are not reusing the Lovable prototype ([decision 0003](../docs/decisions/0003-new-frontend.md)).

**Stack:** Vite + React 19 + TypeScript + Tailwind CSS v4 + shadcn/ui + TanStack Query + react-pdf (PDF.js) +
React Router.

## Run it

```bash
cd frontend
npm install
cp .env.example .env.local     # VITE_USE_MOCKS=true: no backend needed
npm run dev                    # http://localhost:5173
npm run build                  # typecheck + production build (CI runs this)
```

| Variable | Meaning |
| --- | --- |
| `VITE_USE_MOCKS=true` | Every call is answered from `src/mocks/*.json` by `src/api/mockServer.ts` (writes such as corrections and approvals change an in-memory copy; reload to reset) |
| `VITE_USE_MOCKS=false` | Real API: start the backend (`make run` from the repo root, port 8000); Vite proxies `/api` to it |
| `VITE_API_BASE_URL` | Default `/api/v1` |
| `VITE_DEMO_USER` | Prototype auth: sent as `X-Demo-User` with real API calls |

**Source pages in mock mode.** The PDF viewer loads `/local/<file_name>` in mock mode. Copy these files from
the team Drive folder (see `data/README.md`) into `frontend/public/local/`, keeping the names: `rhp.pdf`, `price_band_ad_en.pdf`,
`anchor_letter.pdf` and `nse_issue_info.pdf`. That folder is gitignored: never commit PDFs. Without a file the viewer
shows the citation text instead of the page. Citations into those four files have real page and box positions; the
Hindi ad and the aggregator snapshot are not uploaded yet, so their citations are illustrative.

## Rules

1. **Don't edit anything in `backend/`** (or `docs/design.md`, catalogues, data). If you need an API change, propose it
   in `docs/api-contract.md` + `src/api/types.ts` in one PR and tag Vaibhav.
2. `src/api/client.ts` is the **only** module that talks to the backend. Screens use the hooks in `src/api/hooks.ts`.
3. **The frontend never computes numbers.** Values are decimal strings; show `display_value` (server-formatted).
   Never `parseFloat` money. Never round.
4. **The system never recommends.** No "Buy/Invest" wording anywhere. The best conclusion is "Eligible subject to
   conditions"; the Recommendation section stays empty for a human.
5. Anything with `simulated: true` shows the **Simulated data** label (`<SimulatedBadge />`).
6. Show `page_label` (printed page) to users; use `page_index` (0-based) only to navigate the PDF.
7. Every number in an IC Note paragraph is a segment with a `fact_id`: make it open its source (field) or formula
   (metric).
8. Writes send `base_version`; on `409 version_conflict` refetch and tell the user someone else changed the record.
   Corrections, risk acceptance and change requests need a reason (`422 reason_required`).
9. No AU logo or bank branding.

## Design tokens

Defined in `src/index.css` (Tailwind v4 `@theme`); shadcn/ui variables are mapped onto them.

| Token | Hex | Tailwind class | Use |
| --- | --- | --- | --- |
| ink | `#1C1633` | `bg-brand-ink`, `text-brand-ink` (also `primary`, `foreground`) | Text, sidebar, primary buttons |
| paper | `#FAF8F5` | `bg-brand-paper` (also `background`) | Page background |
| accent | `#B84E1A` | `text-brand-accent`, `border-brand-accent` (also `ring`) | Highlights, cited bounding box, binding limit |
| violet | `#4B3A8C` | `text-brand-violet`, `border-brand-violet` | Manual review, Simulated data label |

Typography: **Space Grotesk** for headings (`font-heading`, applied to `h1`–`h4`), **Inter** for body (`font-sans`).
Both are bundled through `@fontsource-variable/*` (no external font requests).
Add shadcn components with `npx shadcn@latest add <name>`; they land in `src/components/ui/`.

## Screens, in priority order

| # | Screen | File | Starter state → to build |
| --- | --- | --- | --- |
| 1 | Review workspace | `src/pages/ReviewWorkspace.tsx` | Three panes wired (fields, candidates, PDF with box, basis toggle) → correction / select-candidate / confirm dialogs with reason, history, exception chips, keyboard navigation |
| 2 | Overview | `src/pages/Overview.tsx` | Conclusion, stages, counts, documents → upload form, stage progress, amount-tested input |
| 3 | Policy checks | `src/pages/PolicyChecks.tsx` | R1–R7 with both bands, limits with binding limit → band columns, reason drawer, inputs links, deviation display |
| 4 | Exceptions | `src/pages/Exceptions.tsx` | List → group by type/severity, resolve / accept-as-risk dialog, link to source page |
| 5 | IC Note preview | `src/pages/IcNotePreview.tsx` | Sections, tags, fact highlights → click-to-source popovers, approve / request changes, "changes since approval" diff |
| 6 | Audit trail | `src/pages/AuditTrail.tsx` | Events + chain badge → filters, before/after diff, CSV export |

## Folder map

```
src/
  api/          client.ts (only backend caller), mockServer.ts, hooks.ts (TanStack Query), types.ts (= the contract)
  mocks/        illustrative Tonbo-shaped responses, one file per endpoint (generated; do not hand-edit)
  components/   PdfViewer, BasisToggle, StatusBadge, SimulatedBadge; ui/ = shadcn components
  pages/        one file per screen
  lib/utils.ts  cn() helper
```

## Mocks

`src/mocks/*.json` are generated by `backend/scripts/make_frontend_mocks.py` from the confirmed Tonbo gold set
(`data/gold/`) and the simulated bank files: every metric and rule status is what the real engines compute. IDs,
users, timestamps, review history and the citations of non-RHP documents are illustrative. Do not edit them by hand;
ask Vaibhav to regenerate after a contract change. What they show:

- 32 fields per basis with page and bbox citations; standalone financials are `Pending`.
- A **Conflict** (listing exchanges: RHP says BSE + NSE, an aggregator says BSE only), a **stale snapshot**, a missing
  credit rating, a pending promoter shareholding, an unconfirmed policy version, and one resolved low-confidence item.
- R1–R7 with R2, R5 and R7 at both price bands: R1 and R4 Manual review, R2, R3, R5 and R6 Pass, R7 Conditional;
  limits with the industry limit binding; conclusion **Manual review required**.
- IC Note sections in every review state, including Changes since approval and the empty Recommendation.
- A 19-event audit trail with a real hash chain.
