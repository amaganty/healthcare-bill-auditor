from __future__ import annotations

import asyncio

from app.langgraph_workflow import run_audit_workflow


SAMPLE_BILL = """\
01/02/2026  99213  Office visit established patient   $150.00
01/02/2026  99213  Office visit established patient   $150.00
01/02/2026  Out-of-network surcharge                 $320.00
01/02/2026  Preventive screening copay                $40.00
01/02/2026  Supplies                              $45.00
01/02/2026  Facility fee                          $250.00
"""


def test_langgraph_workflow_end_to_end() -> None:
    result = asyncio.run(
        run_audit_workflow(
            bill_text=SAMPLE_BILL,
            patient_name="Jane Doe",
            account_or_invoice="INV-12345",
            provider_name="Example Hospital",
            service_date="01/02/2026",
        )
    )

    assert result["parsed_bill"]["ok"] is True
    assert result["duplicate_audit"]["ok"] is True
    assert result["compliance_review"]["ok"] is True
    assert result["legal_review"]["ok"] is True
    assert len(result["legal_review"]["violations"]) >= 1
    assert result["dispute_letter"]["ok"] is True
    assert "No Surprises Act" in result["dispute_letter"]["body"]
