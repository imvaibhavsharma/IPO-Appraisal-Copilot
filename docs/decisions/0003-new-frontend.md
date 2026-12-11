# 0003 · Frontend: a new build, not a port of the Lovable prototype

**Status:** Accepted (12 Dec 2026) · **Design:** §4.10, §11

**Decision.** Build a new frontend in `frontend/` on 16 Dec, after the backend slice works.

- Stack: Vite + React + TypeScript + Tailwind + shadcn/ui + TanStack Query + react-pdf (PDF.js).
- API types are generated from FastAPI's OpenAPI schema. `src/api/client.ts` is the only module that calls the backend.
- Visual identity from our deck: ink `#1C1633`, paper `#FAF8F5`, accent `#B84E1A`, violet `#4B3A8C`; Space Grotesk
  headings, Inter body. No AU logo or bank branding.
- Screens, in priority order:
  1. Review workspace: three panes (record list; value detail with all candidates and history; source page with the
     cited bounding box highlighted) and the Consolidated / Standalone toggle.
  2. Case overview with upload and stage progress.
  3. Policy checks: R1–R7 at both price-band ends.
  4. Exceptions: resolve, or accept as risk (reason required).
  5. IC Note preview and Audit trail.

**Why.** A clean build on the generated API types is faster to wire to real data than adapting mock-driven screens.
