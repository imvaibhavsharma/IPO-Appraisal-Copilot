// TanStack Query hooks over src/api/client.ts. Screens use these, never fetch() directly.
// Status: done (see docs/file-ownership.md)

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import type { Correction, FinancialBasis, ResolveExceptionRequest } from "./types";

export const keys = {
  me: ["me"] as const,
  cases: ["cases"] as const,
  case: (id: string) => ["case", id] as const,
  documents: (id: string) => ["case", id, "documents"] as const,
  page: (docId: string, pageIndex: number) => ["page", docId, pageIndex] as const,
  fields: (id: string, basis: FinancialBasis) => ["case", id, "fields", basis] as const,
  candidates: (id: string, recordId: string) => ["case", id, "candidates", recordId] as const,
  metrics: (id: string) => ["case", id, "metrics"] as const,
  policy: (id: string) => ["case", id, "policy"] as const,
  exceptions: (id: string) => ["case", id, "exceptions"] as const,
  icNote: (id: string) => ["case", id, "ic-note"] as const,
  audit: (id: string) => ["case", id, "audit"] as const,
  auditVerify: (id: string) => ["case", id, "audit-verify"] as const,
  outputs: (id: string) => ["case", id, "outputs"] as const,
};

export const useMe = () => useQuery({ queryKey: keys.me, queryFn: api.me });
export const useCases = () => useQuery({ queryKey: keys.cases, queryFn: api.listCases });
export const useCase = (id: string) => useQuery({ queryKey: keys.case(id), queryFn: () => api.getCase(id) });
export const useDocuments = (id: string) => useQuery({ queryKey: keys.documents(id), queryFn: () => api.listDocuments(id) });
export const usePage = (docId: string, pageIndex: number) =>
  useQuery({ queryKey: keys.page(docId, pageIndex), queryFn: () => api.getPage(docId, pageIndex) });
export const useFields = (id: string, basis: FinancialBasis) =>
  useQuery({ queryKey: keys.fields(id, basis), queryFn: () => api.listFields(id, basis) });
export const useCandidates = (id: string, recordId: string | null) =>
  useQuery({
    queryKey: keys.candidates(id, recordId ?? ""),
    queryFn: () => api.listCandidates(id, recordId!),
    enabled: !!recordId,
  });
export const useMetrics = (id: string) => useQuery({ queryKey: keys.metrics(id), queryFn: () => api.listMetrics(id) });
export const usePolicyChecks = (id: string) => useQuery({ queryKey: keys.policy(id), queryFn: () => api.getPolicyChecks(id) });
export const useExceptions = (id: string) => useQuery({ queryKey: keys.exceptions(id), queryFn: () => api.listExceptions(id) });
export const useIcNote = (id: string) => useQuery({ queryKey: keys.icNote(id), queryFn: () => api.getIcNote(id) });
export const useAuditEvents = (id: string) => useQuery({ queryKey: keys.audit(id), queryFn: () => api.listAuditEvents(id) });
export const useAuditVerify = (id: string) => useQuery({ queryKey: keys.auditVerify(id), queryFn: () => api.verifyAudit(id) });
export const useOutputs = (id: string) => useQuery({ queryKey: keys.outputs(id), queryFn: () => api.listOutputs(id) });

/** Any write can change fields, metrics, rules, exceptions, sections and audit: refetch the whole case. */
function useInvalidateCase(id: string) {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["case", id] });
}

export function useCorrectField(id: string) {
  const invalidate = useInvalidateCase(id);
  return useMutation({
    mutationFn: ({ recordId, body }: { recordId: string; body: Correction }) => api.correctField(id, recordId, body),
    onSuccess: invalidate,
  });
}

export function useResolveException(id: string) {
  const invalidate = useInvalidateCase(id);
  return useMutation({
    mutationFn: ({ exceptionId, body }: { exceptionId: string; body: ResolveExceptionRequest }) =>
      api.resolveException(id, exceptionId, body),
    onSuccess: invalidate,
  });
}

export function useApproveSection(id: string) {
  const invalidate = useInvalidateCase(id);
  return useMutation({
    mutationFn: ({ sectionId, baseVersion, note }: { sectionId: string; baseVersion: number; note?: string }) =>
      api.approveSection(id, sectionId, baseVersion, note),
    onSuccess: invalidate,
  });
}

export function useRequestSectionChanges(id: string) {
  const invalidate = useInvalidateCase(id);
  return useMutation({
    mutationFn: ({ sectionId, baseVersion, note }: { sectionId: string; baseVersion: number; note: string }) =>
      api.requestSectionChanges(id, sectionId, baseVersion, note),
    onSuccess: invalidate,
  });
}

export function useSetAmountTested(id: string) {
  const invalidate = useInvalidateCase(id);
  return useMutation({
    mutationFn: ({ amount, reason }: { amount: string; reason: string }) => api.setAmountTested(id, amount, reason),
    onSuccess: invalidate,
  });
}
