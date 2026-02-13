from __future__ import annotations

from io import BytesIO

from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from app.web_backend import app


def test_dummy_bill_list_and_fetch() -> None:
    client = TestClient(app)

    list_resp = client.get("/api/dummy-bills")
    assert list_resp.status_code == 200
    files = list_resp.json()["files"]
    assert "bill_duplicate_and_surprise.txt" in files

    fetch_resp = client.get("/api/dummy-bills/bill_duplicate_and_surprise.txt")
    assert fetch_resp.status_code == 200
    assert "Out-of-network surcharge" in fetch_resp.json()["text"]


def test_analyze_stream_returns_result_event() -> None:
    client = TestClient(app)
    payload = """01/02/2026  99213 Office visit established patient $150.00
01/02/2026  99213 Office visit established patient $150.00
01/02/2026  Out-of-network surcharge $320.00
"""
    resp = client.post(
        "/api/analyze",
        files={"file": ("sample.txt", payload.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 200
    assert '"type": "result"' in resp.text
    assert "potential_surprise_billing" in resp.text
    assert "total_potential_savings" in resp.text


def test_analyze_csv_upload_supported() -> None:
    client = TestClient(app)
    csv_payload = (
        "date,code,description,amount\n"
        "2026-01-02,99213,Office visit established patient,150.00\n"
        "2026-01-02,99213,Office visit established patient,150.00\n"
    )
    resp = client.post(
        "/api/analyze",
        files={"file": ("sample.csv", csv_payload.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 200
    assert '"type": "result"' in resp.text


def test_analyze_pdf_upload_supported() -> None:
    client = TestClient(app)
    buf = BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.drawString(50, 800, "01/02/2026  99213 Office visit established patient $150.00")
    pdf.drawString(50, 780, "01/02/2026  99213 Office visit established patient $150.00")
    pdf.save()
    payload = buf.getvalue()

    resp = client.post(
        "/api/analyze",
        files={"file": ("sample.pdf", payload, "application/pdf")},
    )
    assert resp.status_code == 200
    assert '"type": "result"' in resp.text


def test_report_pdf_export() -> None:
    client = TestClient(app)
    payload = {
        "file_name": "sample.txt",
        "result": {
            "savings_estimate": {
                "duplicate_savings": 120.0,
                "legal_savings": 300.0,
                "compliance_savings": 45.0,
                "total_potential_savings": 465.0,
            },
            "duplicate_audit": {"duplicates": []},
            "compliance_review": {"flags": []},
            "legal_review": {"violations": []},
            "dispute_letter": {"body": "Sample letter body"},
        },
    }
    resp = client.post("/api/report-pdf", json=payload)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/pdf")
    assert resp.content.startswith(b"%PDF")
