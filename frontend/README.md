# Frontend (React + TypeScript + Tailwind + PDF.js)

Plan: reuse the Lovable concept prototype's screens (Overview, Review
workspace, Policy checks, Exceptions, IC Note preview, Audit trail).

1. In Lovable, connect the project to GitHub (Lovable → GitHub → export) or
   download the code.
2. Copy its `src/` into this folder, keep `src/api/client.ts` as the only place
   that calls the backend, and replace the "Illustrative" mock data with API calls.
3. The Review workspace adds PDF.js with bounding-box highlight (click-to-source)
   and the Consolidated / Standalone toggle.

Until then, the files below are stubs that define where each piece goes.
