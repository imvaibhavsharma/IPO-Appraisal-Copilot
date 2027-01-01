// API types: one-to-one with docs/api-contract.md (design §5 record shapes).
// Replaced by types generated from FastAPI's /openapi.json once the endpoints exist; the shapes must not change.
// Numbers are exact decimal STRINGS in the base unit. Never do arithmetic on them: show `display_value`.
// Status: done (see docs/file-ownership.md)

export type DecimalString = string;
export type IsoDate = string; // YYYY-MM-DD
export type IsoDateTime = string; // UTC, ...Z
export type Uuid = string;
/** One row of a table value (a director, a credit rating, a peer, an anchor investor): column name to text. */
export type TableRow = Record<string, string | null>;
export type FieldValue = string | string[] | TableRow[] | null;

// --- enums (design wording, exactly) ------------------------------------------------------------------------
export type ReportingBasis = "Consolidated" | "Standalone" | "Not applicable";
export type FinancialBasis = Exclude<ReportingBasis, "Not applicable">;
export type PriceBasis = "Lower band" | "Upper band" | "None";
export type Confidence = "High" | "Medium-High" | "Medium" | "Low";
/** What agreeing readings back a value; null when one reading only. two_pages is a consistency check only. */
export type ValidationBasis = "two_methods" | "two_documents" | "two_pages";
export interface LeftOutCandidate {
  candidate_id: Uuid;
  kind: "superseded_by_rhp" | "replaced" | "after_as_of" | "never_a_source";
  reason: string;
}
export type ValidationStatus =
  | "Extracted" | "Auto-validated" | "Conflict" | "Reviewer-confirmed" | "Overridden" | "Reviewer-entered";
export type Availability =
  | "Available" | "Not available critical" | "Not available non-critical" | "Not applicable" | "Pending";
export type ExtractionMethod = "Parser" | "Vision" | "OCR" | "Text";
export type MetricExceptionStatus =
  | "None" | "Division by zero" | "Negative denominator" | "Non-comparable period"
  | "Unsupported (missing input)" | "Conflict in input";
export type RuleStatus = "Pass" | "Fail" | "Conditional" | "Manual review";
export type SectionReviewStatus = "Draft" | "In review" | "Approved" | "Changes requested" | "Changes since approval";
export type ExceptionType =
  | "Missing field" | "Conflicting value" | "Stale market data" | "Post-decision data" | "Unsupported calculation"
  | "Calculation guard" | "Low confidence" | "Accounting check failed" | "Excel mismatch" | "Policy breach"
  | "Policy uncertainty" | "Narrative guard" | "Pipeline failure";
export type Severity = "Critical" | "High" | "Medium" | "Low";
export type ExceptionStatus = "Open" | "Resolved" | "Accepted as risk";
export type CaseState =
  | "Draft" | "Ingesting" | "Extracting" | "Analysing" | "In review" | "Approved" | "Archived" | `Failed: ${string}`;
export type Role = "Analyst" | "Reviewer" | "IC member" | "Admin";
export type ConclusionText =
  | "Not eligible under policy" | "Eligible only under approved deviation" | "Manual review required"
  | "Eligible subject to conditions";
export type Unit = "INR" | "INR_per_share" | "shares" | "ratio" | "x" | "days";
export type DocType =
  | "rhp" | "drhp" | "rhp_addendum" | "anchor_filing" | "price_band_ad_en" | "price_band_ad_hi" | "official_filing"
  | "investment_policy" | "exposure_summary" | "approved_snapshot" | "rating_rationale" | "template" | "previous_note";

// --- shared objects -------------------------------------------------------------------------------------------
/** bbox: [x0, y0, x1, y1] in PDF points from the page's top-left corner. page_index is 0-based. */
export interface Citation {
  document_id: Uuid;
  file_name: string;
  doc_type: DocType;
  page_index: number;
  page_label: string | null;
  section: string | null;
  bbox: [number, number, number, number] | null;
  /** null when the source has no pages (a CSV file). */
  page_width: number | null;
  page_height: number | null;
}

export interface Period {
  type: "Full year" | "Stub" | "As-on date";
  start: IsoDate | null;
  end: IsoDate;
  months: number | null;
  label: string;
}

export interface ListResponse<T> {
  items: T[];
  next_cursor: string | null;
}

export interface ApiErrorBody {
  error: { code: string; message: string; details?: Record<string, unknown> };
}

/** 409 approval_blocked: one reason the case cannot be approved yet (details.blockers lists them all). */
export interface ApprovalBlocker {
  code: "outputs_out_of_date" | "exceptions_open" | "policy_unconfirmed" | "sections_not_approved" | "not_in_review";
  message: string;
  items: { id: Uuid; label: string }[];
}

// --- session and cases ------------------------------------------------------------------------------------------
export interface User {
  user_id: Uuid;
  name: string;
  role: Role;
  clearance: "Public" | "Internal" | "Confidential";
}
export interface MeResponse {
  user: User;
}

export interface CaseSummary {
  case_id: Uuid;
  issuer_name: string;
  ipo_type: "Mainboard" | "SME";
  issue_type: "fresh" | "ofs" | "both" | null;
  appraisal_as_of: IsoDateTime;
  state: CaseState;
  updated_at: IsoDateTime;
  conclusion: ConclusionText;
  open_blocking: number;
}

export interface AmountTested {
  value: DecimalString;
  display_value: string;
  note: string;
  set_by: string;
  set_at: IsoDateTime;
}

export interface ExceptionCounts {
  open: number;
  open_blocking: number;
  by_severity: Record<Severity, number>;
  by_type: Partial<Record<ExceptionType, number>>;
}

export interface Case {
  case_id: Uuid;
  issuer_name: string;
  ipo_type: "Mainboard" | "SME";
  issue_type: "fresh" | "ofs" | "both" | null;
  appraisal_as_of: IsoDateTime;
  state: CaseState;
  pinned: {
    policy_version: string;
    rules_version: string;
    template_version: string;
    exposure_document_id: Uuid | null;
    exposure_as_on: IsoDate | null;
  };
  key_dates: { anchor_date: IsoDate | null; bid_open: IsoDate | null; bid_close: IsoDate | null };
  price_band: { lower: DecimalString | null; upper: DecimalString | null; display: string | null };
  amount_tested: AmountTested | null;
  stages: { name: string; status: "done" | "running" | "pending" | "failed"; finished_at: IsoDateTime | null; note?: string }[];
  exception_counts: ExceptionCounts;
  conclusion: { text: ConclusionText; reasons: string[] };
  current_version: {
    version_number: number;
    manifest_hash: string;
    approval_status: string;
    created_at: IsoDateTime;
  } | null;
  simulated_inputs: string[];
  created_by: string;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
}

export interface CreateCaseRequest {
  issuer_name: string;
  ipo_type: "Mainboard" | "SME";
  issue_type?: "fresh" | "ofs" | "both";
  appraisal_as_of: IsoDateTime;
}

// --- documents and pages ------------------------------------------------------------------------------------------
export interface Snapshot {
  source_name: string;
  url: string;
  data_as_of: IsoDateTime;
  retrieved_at: IsoDateTime;
  captured_by: string;
  stale: boolean;
  post_decision: boolean;
}

export interface DocumentRecord {
  document_id: Uuid;
  file_name: string;
  doc_type: DocType;
  version_or_date: string | null;
  replaces: Uuid | null;
  scope: "Case" | "Bank";
  source_owner: string;
  confidentiality: "Public" | "Internal" | "Confidential";
  checksum: string;
  ingested_at: IsoDateTime;
  page_count: number | null;
  ocr_page_indexes: number[];
  simulated: boolean;
  snapshot: Snapshot | null;
  duplicate?: boolean;
}

export interface Page {
  document_id: Uuid;
  page_index: number;
  page_label: string | null;
  width: number;
  height: number;
  section: string | null;
  has_text_layer: boolean;
  ocr_engine: string | null;
  language: string;
  rotation: number;
}

// --- fields, candidates, corrections ------------------------------------------------------------------------------
export interface ExtractedField {
  record_id: Uuid;
  version: number;
  field_name: string;
  label: string;
  group: string;
  critical: boolean;
  value: FieldValue;
  value_kind: "decimal" | "text" | "date" | "list";
  display_value: string | null;
  unit: Unit | null;
  unit_as_printed: string | null;
  period: Period | null;
  reporting_basis: ReportingBasis;
  availability: Availability;
  validation_status: ValidationStatus;
  confidence: Confidence | null;
  source: Citation | null;
  chosen_candidate_id: Uuid | null;
  /** Show beside confidence, e.g. "two documents agree". */
  validation_basis: ValidationBasis | null;
  /** A Conflict's top-ranked candidate: pre-select it; the reviewer confirms with one click and a reason. */
  suggested_candidate_id: Uuid | null;
  /** Candidates not used for the value (DRHP superseded by the RHP, ...): for the DRHP-to-RHP changes view. */
  left_out: LeftOutCandidate[] | null;
  candidate_count: number;
  open_exception_ids: Uuid[];
  note: string | null;
  simulated: boolean;
  created_at: IsoDateTime;
  created_by: string;
}

export interface FieldsResponse {
  case_id: Uuid;
  basis: FinancialBasis;
  items: ExtractedField[];
}

export interface FieldCandidate {
  candidate_id: Uuid;
  field_name: string;
  reporting_basis: ReportingBasis;
  value: FieldValue;
  display_value: string | null;
  raw_text: string;
  /** What the reviewer must know of this reading: added up from printed parts, or printed under another name. */
  note: string | null;
  unit_as_printed: string | null;
  period: Period | null;
  source: Citation;
  method: ExtractionMethod;
  model_id: string | null;
  prompt_version: string | null;
  source_rank: number;
  chosen: boolean;
  suggested: boolean;
  /** Set when the candidate was not used for the value; it is still listed. */
  left_out_reason: string | null;
  created_at: IsoDateTime;
}

/** One side of a version change: the reading as printed, with its citation (masked above the user's clearance). */
export interface VersionReading {
  candidate_id: Uuid;
  value: FieldValue;
  raw_text: string | null;
  display_value: string | null;
  source: Citation | null;
}

export type VersionChangeStatus = "changed" | "later in conflict" | "only in the earlier version";

/** GET /cases/{case_id}/version-diff item: what an earlier document version printed differently. */
export interface VersionChange {
  field_name: string;
  label: string;
  reporting_basis: ReportingBasis;
  period_label: string | null;
  record_id: Uuid | null;
  record_version: number | null;
  kind: "superseded_by_rhp" | "replaced";
  status: VersionChangeStatus;
  earlier: VersionReading;
  /** The resolved value's reading; the suggested one when the later documents conflict; null when not printed. */
  later: VersionReading | null;
  difference: DecimalString | null;
  relative_change: DecimalString | null;
  /** Both period wordings, when the earlier version heads the same period differently. */
  note: string | null;
}

export interface VersionDiff {
  case_id: Uuid;
  documents: { file_name: string; kind: "superseded_by_rhp" | "replaced"; reason: string }[];
  counts: { changed: number; later_in_conflict: number; only_in_earlier: number; unchanged: number };
  items: VersionChange[];
}

export type Correction =
  | { action: "select_candidate"; base_version: number; candidate_id: Uuid; reason: string }
  | { action: "correct"; base_version: number; value: string | string[]; reason: string; source?: Citation | null }
  | { action: "confirm"; base_version: number; reason: string };

export interface Affected {
  metrics: number;
  rules: string[];
  sections_withdrawn: Uuid[];
  exceptions_resolved: Uuid[];
}

export interface CorrectionResponse {
  field: ExtractedField;
  affected: Affected;
}

// --- metrics --------------------------------------------------------------------------------------------------
export interface CalculatedMetric {
  record_id: Uuid;
  version: number;
  metric: string;
  label: string;
  result: DecimalString | null;
  display_value: string | null;
  is_nm: boolean;
  exception_status: MetricExceptionStatus;
  unit: Unit;
  formula: string;
  excel_formula: string;
  /** arg: the input's name in the formula. An assumption (case.amount_tested) has no record. */
  inputs: { arg?: string; kind: "field" | "metric" | "assumption"; key: string; record_id: Uuid | null; version: number | null }[];
  period: Period | null;
  reporting_basis: ReportingBasis;
  price_basis: PriceBasis;
  calc_code_version: string;
  note: string | null;
  /** The issuer's own printed figure beside a Non-comparable metric; never a calculation input. */
  issuer_reported?: IssuerReported | null;
  simulated: boolean;
  created_at: IsoDateTime;
}

export interface IssuerReported {
  label: "Issuer-reported";
  caveat: string;          // "as presented by the issuer; bases differ"
  field_key: string;
  value: DecimalString;
  display_value: string;
  printed: string | null;
  record_id: Uuid;
  version: number;
  source: Citation;
}

export interface MetricsResponse {
  case_id: Uuid;
  items: CalculatedMetric[];
}

// --- policy checks --------------------------------------------------------------------------------------------
export interface ActualEntry {
  value: DecimalString | null;
  display_value: string | null;
  status?: MetricExceptionStatus | null;
  record_id: Uuid | null;
}

export interface ComplianceTest {
  record_id: Uuid;
  version: number;
  rule_id: string;
  rule_description: string;
  policy_clause: string;
  policy_version: string;
  rules_version: string;
  threshold: { operator: string; value?: DecimalString; unit?: string; display_value?: string; [k: string]: unknown };
  /** Keys: "Lower band" / "Upper band", "value", fiscal-year labels (R3; "FY24 (Standalone)" = other basis, shown
   *  for the reviewer, not counted), or "ratings" and "not_tested" (R1: string[]) with "applied" (R1: the rating the result rests on). */
  actual_value: Record<string, ActualEntry | string[] | string>;
  status: RuleStatus;
  status_reason: string;
  reviewer_note: string | null;
  inputs_used: Record<string, unknown>[];
  reporting_basis: ReportingBasis;
  price_band_handling: string;
  deviation_reference: string | null;
  deviation_approved_by: string | null;
  simulated: boolean;
  evaluated_at: IsoDateTime;
}

export interface LimitRow {
  table: string;                       // the IC Note table the row is printed in ("Limits", "Regulatory limits")
  name: string;
  clause: string;
  limit: DecimalString | null;         // null: not available, or above the user's clearance
  utilisation: DecimalString | null;
  pending: DecimalString | null;
  amount_tested: DecimalString;
  headroom: DecimalString | null;
  display: { limit: string | null; utilisation: string | null; pending: string | null; amount_tested: string;
             headroom: string | null };  // "Restricted (Confidential)" when hidden
  status: RuleStatus;
  status_reason: string;
  binding: boolean;
  snapshot_as_on: IsoDate | null;
  simulated: boolean;
}

export interface Conclusion {
  text: ConclusionText;
  failing: string[];
  failing_clauses: string[];
  deviations: string[];
  manual_review: string[];
  conditions: string[];
  reasons: string[];
}

export interface PolicyConfirmation {
  version_label: string;
  effective_date: IsoDate | null;
  rules_version: string;
  policy_version: string;
  fingerprint: string;
  confirmed_by: string | null;
  reason: string;
  seq: number;
  applies: boolean;
}

export interface PolicyChecks {
  case_id: Uuid;
  rules_version: string;
  policy_version: string;
  policy_confirmed: boolean;
  /** The reviewer's latest "Confirm policy version"; `applies` is false once the rule set has changed. */
  policy_confirmation: PolicyConfirmation | null;
  simulated: boolean;
  simulated_label: string | null;
  amount_tested: AmountTested | null;
  rules: ComplianceTest[];
  limits: LimitRow[];
  conclusion: Conclusion;
}

// --- exceptions -----------------------------------------------------------------------------------------------
export interface ExceptionRecord {
  exception_id: Uuid;
  version: number;
  type: ExceptionType;
  severity: Severity;
  blocking: boolean;
  /** Must be resolved before outputs leave Draft, even when not blocking (every Conflicting value). */
  clear_before_final: boolean;
  status: ExceptionStatus;
  description: string;
  linked_records: {
    record_type: "field" | "metric" | "rule" | "document" | "ic_note_section";
    record_id: Uuid;
    version: number;
    label: string;
  }[];
  source: Citation | null;
  resolution: Record<string, unknown> | null;
  rationale: string | null;
  resolved_by: string | null;
  resolved_at: IsoDateTime | null;
  created_at: IsoDateTime;
}

export interface ExceptionsResponse {
  case_id: Uuid;
  items: ExceptionRecord[];
  counts: ExceptionCounts;
}

export interface ResolveExceptionRequest {
  base_version: number;
  action: "resolve" | "accept_as_risk";
  rationale: string;
  chosen?: "computed";                 // a printed-against-computed Conflicting value (its links are metrics)
}

// --- IC Note --------------------------------------------------------------------------------------------------
export interface Segment {
  text: string;
  /** record_id of an Extracted Field (citation) or a Calculated Metric (formula); null for plain text. */
  fact_id: Uuid | null;
}

export interface Paragraph {
  paragraph_id: Uuid;
  tag: "Extracted" | "Calculated" | "AI narrative";
  segments: Segment[];
}

export interface IcNoteSection {
  section_id: Uuid;
  version: number;
  order: number;
  section_name: string;
  reviewer_status: SectionReviewStatus;
  paragraphs: Paragraph[];
  verified_facts: { record_id: Uuid; version: number; key: string; display_value: string | null; source: Citation | null }[];
  calculated_facts: { record_id: Uuid; version: number; key: string; display_value: string | null; price_basis: PriceBasis | null }[];
  sources: Citation[];
  locked: boolean;
  approval: { approved_by: string; approved_at: IsoDateTime; bound_versions: { record_id: Uuid; version: number }[] } | null;
  changes_since_approval: {
    record_type: string;
    record_id: Uuid;
    label: string;
    from_version: number;
    to_version: number;
    reason: string;
  }[];
  withdrawn_because: string[];         // why a regeneration withdrew the approval (text, template or records differ)
  requires_human: boolean;
  empty_reason: string | null;
}

export interface IcNoteResponse {
  case_id: Uuid;
  case_version: number;
  template_version: string;
  simulated: boolean;
  simulated_label: string | null;
  sections: IcNoteSection[];
}

// --- audit ----------------------------------------------------------------------------------------------------
export interface AuditEvent {
  seq: number;
  event_id: Uuid;
  timestamp: IsoDateTime;
  actor: string;
  actor_type: "user" | "system";
  action: string;
  record_type: string;
  record_id: Uuid | null;
  version: number | null;
  before: unknown;
  after: unknown;
  reason: string | null;
  /** page_index is null when the event is about a whole document. */
  source: (Pick<Citation, "document_id" | "file_name" | "page_label" | "section"> & { page_index: number | null }) | null;
  model_id: string | null;
  prompt_version: string | null;
  code_version: string;
  prev_hash: string;
  hash: string;
}

export interface AuditEventsResponse {
  case_id: Uuid;
  items: AuditEvent[];
  next_cursor: string | null;
}

export interface AuditVerifyResponse {
  case_id: Uuid;
  ok: boolean;
  events_checked: number;
  first_bad_seq: number | null;
}

// --- jobs -----------------------------------------------------------------------------------------------------
export type RunStage = "Ingestion" | "Extraction" | "Analytics" | "Compliance" | "Output";
export interface Job {
  job_id: string;
  kind: "run" | "outputs";
  status: "queued" | "running" | "done" | "failed";
  stage: string | null;
  notes: string[];
  error: string | null;
}

// --- outputs --------------------------------------------------------------------------------------------------
export interface Output {
  output_id: Uuid;
  kind: "IPO Working" | "IC Note" | "Exception Report" | "Audit Trail";
  format: string;
  case_version: number;
  manifest_hash: string;
  status: string;
  generated_at: IsoDateTime;
  label: string;
  download_url: string;
}

export interface OutputsResponse {
  case_id: Uuid;
  items: Output[];
  notes?: string[];
  export_blocked?: boolean;
}
