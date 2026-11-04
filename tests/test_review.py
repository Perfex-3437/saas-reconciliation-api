import json
from unittest.mock import patch

from app import review


class FakeResponse:
    def __init__(self, payload: dict):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self.payload


def sample_report():
    return {
        "metrics": {"net_revenue": 1200.0, "active_customers": 4},
        "monthly_revenue": [{"month": "2026-01", "net_revenue": 1200.0}],
        "issue_counts": {"revenue_customer_mismatch": 1},
        "recommendations": ["Review orphan revenue customer IDs."],
        "issues": [{"detail": "secret_customer_id", "row": "2"}],
    }


def test_review_payload_excludes_row_level_issue_details():
    payload = review.build_review_payload(sample_report())
    encoded = json.dumps(payload)
    assert "secret_customer_id" not in encoded
    assert "row" not in encoded
    assert payload["issue_counts"] == [{"type": "revenue_customer_mismatch", "count": 1}]


def test_generate_review_uses_openrouter_and_returns_text(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    with patch.object(review, "urlopen", return_value=FakeResponse({
        "choices": [{"message": {"content": "Review: investigate the mismatch."}}]
    })) as mocked:
        result = review.generate_review(sample_report())

    assert result == "Review: investigate the mismatch."
    request = mocked.call_args.args[0]
    body = json.loads(request.data.decode("utf-8"))
    assert body["model"] == "openrouter/free"
    assert "secret_customer_id" not in json.dumps(body)


def test_generate_review_falls_back_without_blocking(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    with patch.object(review, "urlopen", side_effect=TimeoutError):
        result = review.generate_review(sample_report())

    assert result == review.REVIEW_UNAVAILABLE
