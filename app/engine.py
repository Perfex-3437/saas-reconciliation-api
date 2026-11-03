from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Iterable


class InputError(ValueError):
    pass


@dataclass
class LoadedCSV:
    name: str
    rows: list[dict[str, str]]
    fieldnames: list[str]


DATE_ALIASES = {"date", "transaction_date", "payment_date", "created_at", "created", "period", "month"}
AMOUNT_ALIASES = {"amount", "revenue", "total", "net", "price", "value", "mrr", "arr"}
ID_ALIASES = {"customer_id", "customerid", "client_id", "account_id", "user_id"}
TRANSACTION_ALIASES = {"transaction_id", "transactionid", "payment_id", "invoice_id", "charge_id", "id"}
STATUS_ALIASES = {"status", "state", "subscription_status", "lifecycle_stage"}
TYPE_ALIASES = {"type", "transaction_type", "event", "kind", "category"}


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def _find_column(fieldnames: Iterable[str], aliases: set[str]) -> str | None:
    normalized = {_norm(name): name for name in fieldnames}
    for alias in aliases:
        if alias in normalized:
            return normalized[alias]
    return None


def load_csv(name: str, payload: bytes, max_rows: int) -> LoadedCSV:
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{name} must be UTF-8 CSV") from exc
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise InputError(f"{name} has no header row")
    rows = list(reader)
    if len(rows) > max_rows:
        raise InputError(f"{name} exceeds the {max_rows}-row limit")
    return LoadedCSV(name, rows, list(reader.fieldnames))


def parse_amount(raw: str | None) -> Decimal | None:
    if raw is None or not raw.strip():
        return None
    value = raw.strip().replace(",", "")
    negative = value.startswith("(") and value.endswith(")")
    value = value.strip("()$€£ ")
    value = value.replace("%", "")
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    return -amount if negative else amount


def parse_date(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    value = raw.strip()
    formats = ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d/%m/%Y", "%Y-%m", "%b %Y", "%B %Y")
    for fmt in formats:
        try:
            return datetime.strptime(value[:19], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def money(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01")))


def _month(date: str | None) -> str | None:
    return date[:7] if date else None


def _clean_rows(source: LoadedCSV, kind: str) -> tuple[list[dict[str, str]], list[dict[str, str]], dict[str, str | None]]:
    date_col = _find_column(source.fieldnames, DATE_ALIASES)
    amount_col = _find_column(source.fieldnames, AMOUNT_ALIASES)
    customer_col = _find_column(source.fieldnames, ID_ALIASES)
    transaction_col = _find_column(source.fieldnames, TRANSACTION_ALIASES)
    status_col = _find_column(source.fieldnames, STATUS_ALIASES)
    type_col = _find_column(source.fieldnames, TYPE_ALIASES)
    if kind == "revenue" and (not date_col or not amount_col):
        raise InputError("revenue CSV needs recognizable date and amount columns")
    if kind == "customers" and not customer_col:
        raise InputError("customers CSV needs a recognizable customer_id column")
    if kind == "expenses" and (not date_col or not amount_col):
        raise InputError("expenses CSV needs recognizable date and amount columns")

    clean: list[dict[str, str]] = []
    issues: list[dict[str, str]] = []
    seen_transactions: set[str] = set()
    for index, row in enumerate(source.rows, start=2):
        parsed_date = parse_date(row.get(date_col, "") if date_col else None)
        parsed_amount = parse_amount(row.get(amount_col, "") if amount_col else None)
        customer_id = (row.get(customer_col, "") if customer_col else "").strip()
        transaction_id = (row.get(transaction_col, "") if transaction_col else "").strip()
        status = (row.get(status_col, "") if status_col else "").strip().lower()
        kind_value = (row.get(type_col, "") if type_col else "").strip().lower()
        if date_col and not parsed_date:
            issues.append({"type": "missing_or_invalid_date", "source": kind, "row": str(index), "detail": "Date could not be parsed"})
        if kind in {"revenue", "expenses"} and parsed_amount is None:
            issues.append({"type": "missing_or_invalid_amount", "source": kind, "row": str(index), "detail": "Amount could not be parsed"})
        if transaction_id and transaction_id in seen_transactions:
            issues.append({"type": "duplicate_transaction", "source": kind, "row": str(index), "detail": transaction_id})
        if transaction_id:
            seen_transactions.add(transaction_id)
        clean.append({
            "date": parsed_date or "",
            "month": _month(parsed_date) or "",
            "amount": str(parsed_amount if parsed_amount is not None else ""),
            "customer_id": customer_id,
            "transaction_id": transaction_id,
            "status": status,
            "type": kind_value,
        })
    return clean, issues, {"date": date_col, "amount": amount_col, "customer_id": customer_col, "transaction_id": transaction_col, "status": status_col, "type": type_col}


def reconcile(revenue: LoadedCSV, customers: LoadedCSV, expenses: LoadedCSV | None) -> dict:
    revenue_rows, revenue_issues, revenue_mapping = _clean_rows(revenue, "revenue")
    customer_rows, customer_issues, customer_mapping = _clean_rows(customers, "customers")
    expense_rows: list[dict[str, str]] = []
    expense_issues: list[dict[str, str]] = []
    expense_mapping: dict[str, str | None] = {}
    if expenses:
        expense_rows, expense_issues, expense_mapping = _clean_rows(expenses, "expenses")

    issues = revenue_issues + customer_issues + expense_issues
    revenue_ids = {row["customer_id"] for row in revenue_rows if row["customer_id"]}
    customer_ids = {row["customer_id"] for row in customer_rows if row["customer_id"]}
    orphan_ids = revenue_ids - customer_ids
    for orphan_id in sorted(orphan_ids):
        matching = [row for row in revenue_rows if row["customer_id"] == orphan_id]
        issues.append({"type": "revenue_customer_mismatch", "source": "revenue/customers", "row": "", "detail": f"{orphan_id} ({len(matching)} transactions)"})

    valid_revenue = [row for row in revenue_rows if row["amount"] and row["date"]]
    amounts = [Decimal(row["amount"]) for row in valid_revenue]
    gross = sum((amount for amount in amounts if amount > 0), Decimal("0"))
    refunds = abs(sum((amount for amount in amounts if amount < 0), Decimal("0")))
    net = sum(amounts, Decimal("0"))
    monthly_revenue: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    for row in valid_revenue:
        monthly_revenue[row["month"]] += Decimal(row["amount"])
    months = sorted(monthly_revenue)
    latest = months[-1] if months else None
    previous = months[-2] if len(months) > 1 else None
    latest_value = monthly_revenue[latest] if latest else Decimal("0")
    previous_value = monthly_revenue[previous] if previous else Decimal("0")
    change_percent = None if previous_value == 0 else money((latest_value - previous_value) / abs(previous_value) * 100)

    statuses = Counter(row["status"] for row in customer_rows if row["status"])
    active_words = {"active", "paid", "trialing", "trial", "current"}
    churn_words = {"churned", "cancelled", "canceled", "inactive", "lost"}
    active = sum(1 for row in customer_rows if row["status"] in active_words)
    churned = sum(1 for row in customer_rows if row["status"] in churn_words)
    expenses_total = sum((Decimal(row["amount"]) for row in expense_rows if row["amount"]), Decimal("0"))

    issue_types = Counter(issue["type"] for issue in issues)
    recommendations: list[str] = []
    if issue_types["revenue_customer_mismatch"]:
        recommendations.append("Reconcile orphan revenue customer IDs before using customer-level metrics in a meeting.")
    if issue_types["duplicate_transaction"]:
        recommendations.append("Check duplicate transaction IDs; totals may be overstated if the source export was appended twice.")
    if refunds > 0:
        recommendations.append("Review refunds as a percentage of gross revenue and inspect the largest refund rows.")
    if change_percent is not None and abs(change_percent) >= 15:
        direction = "up" if change_percent > 0 else "down"
        recommendations.append(f"Investigate the {abs(change_percent):.1f}% month-over-month revenue change ({direction}) before the next operating review.")
    if not recommendations:
        recommendations.append("No high-confidence reconciliation issue was detected; validate the report against the source dashboards before distribution.")

    return {
        "report_type": "SaaS Monthly Reconciliation",
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "source_files": {"revenue": revenue.name, "customers": customers.name, "expenses": expenses.name if expenses else None},
        "mappings": {"revenue": revenue_mapping, "customers": customer_mapping, "expenses": expense_mapping},
        "metrics": {
            "gross_revenue": money(gross),
            "refunds": money(refunds),
            "net_revenue": money(net),
            "expenses": money(expenses_total),
            "operating_surplus_before_other_costs": money(net - expenses_total),
            "customer_records": len(customer_rows),
            "unique_customers": len(customer_ids),
            "active_customers": active,
            "churned_customers": churned,
            "orphan_revenue_customer_ids": len(orphan_ids),
            "month_count": len(months),
            "latest_month": latest,
            "latest_month_revenue": money(latest_value),
            "previous_month": previous,
            "previous_month_revenue": money(previous_value),
            "month_over_month_change_percent": change_percent,
        },
        "monthly_revenue": [{"month": month, "net_revenue": money(monthly_revenue[month])} for month in months],
        "issue_counts": dict(issue_types),
        "recommendations": recommendations,
        "issues": issues,
        "cleaned": {"revenue": revenue_rows, "customers": customer_rows, "expenses": expense_rows},
    }
