# Healthcare Bill Auditor

Healthcare Bill Auditor is a Python app that audits medical bills for potential duplicate charges and compliance/legal review signals, then drafts a dispute letter.  
It includes:
- MCP server tools for parsing/auditing
- LangGraph workflow orchestration
- FastAPI + interactive web UI with drag-and-drop uploads and PDF report export

## Features

- Bill parsing and structured line-item extraction
- Duplicate charge detection
- Compliance review flagging
- Potential legal issue pattern detection
- Draft dispute letter generation with legal references
- Potential savings estimation
- Dynamic web UI with dark mode
- Multi-format file ingestion: `.txt`, `.csv`, `.pdf`, `.docx`, `.doc` (best-effort), `.xlsx`, `.xls`
- Export professional report package to PDF

## Project Structure

- `mcp_server/bill_audit_server.py`: MCP tools and core audit logic
- `app/langgraph_workflow.py`: LangGraph orchestration flow
- `app/web_backend.py`: FastAPI backend, analysis streaming, report export
- `app/web/`: frontend (HTML/CSS/JS)
- `data/dummy_bills/`: sample bills for testing/demo
- `scripts/run_ui.py`: local UI runner
- `scripts/smoke_test_mcp.py`: MCP smoke test
- `tests/`: automated tests

## Local Setup

### 1) Create and activate virtual env

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2) Install dependencies

```powershell
pip install -r requirements.txt
```

### 3) Run tests

```powershell
pytest -q
```

## Run the UI

```powershell
.\.venv\Scripts\python.exe scripts\run_ui.py
```

Open: `http://127.0.0.1:8080`

## Run MCP Smoke Test

```powershell
.\.venv\Scripts\python.exe scripts\smoke_test_mcp.py
```

## CI/CD

- `tests.yml`
  - Runs on PRs to `main` and pushes to `main`
  - Installs dependencies and runs `pytest -q`
- `deploy.yml`
  - Runs on pushes to `main`
  - Builds Docker image and publishes to GHCR:
    - `ghcr.io/<owner>/<repo>:latest`

## Architecture Overview

1. Upload bill in UI.
2. Backend extracts text from the uploaded file.
3. Parser creates structured line items.
4. Duplicate, compliance, and legal checks run.
5. Savings estimate is computed.
6. Dispute letter is generated.
7. UI streams live progress + renders results.
8. Report package can be exported to PDF.

