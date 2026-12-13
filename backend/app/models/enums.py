"""
Every enumerated value in the data model, with the design's exact wording as the stored value.

Inputs:   -
Outputs:  StrEnum classes shared by models, schemas, API and (via OpenAPI) the frontend
Tests:    tests/test_models.py (stored values match design wording)
Design:   docs/design.md §5, §9.2, §9.3, §10.1
Status:   done (see docs/file-ownership.md)
"""

from enum import StrEnum


# --- values and periods ---------------------------------------------------------------------------------------
class ValueKind(StrEnum):
    DECIMAL = "decimal"
    TEXT = "text"
    DATE = "date"
    JSON = "json"          # lists (BRLMs, exchanges) and structured values (rating with agency and outlook)


class PeriodType(StrEnum):
    FULL_YEAR = "Full year"
    STUB = "Stub"
    AS_ON = "As-on date"


class ReportingBasis(StrEnum):
    CONSOLIDATED = "Consolidated"
    STANDALONE = "Standalone"
    NOT_APPLICABLE = "Not applicable"


class PriceBasis(StrEnum):
    LOWER = "Lower band"
    UPPER = "Upper band"
    NONE = "None"


# --- Extracted Field Record (§5.1, §9.3) ----------------------------------------------------------------------
class Confidence(StrEnum):
    HIGH = "High"
    MEDIUM_HIGH = "Medium-High"    # two documents agree (design §9.3)
    MEDIUM = "Medium"
    LOW = "Low"


class ValidationBasis(StrEnum):
    """What agreeing readings back a resolved value; null when one reading only (design §9.3)."""
    TWO_METHODS = "two_methods"        # e.g. table parser and vision model
    TWO_DOCUMENTS = "two_documents"    # e.g. the RHP and the price band advertisement
    TWO_PAGES = "two_pages"            # the same document printing the figure twice: a consistency check only


class ValidationStatus(StrEnum):
    EXTRACTED = "Extracted"
    AUTO_VALIDATED = "Auto-validated"
    CONFLICT = "Conflict"
    REVIEWER_CONFIRMED = "Reviewer-confirmed"
    OVERRIDDEN = "Overridden"
    REVIEWER_ENTERED = "Reviewer-entered"


class Availability(StrEnum):
    AVAILABLE = "Available"
    NOT_AVAILABLE_CRITICAL = "Not available critical"
    NOT_AVAILABLE_NON_CRITICAL = "Not available non-critical"
    NOT_APPLICABLE = "Not applicable"      # set by a rule, never by the LLM
    PENDING = "Pending"


class ExtractionMethod(StrEnum):
    PARSER = "Parser"      # method A: table parser on the text layer
    VISION = "Vision"      # method B: vision model on the page image
    OCR = "OCR"
    TEXT = "Text"          # non-table fields from the text layer


# --- Calculated Metric Record (§5.2) --------------------------------------------------------------------------
class MetricExceptionStatus(StrEnum):
    NONE = "None"
    DIVISION_BY_ZERO = "Division by zero"
    NEGATIVE_DENOMINATOR = "Negative denominator"
    NON_COMPARABLE_PERIOD = "Non-comparable period"
    UNSUPPORTED = "Unsupported (missing input)"
    CONFLICT_IN_INPUT = "Conflict in input"


# --- Compliance Test Record (§5.3) ----------------------------------------------------------------------------
class RuleStatus(StrEnum):
    PASS = "Pass"
    FAIL = "Fail"
    CONDITIONAL = "Conditional"
    MANUAL_REVIEW = "Manual review"


# --- IC Note Section (§5.4) and case approval -----------------------------------------------------------------
class SectionReviewStatus(StrEnum):
    DRAFT = "Draft"
    IN_REVIEW = "In review"
    APPROVED = "Approved"
    CHANGES_REQUESTED = "Changes requested"
    CHANGES_SINCE_APPROVAL = "Changes since approval"


class ApprovalStatus(StrEnum):
    DRAFT = "Draft"
    IN_REVIEW = "In review"
    APPROVED = "Approved"
    CHANGES_REQUESTED = "Changes requested"


# --- Exceptions (§9.2) ----------------------------------------------------------------------------------------
class ExceptionType(StrEnum):
    MISSING_FIELD = "Missing field"
    CONFLICTING_VALUE = "Conflicting value"
    STALE_MARKET_DATA = "Stale market data"
    POST_DECISION_DATA = "Post-decision data"
    UNSUPPORTED_CALCULATION = "Unsupported calculation"
    CALCULATION_GUARD = "Calculation guard"
    LOW_CONFIDENCE = "Low confidence"
    ACCOUNTING_CHECK_FAILED = "Accounting check failed"
    EXCEL_MISMATCH = "Excel mismatch"
    POLICY_BREACH = "Policy breach"
    POLICY_UNCERTAINTY = "Policy uncertainty"
    NARRATIVE_GUARD = "Narrative guard"
    STALE_NARRATIVE = "Stale narrative"
    PIPELINE_FAILURE = "Pipeline failure"


class Severity(StrEnum):
    CRITICAL = "Critical"
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"


class ExceptionStatus(StrEnum):
    OPEN = "Open"
    RESOLVED = "Resolved"
    ACCEPTED_AS_RISK = "Accepted as risk"


# --- documents (§4.1) -----------------------------------------------------------------------------------------
class DocumentType(StrEnum):
    """Values match the source names in catalogue/source_hierarchy.yaml."""
    RHP = "rhp"
    DRHP = "drhp"
    RHP_ADDENDUM = "rhp_addendum"
    ANCHOR_FILING = "anchor_filing"
    PRICE_BAND_AD_EN = "price_band_ad_en"
    PRICE_BAND_AD_HI = "price_band_ad_hi"
    OFFICIAL_FILING = "official_filing"          # exchange, issuer or lead-manager filing
    INVESTMENT_POLICY = "investment_policy"
    EXPOSURE_SUMMARY = "exposure_summary"
    APPROVED_SNAPSHOT = "approved_snapshot"
    RATING_RATIONALE = "rating_rationale"
    TEMPLATE = "template"
    PREVIOUS_NOTE = "previous_note"              # format reference only; never passed to extractors


class DocumentScope(StrEnum):
    CASE = "case"
    BANK = "bank"          # policy extract, exposure summary: stored once, referenced by cases


class Confidentiality(StrEnum):
    PUBLIC = "Public"
    INTERNAL = "Internal"
    CONFIDENTIAL = "Confidential"


class ClassificationMethod(StrEnum):
    RULE = "rule"
    LLM = "llm"
    NONE = "none"


# --- case (§5.6) ----------------------------------------------------------------------------------------------
class IpoType(StrEnum):
    MAINBOARD = "Mainboard"
    SME = "SME"


class IssueType(StrEnum):
    """Values match catalogue/fields.yaml (issue.type)."""
    FRESH = "fresh"
    OFS = "ofs"
    BOTH = "both"


class CommitmentStatus(StrEnum):
    APPROVED = "approved"
    BID_PLACED = "bid placed"
    ALLOTTED = "allotted"
    RELEASED = "released"


# --- users (§10.1) --------------------------------------------------------------------------------------------
class Role(StrEnum):
    ANALYST = "Analyst"
    REVIEWER = "Reviewer"
    IC_MEMBER = "IC member"
    ADMIN = "Admin"
    DEMO_VIEWER = "Demo viewer"
