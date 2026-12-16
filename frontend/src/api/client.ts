// Typed API client: the ONLY module that talks to the backend (docs/api-contract.md).
// VITE_USE_MOCKS=true serves src/mocks/*.json through mockServer.ts instead, with the same shapes.
// Status: done (see docs/file-ownership.md)

import { MockHttpError, mockRequest } from "./mockServer";
import type {
  AuditEventsResponse,
  AuditVerifyResponse,
  Case,
  CaseSummary,
  CorrectionResponse,
  Correction,
  CreateCaseRequest,
  DocumentRecord,
  ExceptionRecord,
  ExceptionsResponse,
  ExtractedField,
  FieldCandidate,
  FieldsResponse,
  FinancialBasis,
  IcNoteResponse,
  IcNoteSection,
  Job,
  RunStage,
  ListResponse,
  MeResponse,
  MetricsResponse,
  OutputsResponse,
  Page,
  PolicyChecks,
  ResolveExceptionRequest,
} from "./types";

export const USE_MOCKS = import.meta.env.VITE_USE_MOCKS === "true";
const BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "/api/v1";
const ENV_USER = (import.meta.env.VITE_DEMO_USER as string | undefined) ?? "";
const USER_KEY = "ipo.demoUser";

/** Seeded demo users (docs/demo-script.md). The choice is kept per browser; it defaults to VITE_DEMO_USER. */
export const DEMO_USERS = [
  { id: "0c6b82af-bffa-5623-8c3b-831b63516abd", name: "Demo Analyst" },
  { id: "84b8f6d4-bb07-5295-a2e3-0e00b547d0b2", name: "Demo Reviewer" },
  { id: "4a00432d-bede-511f-9f4e-c92022a58a14", name: "Second Reviewer" },
  { id: "d60e50ee-d74b-5fb7-a15c-c37a940f8b02", name: "IC Member" },
];
export const demoUser = () => localStorage.getItem(USER_KEY) ?? ENV_USER;
export function setDemoUser(id: string) {
  localStorage.setItem(USER_KEY, id);
  window.location.reload(); // every cached answer depends on who is asking
}

/** Every failed call rejects with this; `code` is the contract's error code (version_conflict, reason_required, ...). */
export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: Record<string, unknown>) {
    super(message);
  }
}

function headers(json: boolean): Record<string, string> {
  const h: Record<string, string> = { Accept: "application/json" };
  if (json) h["Content-Type"] = "application/json";
  if (demoUser()) h["X-Demo-User"] = demoUser();
  return h;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (USE_MOCKS) {
    try {
      return await mockRequest<T>(method, path, body);
    } catch (e) {
      if (e instanceof MockHttpError) throw new ApiError(e.status, e.code, e.message, e.details);
      throw e;
    }
  }
  const form = body instanceof FormData; // the browser sets the multipart boundary itself
  const res = await fetch(`${BASE}${path}`, {
    method,
    headers: headers(body !== undefined && !form),
    body: body === undefined ? undefined : form ? (body as FormData) : JSON.stringify(body),
  });
  if (!res.ok) throw await toApiError(res);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

async function toApiError(res: Response) {
  const err = await res.json().catch(() => null);
  return new ApiError(res.status, err?.error?.code ?? "http_error", err?.error?.message ?? res.statusText, err?.error?.details);
}

/** A plain <a href> cannot send X-Demo-User, so files are fetched and then saved. */
export async function downloadFile(path: string, fileName: string): Promise<void> {
  if (USE_MOCKS) throw new ApiError(501, "not_mocked", "Files are produced by the backend. Set VITE_USE_MOCKS=false to download.");
  const res = await fetch(path.startsWith("/api/") ? path : `${BASE}${path}`, { headers: headers(false) });
  if (!res.ok) throw await toApiError(res);
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: fileName });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

const enc = encodeURIComponent;

export const api = {
  // session and cases
  me: () => request<MeResponse>("GET", "/me"),
  listCases: () => request<ListResponse<CaseSummary>>("GET", "/cases"),
  createCase: (body: CreateCaseRequest) => request<Case>("POST", "/cases", body),
  archiveCase: (caseId: string, reason: string) => request<Case>("POST", `/cases/${enc(caseId)}/archive`, { reason }),
  getCase: (caseId: string) => request<Case>("GET", `/cases/${enc(caseId)}`),
  setAmountTested: (caseId: string, amount: string, reason: string) =>
    request<PolicyChecks>("PUT", `/cases/${enc(caseId)}/amount-tested`, { amount, reason }),
  confirmPolicyVersion: (caseId: string, body: { version_label: string; effective_date: string | null; reason: string }) =>
    request<PolicyChecks>("POST", `/cases/${enc(caseId)}/policy-version/confirm`, body),

  // documents and pages
  listDocuments: (caseId: string) => request<ListResponse<DocumentRecord>>("GET", `/cases/${enc(caseId)}/documents`),
  getPage: (documentId: string, pageIndex: number) =>
    request<Page>("GET", `/documents/${enc(documentId)}/pages/${pageIndex}`),
  /** Source for react-pdf's <Document file=...>. In mock mode: a local copy in public/local/ (see README). */
  documentFile: (doc: { document_id: string; file_name: string }) =>
    USE_MOCKS
      ? { url: `/local/${doc.file_name}` }
      : { url: `${BASE}/documents/${enc(doc.document_id)}/file`, httpHeaders: demoUser() ? { "X-Demo-User": demoUser() } : undefined },
  pageImageUrl: (documentId: string, pageIndex: number, dpi = 110) =>
    `${BASE}/documents/${enc(documentId)}/pages/${pageIndex}/image?dpi=${dpi}`,

  // fields
  listFields: (caseId: string, basis: FinancialBasis) =>
    request<FieldsResponse>("GET", `/cases/${enc(caseId)}/fields?basis=${enc(basis)}`),
  listCandidates: (caseId: string, recordId: string) =>
    request<{ items: FieldCandidate[] }>("GET", `/cases/${enc(caseId)}/fields/${enc(recordId)}/candidates`),
  fieldHistory: (caseId: string, recordId: string) =>
    request<{ items: ExtractedField[] }>("GET", `/cases/${enc(caseId)}/fields/${enc(recordId)}/history`),
  correctField: (caseId: string, recordId: string, body: Correction) =>
    request<CorrectionResponse>("POST", `/cases/${enc(caseId)}/fields/${enc(recordId)}/corrections`, body),

  // metrics and policy
  listMetrics: (caseId: string) => request<MetricsResponse>("GET", `/cases/${enc(caseId)}/metrics`),
  getPolicyChecks: (caseId: string) => request<PolicyChecks>("GET", `/cases/${enc(caseId)}/policy-checks`),

  // exceptions
  listExceptions: (caseId: string) => request<ExceptionsResponse>("GET", `/cases/${enc(caseId)}/exceptions`),
  resolveException: (caseId: string, exceptionId: string, body: ResolveExceptionRequest) =>
    request<ExceptionRecord>("POST", `/cases/${enc(caseId)}/exceptions/${enc(exceptionId)}/resolve`, body),

  // IC Note
  getIcNote: (caseId: string) => request<IcNoteResponse>("GET", `/cases/${enc(caseId)}/ic-note`),
  approveSection: (caseId: string, sectionId: string, baseVersion: number, note?: string) =>
    request<IcNoteSection>("POST", `/cases/${enc(caseId)}/ic-note/sections/${enc(sectionId)}/approve`, { base_version: baseVersion, note }),
  requestSectionChanges: (caseId: string, sectionId: string, baseVersion: number, note: string) =>
    request<IcNoteSection>("POST", `/cases/${enc(caseId)}/ic-note/sections/${enc(sectionId)}/request-changes`, { base_version: baseVersion, note }),
  approveCase: (caseId: string, caseVersion: number) =>
    request<Case>("POST", `/cases/${enc(caseId)}/approve`, { base_version: caseVersion }),

  // audit and outputs
  listAuditEvents: (caseId: string, filter: { cursor?: string; record_type?: string } = {}) => {
    const q = new URLSearchParams({ limit: "100" });
    if (filter.cursor) q.set("cursor", filter.cursor);
    if (filter.record_type) q.set("record_type", filter.record_type);
    return request<AuditEventsResponse>("GET", `/cases/${enc(caseId)}/audit-events?${q}`);
  },
  verifyAudit: (caseId: string) => request<AuditVerifyResponse>("GET", `/cases/${enc(caseId)}/audit-events/verify`),
  listOutputs: (caseId: string) => request<OutputsResponse>("GET", `/cases/${enc(caseId)}/outputs`),
  generateOutputs: (caseId: string) => request<{ job_id: string }>("POST", `/cases/${enc(caseId)}/outputs`, {}),
  exportAudit: (caseId: string) => downloadFile(`/cases/${enc(caseId)}/audit-events/export?format=csv`, "audit-trail.csv"),

  // pipeline, upload, section edit, deviation
  runCase: (caseId: string, fromStage: RunStage) =>
    request<{ job_id: string }>("POST", `/cases/${enc(caseId)}/run`, { from_stage: fromStage }),
  getJob: (jobId: string) => request<Job>("GET", `/jobs/${enc(jobId)}`),
  uploadDocument: (caseId: string, form: FormData) => request<DocumentRecord>("POST", `/cases/${enc(caseId)}/documents`, form),
  editSection: (caseId: string, sectionId: string, baseVersion: number, paragraphId: string, text: string, reason: string) =>
    request<IcNoteSection>("PUT", `/cases/${enc(caseId)}/ic-note/sections/${enc(sectionId)}`,
      { base_version: baseVersion, paragraphs: [{ paragraph_id: paragraphId, text }], reason }),
  recordDeviation: (caseId: string, ruleId: string, baseVersion: number, reference: string, note: string) =>
    request<unknown>("POST", `/cases/${enc(caseId)}/policy-checks/${enc(ruleId)}/deviation`,
      { base_version: baseVersion, deviation_reference: reference, reviewer_note: note }),
};
