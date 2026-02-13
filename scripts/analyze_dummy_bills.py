from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.langgraph_workflow import run_audit_workflow_sync


def main() -> None:
    dummy_dir = PROJECT_ROOT / "data" / "dummy_bills"
    bill_files = sorted(dummy_dir.glob("*.txt"))

    for bill_file in bill_files:
        bill_text = bill_file.read_text(encoding="utf-8")
        result = run_audit_workflow_sync(
            bill_text=bill_text,
            patient_name="John Example",
            account_or_invoice=f"DEMO-{bill_file.stem.upper()}",
            provider_name="Demo Hospital",
            service_date="2026-02-01",
        )
        print(f"\n=== {bill_file.name} ===")
        print(
            json.dumps(
                {
                    "duplicate_summary": result.get("duplicate_audit", {}).get("summary"),
                    "compliance_summary": result.get("compliance_review", {}).get("summary"),
                    "legal_summary": result.get("legal_review", {}).get("summary"),
                    "legal_count": len(result.get("legal_review", {}).get("violations", [])),
                    "letter_subject": result.get("dispute_letter", {}).get("subject"),
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
