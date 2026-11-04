# SaaS Monthly Reconciliation API

A deterministic MVP that turns monthly SaaS exports into a downloadable report bundle. It does not require an LLM and does not make financial or accounting claims beyond the supplied rows.

## Inputs

Required:

- Revenue CSV: recognizable date and amount columns; optional `customer_id`, `transaction_id`, and `type`
- Customer CSV: recognizable `customer_id`; optional `status` and date

Optional:

- Expense CSV: recognizable date and amount columns; optional category

Column aliases include `date`, `transaction_date`, `created_at`, `amount`, `revenue`, `total`, `customer_id`, `client_id`, `transaction_id`, `invoice_id`, `status`, and `type`.

## Outputs

The endpoint returns `saas_reconciliation_report.zip` containing:

- `report.json` — metrics, monthly revenue, mappings, issues, and recommendations
- `executive_summary.txt`
- `review_notes.txt` — optional plain-English draft review based on minimized report data
- cleaned revenue, customer, and expense CSVs
- `issues.csv`

The engine flags invalid dates or amounts, duplicate transaction IDs, revenue customer IDs absent from the customer export, refunds, churn statuses, and large month-over-month revenue changes.

## Run locally

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Health check:

```bash
curl http://localhost:8000/healthz
```

Example request:

```bash
curl -X POST http://localhost:8000/api/reconcile \
  -F revenue_file=@revenue.csv \
  -F customer_file=@customers.csv \
  -F expense_file=@expenses.csv \
  -o saas_reconciliation_report.zip
```

## Optional OpenRouter review

The deterministic engine remains the source of truth. If `OPENROUTER_API_KEY` is configured, the API sends only aggregate metrics, monthly totals, issue types/counts, and deterministic recommendations to OpenRouter. It does not send cleaned rows, customer IDs, transaction IDs, emails, or raw CSV contents. The response is saved as `review_notes.txt` inside the ZIP and is explicitly labeled as a draft that requires review.

Set these environment variables on Render:

```text
OPENROUTER_API_KEY=your-user-provided-key
OPENROUTER_MODEL=openrouter/free
```

`OPENROUTER_MODEL` is optional and can be changed to a currently available model in the user's OpenRouter account. If the key is absent, the provider is unavailable, or the request times out, the normal deterministic report is still returned and `review_notes.txt` explains that the optional review was unavailable. The API key must stay on the backend; never put it in a `VITE_*` frontend variable.

## Limitations

This is an MVP, not accounting software. Currency conversion, tax treatment, timezone normalization, subscription cohort logic, and provider-specific reconciliation rules are not implemented yet. Review the source exports and report before sharing it with a client.
