from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class AuditState(TypedDict, total=False):
    bill_text: str
    patient_name: str
    account_or_invoice: str
    provider_name: str
    service_date: str
    parsed_bill: dict[str, Any]
    duplicate_audit: dict[str, Any]
    compliance_review: dict[str, Any]
    legal_review: dict[str, Any]
    dispute_letter: dict[str, Any]


def _server_script_path() -> Path:
    return Path(__file__).resolve().parents[1] / "mcp_server" / "bill_audit_server.py"


def _extract_structured_content(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        return structured
    if isinstance(result, dict):
        return result
    return {}


async def _call_tool(tool_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(_server_script_path())],
    )

    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, payload)
            return _extract_structured_content(result)


async def parse_bill_node(state: AuditState) -> AuditState:
    parsed = await _call_tool("parse_bill_text", {"bill_text": state["bill_text"]})
    return {"parsed_bill": parsed}


async def audit_duplicates_node(state: AuditState) -> AuditState:
    duplicates = await _call_tool("audit_bill_for_duplicates", {"parsed_bill": state["parsed_bill"]})
    return {"duplicate_audit": duplicates}


async def compliance_flags_node(state: AuditState) -> AuditState:
    flags = await _call_tool("flag_common_compliance_review_issues", {"parsed_bill": state["parsed_bill"]})
    return {"compliance_review": flags}


async def dispute_letter_node(state: AuditState) -> AuditState:
    duplicate_summary = state.get("duplicate_audit", {}).get("summary", "")
    compliance_summary = state.get("compliance_review", {}).get("summary", "")
    legal_summary = state.get("legal_review", {}).get("summary", "")
    issues_summary = f"- {duplicate_summary}\n- {compliance_summary}\n- {legal_summary}".strip()
    legal_references: list[str] = []
    for violation in state.get("legal_review", {}).get("violations", []):
        for ref in violation.get("legal_basis", []):
            if ref not in legal_references:
                legal_references.append(ref)

    letter = await _call_tool(
        "draft_dispute_letter",
        {
            "patient_name": state["patient_name"],
            "account_or_invoice": state["account_or_invoice"],
            "provider_name": state["provider_name"],
            "service_date": state["service_date"],
            "issues_summary": issues_summary,
            "legal_references": legal_references,
        },
    )
    return {"dispute_letter": letter}


async def legal_review_node(state: AuditState) -> AuditState:
    legal_review = await _call_tool("detect_potential_compliance_violations", {"parsed_bill": state["parsed_bill"]})
    return {"legal_review": legal_review}


def build_audit_graph():
    graph = StateGraph(AuditState)
    graph.add_node("parse_bill", parse_bill_node)
    graph.add_node("audit_duplicates", audit_duplicates_node)
    graph.add_node("compliance_flags", compliance_flags_node)
    graph.add_node("legal_review", legal_review_node)
    graph.add_node("draft_dispute_letter", dispute_letter_node)

    graph.add_edge(START, "parse_bill")
    graph.add_edge("parse_bill", "audit_duplicates")
    graph.add_edge("audit_duplicates", "compliance_flags")
    graph.add_edge("compliance_flags", "legal_review")
    graph.add_edge("legal_review", "draft_dispute_letter")
    graph.add_edge("draft_dispute_letter", END)
    return graph.compile()


async def run_audit_workflow(
    bill_text: str,
    patient_name: str,
    account_or_invoice: str,
    provider_name: str,
    service_date: str,
) -> AuditState:
    app = build_audit_graph()
    return await app.ainvoke(
        {
            "bill_text": bill_text,
            "patient_name": patient_name,
            "account_or_invoice": account_or_invoice,
            "provider_name": provider_name,
            "service_date": service_date,
        }
    )


def run_audit_workflow_sync(
    bill_text: str,
    patient_name: str,
    account_or_invoice: str,
    provider_name: str,
    service_date: str,
) -> AuditState:
    return asyncio.run(
        run_audit_workflow(
            bill_text=bill_text,
            patient_name=patient_name,
            account_or_invoice=account_or_invoice,
            provider_name=provider_name,
            service_date=service_date,
        )
    )
