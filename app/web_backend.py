from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from typing import Any, Generator

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl import load_workbook
from pydantic import BaseModel, Field
from pypdf import PdfReader
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from docx import Document
import csv
import xlrd

from mcp_server.bill_audit_server import (
    audit_bill_for_duplicates,
    detect_potential_compliance_violations,
    draft_dispute_letter,
    flag_common_compliance_review_issues,
    parse_bill_text,
)


ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "app" / "web"
DUMMY_DIR = ROOT / "data" / "dummy_bills"

app = FastAPI(title="Healthcare Bill Auditor UI")


class ReportRequest(BaseModel):
    file_name: str
    result: dict[str, Any] = Field(default_factory=dict)


def _event(payload: dict[str, Any]) -> str:
    return json.dumps(payload) + "\n"


def _legal_refs(legal_review: dict[str, Any]) -> list[str]:
    refs: list[str] = []
    for violation in legal_review.get("violations", []):
        for ref in violation.get("legal_basis", []):
            if ref not in refs:
                refs.append(ref)
    return refs


def _to_amount(value: Any) -> float:
    if value is None:
        return 0.0
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return 0.0


def _estimate_savings(result: dict[str, Any]) -> dict[str, Any]:
    items = result.get("parsed_bill", {}).get("items", [])
    amount_by_line = {it.get("line_no"): _to_amount(it.get("amount")) for it in items}

    duplicate_savings = 0.0
    for finding in result.get("duplicate_audit", {}).get("duplicates", []):
        if finding.get("type") != "exact_duplicate":
            continue
        line_nos = finding.get("line_nos", [])
        for line_no in line_nos[1:]:
            duplicate_savings += amount_by_line.get(line_no, 0.0)

    legal_line_nos: set[int] = set()
    for violation in result.get("legal_review", {}).get("violations", []):
        if violation.get("category") == "potential_duplicate_charge_overbilling":
            continue
        for line_no in violation.get("line_nos", []):
            legal_line_nos.add(line_no)
    legal_savings = sum(amount_by_line.get(line_no, 0.0) for line_no in legal_line_nos)

    compliance_categories = {"facility_fee_review", "non_itemized_supplies"}
    compliance_line_nos: set[int] = set()
    for flag in result.get("compliance_review", {}).get("flags", []):
        if flag.get("category") in compliance_categories:
            for line_no in flag.get("line_nos", []):
                compliance_line_nos.add(line_no)
    compliance_savings = sum(amount_by_line.get(line_no, 0.0) for line_no in compliance_line_nos)

    total_potential_savings = duplicate_savings + legal_savings + compliance_savings
    return {
        "duplicate_savings": round(duplicate_savings, 2),
        "legal_savings": round(legal_savings, 2),
        "compliance_savings": round(compliance_savings, 2),
        "total_potential_savings": round(total_potential_savings, 2),
        "note": "Potential savings estimate based on duplicate and reviewable disputed charges.",
    }


def _line_wrap(text: str, max_len: int = 92) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= max_len:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def _decode_bytes(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="ignore")


def _extract_pdf_text(content: bytes) -> str:
    reader = PdfReader(BytesIO(content))
    chunks: list[str] = []
    for page in reader.pages:
        chunks.append(page.extract_text() or "")
    return "\n".join(chunks).strip()


def _extract_docx_text(content: bytes) -> str:
    doc = Document(BytesIO(content))
    lines = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                lines.append("  ".join(cells))
    return "\n".join(lines).strip()


def _extract_xlsx_text(content: bytes) -> str:
    wb = load_workbook(BytesIO(content), read_only=True, data_only=True)
    lines: list[str] = []
    for sheet in wb.worksheets:
        lines.append(f"Sheet: {sheet.title}")
        for row in sheet.iter_rows(values_only=True):
            values = [str(v).strip() for v in row if v is not None and str(v).strip()]
            if values:
                lines.append("  ".join(values))
    return "\n".join(lines).strip()


def _extract_xls_text(content: bytes) -> str:
    wb = xlrd.open_workbook(file_contents=content)
    lines: list[str] = []
    for sheet in wb.sheets():
        lines.append(f"Sheet: {sheet.name}")
        for i in range(sheet.nrows):
            row_vals = [str(v).strip() for v in sheet.row_values(i) if str(v).strip()]
            if row_vals:
                lines.append("  ".join(row_vals))
    return "\n".join(lines).strip()


def _extract_csv_text(content: bytes) -> str:
    text = _decode_bytes(content)
    reader = csv.reader(text.splitlines())
    lines: list[str] = []
    for row in reader:
        row_vals = [cell.strip() for cell in row if cell.strip()]
        if row_vals:
            lines.append("  ".join(row_vals))
    return "\n".join(lines).strip()


def _extract_doc_text_best_effort(content: bytes) -> str:
    # Legacy .doc parsing without external Office runtime: extract printable chunks as best-effort.
    raw = _decode_bytes(content)
    tokens = [tok.strip() for tok in raw.split("\x00") if len(tok.strip()) >= 4]
    return "\n".join(tokens[:4000]).strip()


def _extract_bill_text(file_name: str, content: bytes) -> str:
    suffix = Path(file_name).suffix.lower()
    if suffix in {".txt"}:
        return _decode_bytes(content).strip()
    if suffix in {".csv"}:
        return _extract_csv_text(content)
    if suffix in {".pdf"}:
        return _extract_pdf_text(content)
    if suffix in {".docx"}:
        return _extract_docx_text(content)
    if suffix in {".doc"}:
        return _extract_doc_text_best_effort(content)
    if suffix in {".xlsx"}:
        return _extract_xlsx_text(content)
    if suffix in {".xls"}:
        return _extract_xls_text(content)
    raise HTTPException(
        status_code=400,
        detail="Unsupported file type. Use txt, pdf, docx, doc, xlsx, xls, or csv.",
    )


def _build_report_pdf(file_name: str, result: dict[str, Any]) -> bytes:
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=LETTER)
    width, height = LETTER
    y = height - 0.8 * inch

    def draw_heading(text: str) -> None:
        nonlocal y
        if y < 1.2 * inch:
            pdf.showPage()
            y = height - 0.8 * inch
        pdf.setFont("Helvetica-Bold", 12)
        pdf.drawString(0.8 * inch, y, text)
        y -= 0.24 * inch

    def draw_line(text: str, bullet: bool = False) -> None:
        nonlocal y
        lines = _line_wrap(text)
        for i, line in enumerate(lines):
            if y < 0.8 * inch:
                pdf.showPage()
                y = height - 0.8 * inch
            pdf.setFont("Helvetica", 10)
            prefix = "- " if bullet and i == 0 else "  "
            pdf.drawString(0.9 * inch, y, f"{prefix}{line}")
            y -= 0.18 * inch

    savings = result.get("savings_estimate", {})
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(0.8 * inch, y, "Healthcare Bill Audit Report")
    y -= 0.28 * inch
    pdf.setFont("Helvetica", 10)
    pdf.drawString(0.8 * inch, y, f"Source file: {file_name}")
    y -= 0.20 * inch
    pdf.drawString(0.8 * inch, y, "Generated by Healthcare Bill Auditor")
    y -= 0.34 * inch

    draw_heading("Potential Savings Summary")
    draw_line(f"Total potential savings: ${savings.get('total_potential_savings', 0):,.2f}", bullet=True)
    draw_line(f"Duplicate charges: ${savings.get('duplicate_savings', 0):,.2f}", bullet=True)
    draw_line(f"Potential legal disputes: ${savings.get('legal_savings', 0):,.2f}", bullet=True)
    draw_line(f"Compliance-related disputed fees: ${savings.get('compliance_savings', 0):,.2f}", bullet=True)

    draw_heading("Duplicate Charge Findings")
    duplicates = result.get("duplicate_audit", {}).get("duplicates", [])
    if not duplicates:
        draw_line("No major duplicate findings.", bullet=True)
    for finding in duplicates:
        lines = ", ".join(str(x) for x in finding.get("line_nos", []))
        draw_line(f"{finding.get('type', 'duplicate').replace('_', ' ')} on line(s) {lines}.", bullet=True)
        draw_line(finding.get("explanation", ""))

    draw_heading("Compliance Flags")
    flags = result.get("compliance_review", {}).get("flags", [])
    if not flags:
        draw_line("No major compliance flags.", bullet=True)
    for flag in flags:
        lines = ", ".join(str(x) for x in flag.get("line_nos", []))
        draw_line(f"{flag.get('category', 'flag').replace('_', ' ')} on line(s) {lines}.", bullet=True)
        draw_line(flag.get("recommendation", ""))

    draw_heading("Potential Legal Issues")
    legal_issues = result.get("legal_review", {}).get("violations", [])
    if not legal_issues:
        draw_line("No major potential legal issues.", bullet=True)
    for issue in legal_issues:
        lines = ", ".join(str(x) for x in issue.get("line_nos", []))
        draw_line(f"{issue.get('category', 'issue').replace('_', ' ')} on line(s) {lines}.", bullet=True)
        draw_line(issue.get("explanation", ""))
        for basis in issue.get("legal_basis", []):
            draw_line(f"Legal basis: {basis}")

    draw_heading("Dispute Letter Draft")
    letter_body = result.get("dispute_letter", {}).get("body", "")
    for raw_line in letter_body.splitlines():
        draw_line(raw_line or " ")

    pdf.save()
    data = buffer.getvalue()
    buffer.close()
    return data


def run_analysis_stream(bill_text: str, file_name: str) -> Generator[str, None, None]:
    if not bill_text.strip():
        yield _event({"type": "error", "message": "Bill text is empty."})
        return

    yield _event({"type": "status", "stage": "ingestion", "message": f"Loaded {file_name}. Starting parse."})
    parsed = parse_bill_text(bill_text)
    yield _event(
        {
            "type": "thinking",
            "stage": "parse",
            "message": f"Parsed {len(parsed.get('items', []))} line items. Normalizing text and extracting codes/amounts.",
        }
    )

    duplicates = audit_bill_for_duplicates(parsed)
    yield _event(
        {
            "type": "thinking",
            "stage": "duplicates",
            "message": f"Checked duplicate heuristics. Found {len(duplicates.get('duplicates', []))} duplicate pattern(s).",
        }
    )

    compliance = flag_common_compliance_review_issues(parsed)
    yield _event(
        {
            "type": "thinking",
            "stage": "compliance",
            "message": f"Applied conservative compliance flags. Produced {len(compliance.get('flags', []))} review flag(s).",
        }
    )

    legal = detect_potential_compliance_violations(parsed)
    yield _event(
        {
            "type": "thinking",
            "stage": "legal",
            "message": f"Ran legal-pattern scanner. Identified {len(legal.get('violations', []))} potential violation pattern(s).",
        }
    )

    issues = "\n".join(
        [
            f"- {duplicates.get('summary', 'Duplicate analysis completed.')}",
            f"- {compliance.get('summary', 'Compliance review completed.')}",
            f"- {legal.get('summary', 'Legal review completed.')}",
        ]
    )
    letter = draft_dispute_letter(
        patient_name="UI Patient",
        account_or_invoice=f"UI-{file_name}",
        provider_name="Uploaded Provider",
        service_date="2026-02-13",
        issues_summary=issues,
        legal_references=_legal_refs(legal),
    )

    result = {
        "parsed_bill": parsed,
        "duplicate_audit": duplicates,
        "compliance_review": compliance,
        "legal_review": legal,
        "dispute_letter": letter,
    }
    result["savings_estimate"] = _estimate_savings(result)
    yield _event({"type": "result", "stage": "done", "message": "Analysis complete.", "result": result})


@app.post("/api/analyze")
async def analyze(file: UploadFile = File(...)) -> StreamingResponse:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Uploaded file has no filename.")
    content = await file.read()
    try:
        bill_text = _extract_bill_text(file.filename, content)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to parse file: {exc}") from exc
    if not bill_text.strip():
        raise HTTPException(status_code=400, detail="Could not extract readable content from the uploaded file.")

    stream = run_analysis_stream(bill_text, file.filename)
    return StreamingResponse(stream, media_type="application/x-ndjson")


@app.get("/api/dummy-bills")
def list_dummy_bills() -> dict[str, Any]:
    files = sorted([p.name for p in DUMMY_DIR.glob("*.txt")])
    return {"files": files}


@app.get("/api/dummy-bills/{bill_name}")
def get_dummy_bill(bill_name: str) -> dict[str, Any]:
    bill_path = DUMMY_DIR / bill_name
    if not bill_path.exists() or not bill_path.is_file():
        raise HTTPException(status_code=404, detail="Dummy bill not found.")
    return {"name": bill_name, "text": bill_path.read_text(encoding="utf-8")}


@app.post("/api/report-pdf")
def export_report_pdf(payload: ReportRequest) -> Response:
    pdf_bytes = _build_report_pdf(payload.file_name, payload.result)
    safe_name = payload.file_name.replace(".txt", "").replace(" ", "_")
    headers = {"Content-Disposition": f'attachment; filename="audit-report-{safe_name}.pdf"'}
    return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
