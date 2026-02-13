from __future__ import annotations

from mcp_server.bill_audit_server import (
    audit_bill_for_duplicates,
    detect_potential_compliance_violations,
    draft_dispute_letter,
    flag_common_compliance_review_issues,
    parse_bill_text,
)


SAMPLE_BILL = """\
01/02/2026  99213  Office visit established patient   $150.00
01/02/2026  99213  Office visit established patient   $150.00
01/02/2026  Out-of-network surcharge                 $320.00
01/02/2026  Preventive screening copay                $40.00
01/02/2026  Supplies                              $45.00
01/02/2026  Facility fee                          $250.00
"""


def test_parse_bill_text_returns_items() -> None:
    parsed = parse_bill_text(SAMPLE_BILL)
    assert parsed["ok"] is True
    assert len(parsed["items"]) == 6
    assert parsed["items"][0]["code"] == "99213"
    assert parsed["items"][0]["amount"] == "150.00"


def test_duplicate_audit_finds_duplicates() -> None:
    parsed = parse_bill_text(SAMPLE_BILL)
    audit = audit_bill_for_duplicates(parsed)
    assert audit["ok"] is True
    assert len(audit["duplicates"]) >= 1


def test_compliance_flags_generated() -> None:
    parsed = parse_bill_text(SAMPLE_BILL)
    flags = flag_common_compliance_review_issues(parsed)
    assert flags["ok"] is True
    assert any(item["category"] == "facility_fee_review" for item in flags["flags"])


def test_dispute_letter_template() -> None:
    legal = detect_potential_compliance_violations(parse_bill_text(SAMPLE_BILL))
    legal_refs: list[str] = []
    for violation in legal["violations"]:
        for ref in violation["legal_basis"]:
            if ref not in legal_refs:
                legal_refs.append(ref)

    letter = draft_dispute_letter(
        patient_name="Jane Doe",
        account_or_invoice="INV-12345",
        provider_name="Example Hospital",
        service_date="01/02/2026",
        issues_summary="- Possible duplicate line items.",
        legal_references=legal_refs,
    )
    assert letter["ok"] is True
    assert "INV-12345" in letter["subject"]
    assert "No Surprises Act" in letter["body"]


def test_potential_legal_violations_detected() -> None:
    parsed = parse_bill_text(SAMPLE_BILL)
    legal = detect_potential_compliance_violations(parsed)
    assert legal["ok"] is True
    assert any(item["category"] == "potential_surprise_billing" for item in legal["violations"])
