from app.engine import load_csv, reconcile


def csv(name: str, text: str):
    return load_csv(name, text.encode(), 100)


def test_reconcile_calculates_revenue_refunds_expenses_and_mismatch():
    revenue = csv("revenue.csv", "date,amount,customer_id,transaction_id,type\n2026-01-02,100,c1,t1,charge\n2026-01-05,-20,c1,t2,refund\n2026-02-02,150,c2,t3,charge\n2026-02-03,150,c2,t3,charge\n2026-02-04,40,c9,t4,charge\n")
    customers = csv("customers.csv", "customer_id,status,date\nc1,active,2026-01-01\nc2,churned,2026-02-01\n")
    expenses = csv("expenses.csv", "date,amount,category\n2026-01-31,30,hosting\n2026-02-28,50,hosting\n")
    report = reconcile(revenue, customers, expenses)
    metrics = report["metrics"]
    assert metrics["gross_revenue"] == 440.0
    assert metrics["refunds"] == 20.0
    assert metrics["net_revenue"] == 420.0
    assert metrics["expenses"] == 80.0
    assert metrics["unique_customers"] == 2
    assert metrics["orphan_revenue_customer_ids"] == 1
    assert report["issue_counts"]["duplicate_transaction"] == 1
    assert report["issue_counts"]["revenue_customer_mismatch"] == 1


def test_parse_amount_handles_currency_and_parentheses():
    from app.engine import parse_amount
    assert parse_amount("$1,250.50") == 1250.50
    assert parse_amount("(20.00)") == -20
    assert parse_amount("not-a-number") is None


def test_month_over_month_change_is_deterministic():
    revenue = csv("revenue.csv", "date,amount\n2026-01-01,100\n2026-02-01,125\n")
    customers = csv("customers.csv", "customer_id,status\nc1,active\n")
    report = reconcile(revenue, customers, None)
    assert report["metrics"]["month_over_month_change_percent"] == 25.0
