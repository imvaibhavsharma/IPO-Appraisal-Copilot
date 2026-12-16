// In-browser mock of the API (VITE_USE_MOCKS=true). Serves src/mocks/*.json for every GET in
// docs/api-contract.md and applies writes to an in-memory copy, so screens can be built with no backend.
// Mocks cannot recompute metrics or rules: a correction bumps the version and status, nothing downstream.
// Only src/api/client.ts imports this file.
// Status: done (see docs/file-ownership.md)

import auditEvents from "@/mocks/audit-events.json";
import auditVerify from "@/mocks/audit-verify.json";
import candidates from "@/mocks/candidates.json";
import caseDetail from "@/mocks/case.json";
import cases from "@/mocks/cases.json";
import documents from "@/mocks/documents.json";
import exceptions from "@/mocks/exceptions.json";
import fieldsConsolidated from "@/mocks/fields.consolidated.json";
import fieldsStandalone from "@/mocks/fields.standalone.json";
import icNote from "@/mocks/ic-note.json";
import me from "@/mocks/me.json";
import metrics from "@/mocks/metrics.json";
import outputs from "@/mocks/outputs.json";
import pages from "@/mocks/pages.json";
import policyChecks from "@/mocks/policy-checks.json";

import type {
  ApprovalBlocker,
  Correction,
  CorrectionResponse,
  ExceptionCounts,
  ExceptionRecord,
  ExtractedField,
  IcNoteSection,
  ResolveExceptionRequest,
} from "./types";

type Json = Record<string, unknown>;

/** Drop the "_mock" marker (the real API never sends it) and deep-copy so callers cannot mutate the store. */
function clean<T>(body: unknown): T {
  const copy = structuredClone(body) as Json;
  if (copy && typeof copy === "object" && !Array.isArray(copy)) delete copy._mock;
  return copy as T;
}

// Mutable in-memory store, initialised from the JSON files.
const store = {
  fields: { Consolidated: clean<{ items: ExtractedField[] }>(fieldsConsolidated), Standalone: clean<{ items: ExtractedField[] }>(fieldsStandalone) },
  exceptions: clean<{ items: ExceptionRecord[] }>(exceptions),
  icNote: clean<{ sections: IcNoteSection[] }>(icNote),
};

export class MockHttpError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: Json) {
    super(message);
  }
}

function conflict(latest: number): never {
  throw new MockHttpError(409, "version_conflict", "Record was changed by someone else", { latest_version: latest });
}

function requireReason(text: string | undefined): void {
  if (!text || !text.trim()) throw new MockHttpError(422, "reason_required", "A reason is required");
}

const now = () => new Date().toISOString().replace(/\.\d+Z$/, "Z");

function correctField(recordId: string, body: Correction): CorrectionResponse {
  requireReason(body.reason);
  const all = [...store.fields.Consolidated.items, ...store.fields.Standalone.items];
  const field = all.find((f) => f.record_id === recordId);
  if (!field) throw new MockHttpError(404, "not_found", "Unknown field");
  if (body.base_version !== field.version) conflict(field.version);
  const next: ExtractedField = { ...field, version: field.version + 1, created_at: now(), created_by: "you (mock)" };
  const resolved: string[] = [];
  if (body.action === "select_candidate") {
    const cand = (candidates.by_field as Record<string, { items: { candidate_id: string; value: unknown; display_value: string | null; source: unknown }[] }>)[recordId]
      ?.items.find((c) => c.candidate_id === body.candidate_id);
    if (!cand) throw new MockHttpError(422, "validation_error", "Unknown candidate");
    Object.assign(next, { value: cand.value, display_value: cand.display_value, source: cand.source,
      chosen_candidate_id: cand.candidate_id, validation_status: "Reviewer-confirmed", confidence: "High" });
    for (const e of store.exceptions.items) {
      if (e.status === "Open" && e.type === "Conflicting value" && e.linked_records.some((l) => l.record_id === recordId)) {
        Object.assign(e, { status: "Resolved", version: e.version + 1, rationale: body.reason, resolved_by: "you (mock)", resolved_at: now() });
        resolved.push(e.exception_id);
      }
    }
    next.open_exception_ids = next.open_exception_ids.filter((id) => !resolved.includes(id));
  } else if (body.action === "correct") {
    Object.assign(next, { value: body.value, display_value: Array.isArray(body.value) ? body.value.join(", ") : body.value,
      validation_status: "Overridden", availability: "Available" });
  } else {
    next.validation_status = "Reviewer-confirmed";
  }
  for (const list of [store.fields.Consolidated.items, store.fields.Standalone.items]) {
    const i = list.findIndex((f) => f.record_id === recordId);
    if (i >= 0) list[i] = next;
  }
  return { field: next, affected: { metrics: 0, rules: [], sections_withdrawn: [], exceptions_resolved: resolved } };
}

function resolveException(id: string, body: ResolveExceptionRequest): ExceptionRecord {
  requireReason(body.rationale);
  const e = store.exceptions.items.find((x) => x.exception_id === id);
  if (!e) throw new MockHttpError(404, "not_found", "Unknown exception");
  if (body.base_version !== e.version) conflict(e.version);
  Object.assign(e, { version: e.version + 1, status: body.action === "resolve" ? "Resolved" : "Accepted as risk",
    rationale: body.rationale, resolved_by: "you (mock)", resolved_at: now() });
  return structuredClone(e);
}

function updateSection(id: string, body: { base_version: number; note?: string }, status: IcNoteSection["reviewer_status"]): IcNoteSection {
  if (status === "Changes requested") requireReason(body.note);
  const s = store.icNote.sections.find((x) => x.section_id === id);
  if (!s) throw new MockHttpError(404, "not_found", "Unknown section");
  if (body.base_version !== s.version) conflict(s.version);
  Object.assign(s, { version: s.version + 1, reviewer_status: status, changes_since_approval: [], withdrawn_because: [],
    approval: status === "Approved" ? { approved_by: "you (mock)", approved_at: now(), bound_versions: [] } : null });
  return structuredClone(s);
}

/** Refused as the API refuses it. The mock policy version is unconfirmed, so a mock case is never approved. */
function approveCase(): never {
  const open = store.exceptions.items.filter((e) => e.status === "Open" && (e.severity === "Critical" || e.blocking || e.clear_before_final));
  const waiting = store.icNote.sections.filter((s) => !s.requires_human && s.reviewer_status !== "Approved");
  const blockers: ApprovalBlocker[] = [
    { code: "policy_unconfirmed", message: "The policy version is not confirmed for the rules in use", items: [] }];
  if (waiting.length) blockers.push({ code: "sections_not_approved", message: `${waiting.length} IC Note section(s) are not approved`,
    items: waiting.map((s) => ({ id: s.section_id, label: `${s.section_name}: ${s.reviewer_status}` })) });
  if (open.length) blockers.unshift({ code: "exceptions_open", message: `${open.length} open exception(s) must be cleared first`,
    items: open.map((e) => ({ id: e.exception_id, label: `${e.severity} ${e.type}: ${e.description}` })) });
  throw new MockHttpError(409, "approval_blocked", "The case cannot be approved yet", { blockers });
}

function counts(items: ExceptionRecord[]): ExceptionCounts {
  const open = items.filter((e) => e.status === "Open");
  const by_type: ExceptionCounts["by_type"] = {};
  for (const e of open) by_type[e.type] = (by_type[e.type] ?? 0) + 1;
  const sev = (s: string) => open.filter((e) => e.severity === s).length;
  return { open: open.length, open_blocking: open.filter((e) => e.blocking).length,
    by_severity: { Critical: sev("Critical"), High: sev("High"), Medium: sev("Medium"), Low: sev("Low") }, by_type };
}

function editSection(id: string, body: { base_version: number; paragraphs: { paragraph_id: string; text: string }[]; reason: string }) {
  requireReason(body.reason);
  const s = store.icNote.sections.find((x) => x.section_id === id);
  if (!s) throw new MockHttpError(404, "not_found", "Unknown section");
  if (body.base_version !== s.version) conflict(s.version);
  for (const p of body.paragraphs) {
    const target = s.paragraphs.find((x) => x.paragraph_id === p.paragraph_id);
    if (target) target.segments = [{ text: p.text, fact_id: null }];
  }
  Object.assign(s, { version: s.version + 1, reviewer_status: "In review", locked: true, approval: null });
  return structuredClone(s);
}

function needsBackend(): never {
  throw new MockHttpError(501, "not_mocked", "This needs the real backend. Set VITE_USE_MOCKS=false.");
}

const routes: [string, RegExp, (m: RegExpMatchArray, body: never) => unknown][] = [
  ["GET", /^\/me$/, () => clean(me)],
  ["GET", /^\/cases$/, () => clean(cases)],
  ["GET", /^\/cases\/[^/]+$/, () => clean(caseDetail)],
  ["GET", /^\/cases\/[^/]+\/documents$/, () => clean(documents)],
  ["GET", /^\/documents\/([^/]+)$/, (m) => clean<{ items: { document_id: string }[] }>(documents).items.find((d) => d.document_id === m[1])],
  ["GET", /^\/documents\/([^/]+)\/pages\/(\d+)$/, (m) => clean<{ pages: Record<string, unknown> }>(pages).pages[`${m[1]}:${m[2]}`]],
  ["GET", /^\/cases\/[^/]+\/fields\?basis=Standalone/, () => structuredClone({ ...clean<Json>(fieldsStandalone), items: store.fields.Standalone.items })],
  ["GET", /^\/cases\/[^/]+\/fields(\?.*)?$/, () => structuredClone({ ...clean<Json>(fieldsConsolidated), items: store.fields.Consolidated.items })],
  ["GET", /^\/cases\/[^/]+\/fields\/([^/]+)\/candidates$/, (m) => clean<{ by_field: Record<string, unknown> }>(candidates).by_field[m[1]] ?? { items: [] }],
  ["GET", /^\/cases\/[^/]+\/fields\/([^/]+)\/history$/, (m) => ({ items: [...new Map([...store.fields.Consolidated.items, ...store.fields.Standalone.items].filter((f) => f.record_id === m[1]).map((f) => [f.version, f])).values()] })],
  ["POST", /^\/cases\/[^/]+\/fields\/([^/]+)\/corrections$/, (m, body: Correction) => correctField(m[1], body)],
  ["GET", /^\/cases\/[^/]+\/metrics(\?.*)?$/, () => clean(metrics)],
  ["GET", /^\/cases\/[^/]+\/policy-checks$/, () => clean(policyChecks)],
  ["PUT", /^\/cases\/[^/]+\/amount-tested$/, () => clean(policyChecks)],
  ["GET", /^\/cases\/[^/]+\/exceptions(\?.*)?$/, () => ({ ...clean<Json>(exceptions), items: structuredClone(store.exceptions.items), counts: counts(store.exceptions.items) })],
  ["POST", /^\/cases\/[^/]+\/exceptions\/([^/]+)\/resolve$/, (m, body: ResolveExceptionRequest) => resolveException(m[1], body)],
  ["GET", /^\/cases\/[^/]+\/ic-note$/, () => ({ ...clean<Json>(icNote), sections: structuredClone(store.icNote.sections) })],
  ["POST", /^\/cases\/[^/]+\/ic-note\/sections\/([^/]+)\/approve$/, (m, body: { base_version: number }) => updateSection(m[1], body, "Approved")],
  ["POST", /^\/cases\/[^/]+\/ic-note\/sections\/([^/]+)\/request-changes$/, (m, body: { base_version: number; note: string }) => updateSection(m[1], body, "Changes requested")],
  ["POST", /^\/cases\/[^/]+\/approve$/, approveCase],
  ["GET", /^\/cases\/[^/]+\/audit-events\/verify$/, () => clean(auditVerify)],
  ["GET", /^\/cases\/[^/]+\/audit-events(\?.*)?$/, () => clean(auditEvents)],
  ["GET", /^\/cases\/[^/]+\/outputs$/, () => clean(outputs)],
  ["PUT", /^\/cases\/[^/]+\/ic-note\/sections\/([^/]+)$/, (m, body: Parameters<typeof editSection>[1]) => editSection(m[1], body)],
  ["POST", /^\/cases$/, needsBackend],
  ["POST", /^\/cases\/[^/]+\/archive$/, needsBackend],
  ["POST", /^\/cases\/[^/]+\/(outputs|run|documents)$/, needsBackend],
  ["POST", /^\/cases\/[^/]+\/policy-version\/confirm$/, needsBackend],
  ["POST", /^\/cases\/[^/]+\/policy-checks\/[^/]+\/deviation$/, needsBackend],
];

/** Resolve one request against the mock store, after a small delay so loading states are visible. */
export async function mockRequest<T>(method: string, path: string, body?: unknown): Promise<T> {
  await new Promise((r) => setTimeout(r, 150));
  for (const [m, pattern, handler] of routes) {
    const match = method === m ? path.match(pattern) : null;
    if (match) {
      const result = handler(match, body as never);
      if (result === undefined) throw new MockHttpError(404, "not_found", `No mock for ${path}`);
      return result as T;
    }
  }
  throw new MockHttpError(501, "not_mocked", `${method} ${path} has no mock; see docs/api-contract.md`);
}
