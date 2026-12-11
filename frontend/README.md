# Frontend (new build, from 16 Dec)

We are **not** reusing the Lovable prototype ([decision 0003](../docs/decisions/0003-new-frontend.md)). The frontend
is built here after the backend vertical slice works.

**Stack:** Vite + React + TypeScript + Tailwind + shadcn/ui + TanStack Query + react-pdf (PDF.js).

**Rules**
- API types are generated from FastAPI's OpenAPI schema (`/openapi.json`).
- `src/api/client.ts` is the only module that calls the backend.
- Visual identity from the deck: ink `#1C1633`, paper `#FAF8F5`, accent `#B84E1A`, violet `#4B3A8C`;
  Space Grotesk for headings, Inter for body text. No AU logo or bank branding.
- Every screen that shows values built from `data/simulated/` shows the label **Simulated data**.

**Screens, in priority order**
1. Review workspace (`src/pages/ReviewWorkspace.tsx`): record list, value detail with all candidates and history,
   source page with the cited bounding box (`src/components/PdfViewer.tsx`), Consolidated / Standalone toggle
   (`src/components/BasisToggle.tsx`).
2. Case overview with upload and stage progress (`src/pages/Overview.tsx`).
3. Policy checks, R1–R7 at both price-band ends (`src/pages/PolicyChecks.tsx`).
4. Exceptions: resolve, or accept as risk with a reason (`src/pages/Exceptions.tsx`).
5. IC Note preview (`src/pages/IcNotePreview.tsx`) and Audit trail (`src/pages/AuditTrail.tsx`).

Until then, the files in `src/` are stubs that define where each piece goes.
