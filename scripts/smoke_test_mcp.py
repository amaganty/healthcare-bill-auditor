from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


SAMPLE_BILL = """\
01/02/2026  99213  Office visit established patient   $150.00
01/02/2026  99213  Office visit established patient   $150.00
01/02/2026  Out-of-network surcharge                 $320.00
01/02/2026  Preventive screening copay                $40.00
01/02/2026  Supplies                              $45.00
01/02/2026  Facility fee                          $250.00
"""


async def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    server_script = project_root / "mcp_server" / "bill_audit_server.py"

    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(server_script)],
    )

    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            tools = await session.list_tools()
            print("Available tools:", [t.name for t in tools.tools])

            parsed = await session.call_tool("parse_bill_text", {"bill_text": SAMPLE_BILL})
            print("\nparse_bill_text result:\n", parsed.structuredContent)

            dupes = await session.call_tool("audit_bill_for_duplicates", {"parsed_bill": parsed.structuredContent})
            print("\naudit_bill_for_duplicates result:\n", dupes.structuredContent)

            flags = await session.call_tool("flag_common_compliance_review_issues", {"parsed_bill": parsed.structuredContent})
            print("\nflag_common_compliance_review_issues result:\n", flags.structuredContent)

            legal = await session.call_tool("detect_potential_compliance_violations", {"parsed_bill": parsed.structuredContent})
            print("\ndetect_potential_compliance_violations result:\n", legal.structuredContent)

            issues_summary = (
                "- Possible duplicate line items detected.\n"
                "- Non-itemized supplies and facility fee require review and documentation.\n"
                "- Potential compliance violations require legal/policy justification."
            )
            legal_refs: list[str] = []
            for violation in legal.structuredContent.get("violations", []):
                for reference in violation.get("legal_basis", []):
                    if reference not in legal_refs:
                        legal_refs.append(reference)

            letter = await session.call_tool(
                "draft_dispute_letter",
                {
                    "patient_name": "Jane Doe",
                    "account_or_invoice": "INV-12345",
                    "provider_name": "Example Hospital",
                    "service_date": "01/02/2026",
                    "issues_summary": issues_summary,
                    "legal_references": legal_refs,
                },
            )
            print("\ndraft_dispute_letter result:\n", letter.structuredContent)


if __name__ == "__main__":
    asyncio.run(main())
