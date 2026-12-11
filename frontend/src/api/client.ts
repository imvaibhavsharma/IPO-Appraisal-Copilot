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
const DEMO_USER = (import.meta.env.VITE_DEMO_USER as string | undefined) ?? "";

/** Every failed call rejects with this; `code` is the contract's error code (version_conflict, reason_required, ...). */
export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: Record<string, unknown>) {
    super(message);
  }
}

function headers(json: boolean): Record<string, string> {
  const h: Record<string, string> = { Accept: "application/json" };
  if (json) h["Content-Type"] = "application/json";
  if (DEMO_USER) h["X-Demo-User"] = DEMO_USER;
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
  const res = await fetch(`${BASE}${path}`, {
    method,
    headers: headers(body !== undefined),
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => null);
    throw new ApiError(res.status, err?.error?.code ?? "http_error", err?.error?.message ?? res.statusText, err?.error?.details);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const enc = encodeURIComponent;

export const api = {
  // session and cases
  me: () => request<MeResponse>("GET", "/me"),
  listCases: () => request<ListResponse<CaseSummary>>("GET", "/cases"),
  createCase: (body: CreateCaseRequest) => request<Case>("POST", "/cases", body),
  getCase: (caseId: string) => request<Case>("GET", `/cases/${enc(caseId)}`),
  setAmountTested: (caseId: string, amount: string, reason: string) =>
    request<PolicyChecks>("PUT", `/cases/${enc(caseId)}/amount-tested`, { amount, reason }),

  // documents and pages
  listDocuments: (caseId: string) => request<ListResponse<DocumentRecord>>("GET", `/cases/${enc(caseId)}/documents`),
  getPage: (documentId: string, pageIndex: number) =>
    request<Page>("GET", `/documents/${enc(documentId)}/pages/${pageIndex}`),
  /** Source for react-pdf's <Document file=...>. In mock mode: a local copy in public/local/ (see README). */
  documentFile: (doc: { document_id: string; file_name: string }) =>
    USE_MOCKS
      ? { url: `/local/${doc.file_name}` }
      : { url: `${BASE}/documents/${enc(doc.document_id)}/file`, httpHeaders: DEMO_USER ? { "X-Demo-User": DEMO_USER } : undefined },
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

  // audit and outputs
  listAuditEvents: (caseId: string) => request<AuditEventsResponse>("GET", `/cases/${enc(caseId)}/audit-events`),
  verifyAudit: (caseId: string) => request<AuditVerifyResponse>("GET", `/cases/${enc(caseId)}/audit-events/verify`),
  listOutputs: (caseId: string) => request<OutputsResponse>("GET", `/cases/${enc(caseId)}/outputs`),
};
