from __future__ import annotations

import csv
import io
import json
import os
import zipfile
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from .engine import InputError, load_csv, reconcile
from .review import generate_review

MAX_ROWS = int(os.getenv("MAX_ROWS", "2000"))
MAX_FILE_BYTES = int(os.getenv("MAX_FILE_BYTES", "2000000"))
ALLOWED_ORIGINS = tuple(item.strip() for item in os.getenv("ALLOWED_ORIGINS", "http://localhost:5173").split(",") if item.strip())

app = FastAPI(title="SaaS Monthly Reconciliation", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(ALLOWED_ORIGINS),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "saas-monthly-reconciliation"}


async def _read_csv(upload: UploadFile, required: bool = True) -> bytes | None:
    if not upload.filename:
        if required:
            raise HTTPException(status_code=422, detail="A required CSV file is missing")
        return None
    if not upload.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=422, detail=f"{upload.filename} must be a .csv file")
    data = await upload.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"{upload.filename} exceeds the {MAX_FILE_BYTES}-byte limit")
    return data


def _csv_bytes(rows: list[dict[str, str]]) -> bytes:
    output = io.StringIO()
    fields = ["date", "month", "amount", "customer_id", "transaction_id", "status", "type"]
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


def _summary_text(report: dict) -> str:
    metrics = report["metrics"]
    lines = [
        "SaaS MONTHLY RECONCILIATION",
        "============================",
        "",
        "VERIFIED CALCULATIONS",
        f"Gross revenue: ${metrics['gross_revenue']:,.2f}",
        f"Refunds: ${metrics['refunds']:,.2f}",
        f"Net revenue: ${metrics['net_revenue']:,.2f}",
        f"Expenses: ${metrics['expenses']:,.2f}",
        f"Operating surplus before other costs: ${metrics['operating_surplus_before_other_costs']:,.2f}",
        f"Unique customers: {metrics['unique_customers']}",
        f"Active customers: {metrics['active_customers']}",
        f"Churned customers: {metrics['churned_customers']}",
        f"Month-over-month change: {metrics['month_over_month_change_percent'] if metrics['month_over_month_change_percent'] is not None else 'n/a'}%",
        "",
        "ISSUES TO REVIEW",
    ]
    if report["issues"]:
        lines.extend(f"- {issue['type']}: {issue['detail']}" for issue in report["issues"][:100])
    else:
        lines.append("- No issues detected by the deterministic checks.")
    lines.extend(["", "RECOMMENDED ACTIONS"])
    lines.extend(f"- {item}" for item in report["recommendations"])
    lines.extend(["", "This report contains verified calculations and deterministic flags, not financial, tax, or accounting advice."])
    return "\n".join(lines) + "\n"


@app.post("/api/reconcile")
async def reconcile_endpoint(
    revenue_file: Annotated[UploadFile, File(...)],
    customer_file: Annotated[UploadFile, File(...)],
    expense_file: Annotated[UploadFile | None, File()] = None,
    report_label: Annotated[str, Form()] = "SaaS Monthly Reconciliation",
) -> StreamingResponse:
    if len(report_label.strip()) > 120:
        raise HTTPException(status_code=422, detail="report_label is too long")
    revenue_bytes = await _read_csv(revenue_file)
    customer_bytes = await _read_csv(customer_file)
    expense_bytes = await _read_csv(expense_file, required=False) if expense_file else None
    try:
        revenue = load_csv(revenue_file.filename or "revenue.csv", revenue_bytes or b"", MAX_ROWS)
        customers = load_csv(customer_file.filename or "customers.csv", customer_bytes or b"", MAX_ROWS)
        expenses = load_csv(expense_file.filename or "expenses.csv", expense_bytes, MAX_ROWS) if expense_file and expense_bytes is not None else None
        report = reconcile(revenue, customers, expenses)
    except InputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    report["report_label"] = report_label.strip() or "SaaS Monthly Reconciliation"
    llm_review = generate_review(report)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("report.json", json.dumps(report, indent=2, default=str))
        bundle.writestr("executive_summary.txt", _summary_text(report))
        bundle.writestr(
            "llm_review.txt",
            "LLM-ASSISTED REVIEW\n"
            "===================\n\n"
            "This section is an optional draft interpretation based only on minimized, deterministic report data. "
            "The calculations in report.json and executive_summary.txt are the source of truth. Review this section "
            "before distribution.\n\n"
            f"{llm_review}\n",
        )
        bundle.writestr("revenue_cleaned.csv", _csv_bytes(report["cleaned"]["revenue"]))
        bundle.writestr("customers_cleaned.csv", _csv_bytes(report["cleaned"]["customers"]))
        bundle.writestr("expenses_cleaned.csv", _csv_bytes(report["cleaned"]["expenses"]))
        bundle.writestr("issues.csv", _csv_bytes([
            {"date": "", "month": "", "amount": "", "customer_id": "", "transaction_id": "", "status": issue["type"], "type": issue["detail"]}
            for issue in report["issues"]
        ]))
    archive.seek(0)
    return StreamingResponse(
        archive,
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=saas_reconciliation_report.zip"},
    )
