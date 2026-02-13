from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, Field

from mcp.server.fastmcp import FastMCP


# -----------------------------
# Data models
# -----------------------------

class LineItem(BaseModel):
    line_no: int = Field(..., ge=1)
    raw: str

    # Optional structured fields (best-effort extraction)
    date: str | None = None
    code: str | None = None
    description: str | None = None
    qty: int | None = Field(default=None, ge=1)
    amount: str | None = None  # keep as string to avoid locale parsing issues


class BillParseResult(BaseModel):
    ok: bool
    items: list[LineItem]
    notes: list[str] = Field(default_factory=list)


class DuplicateFinding(BaseModel):
    type: str  # e.g., "exact_duplicate", "same_code_same_amount"
    line_nos: list[int]
    explanation: str


class ComplianceFlag(BaseModel):
    # NOTE: We intentionally do NOT claim illegality here.
    # These are "review flags" that often require documentation / payer rules / jurisdiction.
    category: str  # e.g., "non_itemized", "unbundling_suspected", "facility_fee_review"
    line_nos: list[int] = Field(default_factory=list)
    explanation: str
    recommendation: str


class PotentialViolation(BaseModel):
    category: str
    line_nos: list[int] = Field(default_factory=list)
    severity: str  # low | medium | high
    explanation: str
    legal_basis: list[str] = Field(default_factory=list)
    recommendation: str


class AuditResult(BaseModel):
    ok: bool
    duplicates: list[DuplicateFinding] = Field(default_factory=list)
    flags: list[ComplianceFlag] = Field(default_factory=list)
    summary: str


class LegalReviewResult(BaseModel):
    ok: bool
    violations: list[PotentialViolation] = Field(default_factory=list)
    summary: str
    disclaimer: str


class DisputeLetter(BaseModel):
    ok: bool
    subject: str
    body: str
    attachments_checklist: list[str]


# -----------------------------
# Simple parsing helpers
# -----------------------------

_money_explicit_re = re.compile(r"\$\s*\d{1,3}(?:,\d{3})*(?:\.\d{2})?|\$\s*\d+(?:\.\d{2})?")
_money_decimal_re = re.compile(r"\b\d{1,3}(?:,\d{3})*\.\d{2}\b|\b\d+\.\d{2}\b")


def _clean_money(s: str) -> str | None:
    # Prefer explicit currency values, then decimal numbers. Pick the last match to avoid dates.
    explicit = _money_explicit_re.findall(s)
    decimal = _money_decimal_re.findall(s)
    candidates = explicit or decimal
    if not candidates:
        return None
    amt = candidates[-1].replace("$", "").replace(",", "").strip()
    try:
        Decimal(amt)
        return amt
    except (InvalidOperation, ValueError):
        return None


def _guess_code(s: str) -> str | None:
    for token in re.findall(r"[A-Z0-9]+", s.upper()):
        if re.fullmatch(r"[A-Z]\d{4}", token):
            return token
        if re.fullmatch(r"\d{5}", token):
            return token
        # Keep 4-digit+letter codes but skip year-like 4-digit numeric values.
        if re.fullmatch(r"\d{4}[A-Z]", token):
            return token
    return None


def _normalize_text(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip()).lower()


def _contains_any(text: str, terms: list[str]) -> bool:
    return any(term in text for term in terms)


# -----------------------------
# MCP Server (FastMCP) + Tools
# -----------------------------
# FastMCP is the current recommended API in the official Python SDK quickstart/docs. :contentReference[oaicite:4]{index=4}

mcp = FastMCP("Medical Bill Audit Server", json_response=True)


@mcp.tool()
def parse_bill_text(bill_text: str) -> dict[str, Any]:
    """
    Parse an itemized medical bill pasted as plain text into line items.

    Input: raw pasted bill text (ideally with one line item per line).
    Output: structured list of line items with best-effort extraction.
    """
    lines = [ln.strip() for ln in bill_text.splitlines() if ln.strip()]
    items: list[LineItem] = []
    notes: list[str] = []

    if not lines:
        return BillParseResult(ok=False, items=[], notes=["No text provided."]).model_dump()

    for idx, raw in enumerate(lines, start=1):
        code = _guess_code(raw)
        amount = _clean_money(raw)

        desc = raw
        if code:
            desc = desc.replace(code, "").strip()
        if amount:
            desc = desc.replace(amount, "").replace("$", "").strip()

        items.append(
            LineItem(
                line_no=idx,
                raw=raw,
                code=code,
                description=desc if desc else None,
                amount=amount,
            )
        )

    notes.append("Parsing is heuristic. Best results: one charge per line, include codes and amounts.")

    return BillParseResult(ok=True, items=items, notes=notes).model_dump()


@mcp.tool()
def audit_bill_for_duplicates(parsed_bill: dict[str, Any]) -> dict[str, Any]:
    """
    Detect likely duplicate billing patterns.

    Looks for:
    - exact duplicate lines
    - same (code + amount) repeated multiple times
    """
    try:
        bill = BillParseResult(**parsed_bill)
    except Exception as e:
        return AuditResult(ok=False, summary=f"Invalid parsed_bill input: {e}").model_dump()

    norm_map: dict[str, list[int]] = {}
    code_amt_map: dict[str, list[int]] = {}

    for it in bill.items:
        norm = _normalize_text(it.raw)
        norm_map.setdefault(norm, []).append(it.line_no)

        if it.code and it.amount:
            key = f"{it.code}|{it.amount}"
            code_amt_map.setdefault(key, []).append(it.line_no)

    duplicates: list[DuplicateFinding] = []

    for _, line_nos in norm_map.items():
        if len(line_nos) >= 2:
            duplicates.append(
                DuplicateFinding(
                    type="exact_duplicate",
                    line_nos=line_nos,
                    explanation="These line items look text-identical after normalization.",
                )
            )

    for key, line_nos in code_amt_map.items():
        if len(line_nos) >= 2:
            code, amt = key.split("|", 1)
            duplicates.append(
                DuplicateFinding(
                    type="same_code_same_amount",
                    line_nos=line_nos,
                    explanation=f"Same code and amount repeated (code={code}, amount={amt}). Verify if legitimately repeated (e.g., multiple units/dates).",
                )
            )

    summary = "No obvious duplicates found." if not duplicates else f"Found {len(duplicates)} possible duplicate patterns."
    return AuditResult(ok=True, duplicates=duplicates, flags=[], summary=summary).model_dump()


@mcp.tool()
def flag_common_compliance_review_issues(parsed_bill: dict[str, Any]) -> dict[str, Any]:
    """
    Add conservative 'review flags' commonly used in bill audits.

    IMPORTANT: This does NOT assert illegality. It flags items that often merit documentation,
    contract review, or payer policy verification.
    """
    try:
        bill = BillParseResult(**parsed_bill)
    except Exception as e:
        return AuditResult(ok=False, summary=f"Invalid parsed_bill input: {e}").model_dump()

    flags: list[ComplianceFlag] = []

    facility_lines = [it.line_no for it in bill.items if "facility fee" in _normalize_text(it.raw)]
    if facility_lines:
        flags.append(
            ComplianceFlag(
                category="facility_fee_review",
                line_nos=facility_lines,
                explanation="Facility fees can be legitimate but are frequently disputed; require itemization and basis (site-of-service, policy).",
                recommendation="Request itemized codes and site-of-service justification; ask for payer policy basis if billed to insurance.",
            )
        )

    supply_lines = [it.line_no for it in bill.items if "supplies" in _normalize_text(it.raw) and it.amount is not None]
    if supply_lines:
        flags.append(
            ComplianceFlag(
                category="non_itemized_supplies",
                line_nos=supply_lines,
                explanation="Supply charges are often disputable if not itemized (no description, unit cost, quantity).",
                recommendation="Request an itemized supply list with quantities, unit prices, and medical necessity documentation.",
            )
        )

    missing_code = [it.line_no for it in bill.items if not it.code]
    if len(missing_code) >= max(3, len(bill.items) // 2):
        flags.append(
            ComplianceFlag(
                category="insufficient_coding_detail",
                line_nos=missing_code[:25],
                explanation="Many lines lack recognizable billing codes; this can hinder validation and appeals.",
                recommendation="Request a fully coded itemized statement (CPT/HCPCS/Revenue codes as applicable).",
            )
        )

    summary = "Generated conservative review flags (not legal conclusions)."
    return AuditResult(ok=True, duplicates=[], flags=flags, summary=summary).model_dump()


@mcp.tool()
def detect_potential_compliance_violations(parsed_bill: dict[str, Any]) -> dict[str, Any]:
    """
    Detect potential billing patterns that may violate U.S. healthcare billing protections.

    IMPORTANT:
    - This is a rule-based screener, not legal advice.
    - Findings are "potential violations" that need plan/payer/jurisdiction validation.
    """
    try:
        bill = BillParseResult(**parsed_bill)
    except Exception as e:
        return LegalReviewResult(
            ok=False,
            summary=f"Invalid parsed_bill input: {e}",
            disclaimer="No legal determination was made.",
        ).model_dump()

    violations: list[PotentialViolation] = []
    normalized_lines = {it.line_no: _normalize_text(it.raw) for it in bill.items}

    # No Surprises Act: look for explicit balance-billing style charges.
    nsa_terms = [
        "balance bill",
        "balance billing",
        "out-of-network surcharge",
        "oon surcharge",
        "surprise bill",
        "surprise billing fee",
    ]
    nsa_lines = [ln for ln, txt in normalized_lines.items() if _contains_any(txt, nsa_terms)]
    if nsa_lines:
        violations.append(
            PotentialViolation(
                category="potential_surprise_billing",
                line_nos=nsa_lines,
                severity="high",
                explanation="Line items include terms commonly associated with prohibited balance billing for protected services.",
                legal_basis=[
                    "No Surprises Act (42 U.S.C. 300gg-111)",
                    "45 CFR Part 149 (Federal surprise billing protections)",
                ],
                recommendation="Request confirmation that the claim was adjudicated under No Surprises Act protections and ask for corrected patient responsibility.",
            )
        )

    # Preventive service cost-sharing may be restricted when coverage conditions are met.
    preventive_terms = ["preventive", "wellness", "screening", "annual physical"]
    cost_share_terms = ["copay", "co-pay", "coinsurance", "deductible", "patient responsibility"]
    preventive_cost_share_lines = [
        ln
        for ln, txt in normalized_lines.items()
        if _contains_any(txt, preventive_terms) and _contains_any(txt, cost_share_terms)
    ]
    if preventive_cost_share_lines:
        violations.append(
            PotentialViolation(
                category="potential_preventive_cost_sharing_violation",
                line_nos=preventive_cost_share_lines,
                severity="medium",
                explanation="Preventive service lines appear to include patient cost-sharing language that may be restricted for qualifying preventive services.",
                legal_basis=[
                    "Public Health Service Act section 2713 (42 U.S.C. 300gg-13)",
                ],
                recommendation="Request coding validation (modifier, diagnosis, and network status) and a reprocessed claim if preventive-service protections apply.",
            )
        )

    # Duplicate lines can be recast as possible overbilling risk when exact duplicates are present.
    norm_map: dict[str, list[int]] = {}
    for it in bill.items:
        norm_map.setdefault(_normalize_text(it.raw), []).append(it.line_no)
    duplicate_lines = [line_nos for line_nos in norm_map.values() if len(line_nos) >= 2]
    if duplicate_lines:
        for line_nos in duplicate_lines:
            violations.append(
                PotentialViolation(
                    category="potential_duplicate_charge_overbilling",
                    line_nos=line_nos,
                    severity="medium",
                    explanation="Duplicate charge lines may indicate overbilling unless supported by distinct units/times/clinicians.",
                    legal_basis=[
                        "False Claims Act risk framework (31 U.S.C. 3729) for knowingly improper duplicate claims",
                    ],
                    recommendation="Request corrected claim lines, unit-level documentation, and account adjustment for unsupported duplicates.",
                )
            )

    summary = "No high-confidence violation patterns found." if not violations else f"Detected {len(violations)} potential compliance violation pattern(s)."
    return LegalReviewResult(
        ok=True,
        violations=violations,
        summary=summary,
        disclaimer="Potential compliance indicators only. Not legal advice or a definitive legal determination.",
    ).model_dump()


@mcp.tool()
def draft_dispute_letter(
    patient_name: str,
    account_or_invoice: str,
    provider_name: str,
    service_date: str,
    issues_summary: str,
    legal_references: list[str] | None = None,
) -> dict[str, Any]:
    """
    Draft a dispute letter TEMPLATE that:
    - disputes charges
    - requests itemization + records
    - requests hold on collections
    - avoids claiming definitive legal violations
    """
    subject = f"Request for Itemized Statement and Dispute of Charges - {account_or_invoice}"

    legal_section = ""
    if legal_references:
        unique_refs = []
        for ref in legal_references:
            if ref not in unique_refs:
                unique_refs.append(ref)
        refs_text = "\n".join(f"- {ref}" for ref in unique_refs)
        legal_section = f"""
Potential compliance concerns for review:
{refs_text}
"""

    body = f"""To: Billing Department, {provider_name}

Re: Dispute of Charges / Request for Documentation
Patient: {patient_name}
Account/Invoice: {account_or_invoice}
Date(s) of Service: {service_date}

Hello,

I am writing to dispute portions of the bill associated with the account/invoice referenced above and to request supporting documentation so I can validate the charges.

Summary of concerns (preliminary):
{issues_summary}
{legal_section}

Requests:
1) Please provide a fully itemized statement that includes billing codes (CPT/HCPCS and revenue codes where applicable), line-item descriptions, quantities/units, and the charge amount per line.
2) Please provide supporting documentation for the disputed line items, such as physician orders and clinical/billing notes relevant to the billed services.
3) If any claim has been submitted to insurance, please provide claim details and/or EOB information related to these charges.
4) Please place this account on hold (including any collection activity) while this dispute and documentation request is pending.
5) If any disputed line remains, please identify the specific legal/policy basis relied upon for each charge and the internal appeal path.

This letter is not a waiver of any rights. I am requesting the above information so I can reconcile the bill and determine the appropriate next steps.

Sincerely,
{patient_name}
"""

    attachments = [
        "Copy of the bill / statement received",
        "Any EOBs (Explanation of Benefits) if insured",
        "Any prior payment receipts",
        "Any correspondence with the provider/billing department",
    ]

    return DisputeLetter(ok=True, subject=subject, body=body, attachments_checklist=attachments).model_dump()


def main() -> None:
    # FastMCP can run as a stdio server by default for local tool workflows.
    mcp.run()


if __name__ == "__main__":
    main()
