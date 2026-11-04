from __future__ import annotations

import json
import logging
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openrouter/free"
REVIEW_UNAVAILABLE = (
    "LLM-assisted review unavailable. The deterministic report is still complete. "
    "Configure OPENROUTER_API_KEY to enable this optional section."
)


def _safe_issue_summary(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Return issue information without IDs, row contents, or customer data."""
    summaries: list[dict[str, Any]] = []
    for issue_type, count in sorted(report.get("issue_counts", {}).items()):
        summaries.append({"type": issue_type, "count": count})
    return summaries


def build_review_payload(report: dict[str, Any]) -> dict[str, Any]:
    """Build the only report data that is allowed to leave the API."""
    return {
        "metrics": report.get("metrics", {}),
        "monthly_revenue": report.get("monthly_revenue", []),
        "issue_counts": _safe_issue_summary(report),
        "deterministic_recommendations": report.get("recommendations", []),
    }


def _prompt(report: dict[str, Any]) -> str:
    payload = json.dumps(build_review_payload(report), sort_keys=True)
    return f"""Review this deterministic monthly reconciliation report.

Use only the supplied metrics and issue counts. Do not invent causes, transactions,
customers, financial advice, or explanations that are not supported by the data.

Write four short sections:
1. Executive summary
2. Three most important items to review
3. Practical follow-up questions
4. Limitations

Clearly distinguish verified calculations, detected data-quality issues, and possible
interpretations. Never describe a possible interpretation as a confirmed fact.
Do not provide tax, accounting, investment, or legal advice.

REPORT DATA (already minimized; do not request more data):
{payload}
"""


def _extract_text(response: dict[str, Any]) -> str:
    choices = response.get("choices") or []
    if not choices:
        raise ValueError("OpenRouter returned no choices")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("OpenRouter returned empty review content")
    return content.strip()


def generate_review(report: dict[str, Any]) -> str:
    """Generate an optional review; never prevent the deterministic report."""
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        return REVIEW_UNAVAILABLE

    model = os.getenv("OPENROUTER_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    request_body = json.dumps(
        {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a cautious operations-report reviewer. Be concise and evidence-bound.",
                },
                {"role": "user", "content": _prompt(report)},
            ],
            "temperature": 0.1,
            "max_tokens": 900,
        }
    ).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": os.getenv("OPENROUTER_SITE_URL", "https://reconcile-monthly.app"),
        "X-Title": os.getenv("OPENROUTER_SITE_NAME", "Reconcile Monthly"),
    }

    try:
        request = Request(OPENROUTER_URL, data=request_body, headers=headers, method="POST")
        with urlopen(request, timeout=20) as response:
            decoded = json.loads(response.read().decode("utf-8"))
        return _extract_text(decoded)
    except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("Optional OpenRouter review failed: %s", exc.__class__.__name__)
        return REVIEW_UNAVAILABLE
    except Exception:
        logger.exception("Unexpected optional OpenRouter review failure")
        return REVIEW_UNAVAILABLE
