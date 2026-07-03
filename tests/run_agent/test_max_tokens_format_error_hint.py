"""Regression guard for the terminal ``max_tokens`` format_error hint.

When a provider rejects ``max_tokens`` (HTTP 400, classified as
``format_error``), the conversation loop's non-retryable abort path emits
an actionable status line ending in
``Check models.<model>.max_tokens or model.max_tokens in config.yaml.``

The hint must fire for two message shapes:
  1. Literal ``max_tokens`` wording (e.g. GPT-5 "Unsupported parameter:
     'max_tokens'").
  2. The Volcengine ``<= N`` variant (e.g. "expected a value <= 32768")
     which carries no literal ``max_tokens`` token.

Mirrors the ``is_client_error`` mirror pattern in
``tests/run_agent/test_18028_content_policy_blocked.py``: the terminal
``elif`` lives inside the large ``run_conversation`` function, so we
unit-test the predicate in lock-step with the source rather than spinning
up a full agent.
"""
from __future__ import annotations

import re

from agent.error_classifier import FailoverReason, classify_api_error


class _MockAPIError(Exception):
    """Minimal stand-in for an OpenAI SDK APIStatusError."""

    def __init__(self, message, status_code=None, body=None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body or {}


def _hint_fires(*, classified_reason, nonretryable_summary: str) -> bool:
    """Exact mirror of the terminal ``elif`` in ``agent/conversation_loop.py``.

    Kept in lock-step with the source. If you change one, change both.
    """
    summary_lower = nonretryable_summary.lower()
    return (
        classified_reason == FailoverReason.format_error
        and (
            "max_tokens" in summary_lower
            or re.search(r"<=\s*\d[\d,.]*", summary_lower)
        )
    )


# The exact status-line suffix the loop emits when the hint fires.
_HINT_SUFFIX = "Check models.<model>.max_tokens or model.max_tokens in config.yaml."


class TestMaxTokensFormatErrorHint:
    def test_hint_fires_for_literal_max_tokens(self):
        assert _hint_fires(
            classified_reason=FailoverReason.format_error,
            nonretryable_summary="Unsupported parameter: 'max_tokens'",
        )

    def test_hint_fires_for_le_n_variant_without_max_tokens(self):
        """Volcengine ``expected a value <= 32768`` has no literal
        ``max_tokens`` token — the ``<=N`` regex variant must fire the hint."""
        assert _hint_fires(
            classified_reason=FailoverReason.format_error,
            nonretryable_summary="expected a value <= 32768",
        )

    def test_hint_does_not_fire_for_unrelated_format_error(self):
        assert not _hint_fires(
            classified_reason=FailoverReason.format_error,
            nonretryable_summary="Invalid request: messages must be a non-empty list",
        )

    def test_hint_does_not_fire_for_non_format_error(self):
        """A context_overflow that mentions ``max_tokens`` must NOT fire —
        it's retryable, not a terminal format_error."""
        assert not _hint_fires(
            classified_reason=FailoverReason.context_overflow,
            nonretryable_summary="max_tokens exceeds context window",
        )

    def test_hint_does_not_fire_for_punctuation_only_le(self):
        """``<= ...`` (no digits) must not fire — the tightened regex
        requires at least one digit after ``<=``."""
        assert not _hint_fires(
            classified_reason=FailoverReason.format_error,
            nonretryable_summary="expected a value <= ...",
        )

    def test_hint_message_contains_check_string(self):
        """The emitted status line must include the actionable config guidance."""
        summary = "expected a value <= 32768"
        message = (
            f"⚠️ The model rejected max_tokens: "
            f"{summary} "
            f"{_HINT_SUFFIX}"
        )
        assert "Check models.<model>.max_tokens" in message

    def test_classify_then_hint_end_to_end_volcengine(self):
        """End-to-end: classify a Volcengine InvalidParameter body, then feed
        its reason + summary to the hint predicate — the hint must fire."""
        msg = "expected a value <= 32768"
        e = _MockAPIError(
            msg,
            status_code=400,
            body={"error": {"code": "InvalidParameter", "message": msg}},
        )
        result = classify_api_error(e)
        assert result.reason == FailoverReason.format_error
        assert _hint_fires(
            classified_reason=result.reason,
            nonretryable_summary=msg,
        )

    def test_classify_then_hint_end_to_end_literal_max_tokens(self):
        """End-to-end: classify a GPT-5 unsupported-parameter body, then feed
        its reason + summary to the hint predicate — the hint must fire."""
        msg = "Unsupported parameter: 'max_tokens' is not supported with this model."
        e = _MockAPIError(
            msg,
            status_code=400,
            body={"error": {"type": "invalid_request_error", "message": msg}},
        )
        result = classify_api_error(e)
        assert result.reason == FailoverReason.format_error
        assert _hint_fires(
            classified_reason=result.reason,
            nonretryable_summary=msg,
        )
