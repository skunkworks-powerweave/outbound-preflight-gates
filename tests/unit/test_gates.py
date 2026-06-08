"""Unit tests for the seven preflight gates and the composing engine.

These are the generic descendants of an outbound-send preflight: each gate
passes a clean action and blocks/defers a bad one, and the three fail-closed
gates (send window, do-not-contact, cadence) refuse to pass when their
infrastructure fails or the caller did not hydrate the evidence. The example
action is a neutral ``{sender_address, recipient_address, body, ...}`` dict.

Pure standard library (``zoneinfo`` via injected datetimes) — runs on 3.9 with
no third-party dependencies.
"""
from datetime import date, datetime, timedelta, timezone

import pytest

from outbound_preflight_gates import (
    DISPOSITION_BLOCK,
    DISPOSITION_DEFER,
    DoNotContactList,
    GateResult,
    PreflightEngine,
    PreflightPolicy,
    gate_cadence,
    gate_do_not_contact,
    gate_format,
    gate_idempotency,
    gate_legal_footer,
    gate_recipient_issue,
    gate_send_window,
    has_legal_footer,
    is_in_send_window,
    validate_address_format,
)

# A footer config + body that satisfy the legal-footer gate.
LEGAL_NAME = "Acme Holdings, Inc."
GOOD_BODY = (
    "<p>Hello — a quick note.</p>"
    f"<hr/><p>{LEGAL_NAME}<br/>123 Main St, Anytown<br/>"
    "If you no longer wish to hear from us, reply unsubscribe.</p>"
)


def _clean_action(**overrides):
    """A candidate action that clears every gate, before overrides."""
    action = {
        "sender_address": "sender@example.com",
        "recipient_address": "recipient@example.org",
        "body": GOOD_BODY,
        "last_action_date": None,  # never contacted -> cadence passes
    }
    action.update(overrides)
    return action


def _open_policy(**overrides):
    """A policy whose window is always open and footer requires LEGAL_NAME."""
    kwargs = dict(
        legal_name=LEGAL_NAME,
        send_window_start_hour=0,
        send_window_end_hour=24,
        min_cadence_days=7,
    )
    kwargs.update(overrides)
    return PreflightPolicy(**kwargs)


# ── GateResult shape ───────────────────────────────────────────────


def test_gate_result_ok():
    r = GateResult.ok("format")
    assert r.passed and r.reason is None
    assert r.to_dict()["disposition"] == "pass"


def test_gate_result_block_and_defer_dispositions():
    assert GateResult.block("g", "x").disposition == DISPOSITION_BLOCK
    assert GateResult.defer("g", "x").disposition == DISPOSITION_DEFER


def test_gate_result_is_frozen():
    r = GateResult.ok("format")
    with pytest.raises(Exception):
        r.passed = False  # type: ignore[misc]


# ── Gate 1: address format ─────────────────────────────────────────


@pytest.mark.parametrize(
    "addr",
    ["a@b.co", "first.last+tag@sub.example.com", "x_y%z@host-name.io"],
)
def test_valid_addresses(addr):
    assert validate_address_format(addr) is True


@pytest.mark.parametrize(
    "addr",
    ["", "no-at-sign", "two @spaces.com", "missing@tld", "a@b.c", None, 42],
)
def test_invalid_addresses(addr):
    assert validate_address_format(addr) is False


def test_gate_format_blocks_bad_sender():
    r = gate_format(_clean_action(sender_address="not-an-address"))
    assert not r.passed and r.gate == "format"
    assert r.disposition == DISPOSITION_BLOCK


def test_gate_format_blocks_bad_recipient():
    r = gate_format(_clean_action(recipient_address="nope"))
    assert not r.passed and r.gate == "format"


def test_gate_format_passes_clean():
    assert gate_format(_clean_action()).passed


# ── Gate 2: legal footer ───────────────────────────────────────────


def test_has_legal_footer_via_legal_name():
    assert has_legal_footer(GOOD_BODY, legal_name=LEGAL_NAME) is True


def test_has_legal_footer_via_unsubscribe_and_address_fallback():
    body = "Body text. unsubscribe here. contact us at hi@example.com"
    # No legal_name configured -> requires unsubscribe + an '@' marker.
    assert has_legal_footer(body, legal_name="") is True


def test_missing_footer_blocks():
    body = "Just a body with no compliance markers at all."
    r = gate_legal_footer({"body": body}, legal_name=LEGAL_NAME)
    assert not r.passed and r.gate == "legal_footer"
    assert r.disposition == DISPOSITION_BLOCK


def test_empty_body_blocks():
    assert has_legal_footer("", legal_name=LEGAL_NAME) is False
    r = gate_legal_footer({"body": ""}, legal_name=LEGAL_NAME)
    assert not r.passed


def test_legal_footer_passes_with_markers():
    assert gate_legal_footer({"body": GOOD_BODY}, legal_name=LEGAL_NAME).passed


# ── Gate 3: send window (FAIL-CLOSED) ──────────────────────────────


def _aware(hour: int) -> datetime:
    return datetime(2026, 6, 1, hour, 0, tzinfo=timezone.utc)


def test_in_window_passes():
    r = gate_send_window(
        timezone_name="UTC", start_hour=6, end_hour=15, now=_aware(10)
    )
    assert r.passed


def test_outside_window_defers():
    r = gate_send_window(
        timezone_name="UTC", start_hour=6, end_hour=15, now=_aware(20)
    )
    assert not r.passed and r.gate == "send_window"
    assert r.disposition == DISPOSITION_DEFER


def test_window_boundary_start_inclusive_end_exclusive():
    assert is_in_send_window(timezone_name="UTC", start_hour=6, end_hour=15, now=_aware(6))
    assert not is_in_send_window(timezone_name="UTC", start_hour=6, end_hour=15, now=_aware(15))


def test_send_window_fails_closed_on_bad_timezone():
    """An invalid timezone -> ZoneInfo raises -> gate must DEFER (not pass)."""
    r = gate_send_window(
        timezone_name="Not/A_Real_Zone", start_hour=0, end_hour=24, now=None
    )
    assert not r.passed and r.disposition == DISPOSITION_DEFER


def test_is_in_send_window_fails_closed_returns_false_on_infra_error():
    assert is_in_send_window(
        timezone_name="Bogus/Zone", start_hour=0, end_hour=24, now=None
    ) is False


# ── Gate 4: do-not-contact (FAIL-CLOSED) ───────────────────────────


def test_dnc_passes_when_not_suppressed():
    dnc = DoNotContactList(suppressed_statuses={"existing_relationship"})
    r = gate_do_not_contact(
        {"entity": {"status": "prospect"}, "recipient": {}}, dnc_check=dnc.evaluate
    )
    assert r.passed


def test_dnc_blocks_suppressed_status():
    dnc = DoNotContactList(suppressed_statuses={"existing_relationship"})
    r = gate_do_not_contact(
        {"entity": {"status": "existing_relationship"}}, dnc_check=dnc.evaluate
    )
    assert not r.passed and r.gate == "do_not_contact"
    assert r.disposition == DISPOSITION_BLOCK


def test_dnc_fails_closed_when_no_check_configured():
    """No check wired -> cannot prove contactable -> DEFER."""
    r = gate_do_not_contact({"entity": {"status": "x"}}, dnc_check=None)
    assert not r.passed and r.disposition == DISPOSITION_DEFER
    assert "unavailable" in r.reason


def test_dnc_fails_closed_when_check_raises():
    def exploding_check(entity, recipient):
        raise RuntimeError("backing store down")

    r = gate_do_not_contact({"entity": {"status": "x"}}, dnc_check=exploding_check)
    assert not r.passed and r.disposition == DISPOSITION_DEFER
    assert "unavailable" in r.reason


# ── Gate 5: recipient issue ────────────────────────────────────────


def test_recipient_issue_blocks_flagged_recipient():
    r = gate_recipient_issue(
        {"recipient": {"issue": True, "issue_type": "hard_bounce"}}
    )
    assert not r.passed and r.gate == "recipient_issue"
    assert r.disposition == DISPOSITION_BLOCK
    assert r.reason == "hard_bounce"


def test_recipient_issue_passes_clean_recipient():
    assert gate_recipient_issue({"recipient": {"issue": False}}).passed
    assert gate_recipient_issue({}).passed


# ── Gate 6: cadence (FAIL-CLOSED) ──────────────────────────────────


def test_cadence_passes_when_never_contacted():
    r = gate_cadence({"last_action_date": None}, min_gap_days=7, today=date(2026, 6, 1))
    assert r.passed


def test_cadence_passes_when_gap_elapsed():
    r = gate_cadence(
        {"last_action_date": date(2026, 5, 1)}, min_gap_days=7, today=date(2026, 6, 1)
    )
    assert r.passed


def test_cadence_defers_when_inside_gap():
    r = gate_cadence(
        {"last_action_date": date(2026, 5, 30)}, min_gap_days=7, today=date(2026, 6, 1)
    )
    assert not r.passed and r.gate == "cadence"
    assert r.disposition == DISPOSITION_DEFER
    assert "2 days ago" in r.reason


def test_cadence_accepts_iso_string_and_datetime():
    assert gate_cadence(
        {"last_action_date": "2026-05-01"}, min_gap_days=7, today=date(2026, 6, 1)
    ).passed
    assert not gate_cadence(
        {"last_action_date": datetime(2026, 5, 31, 9, 0)},
        min_gap_days=7,
        today=date(2026, 6, 1),
    ).passed


def test_cadence_fails_closed_when_not_hydrated():
    """Neither last_action_date nor cadence_checked -> DEFER, never assume 'new'."""
    r = gate_cadence({"recipient_address": "x@y.com"}, min_gap_days=7)
    assert not r.passed and r.disposition == DISPOSITION_DEFER
    assert "cadence_not_hydrated" in r.reason


def test_cadence_checked_assertion_bypasses_hydration_defer():
    r = gate_cadence({"cadence_checked": True}, min_gap_days=7)
    assert r.passed


# ── Gate 7: idempotency ────────────────────────────────────────────


def test_idempotency_blocks_duplicate():
    r = gate_idempotency({"duplicate": True})
    assert not r.passed and r.gate == "idempotency"
    assert r.disposition == DISPOSITION_BLOCK


def test_idempotency_passes_non_duplicate():
    assert gate_idempotency({"duplicate": False}).passed
    assert gate_idempotency({}).passed


# ── Engine: full composition + order ───────────────────────────────


def test_engine_passes_clean_action():
    engine = PreflightEngine(_open_policy())
    r = engine.preflight(_clean_action(), now=_aware(10), today=date(2026, 6, 1))
    assert r.passed and r.gate is None


def test_engine_returns_first_failing_gate_format_before_footer():
    """Format (gate 1) is evaluated before footer (gate 2)."""
    engine = PreflightEngine(_open_policy())
    action = _clean_action(sender_address="bad", body="no footer here")
    r = engine.preflight(action, now=_aware(10), today=date(2026, 6, 1))
    assert r.gate == "format"  # not "legal_footer"


def test_engine_blocks_missing_footer():
    engine = PreflightEngine(_open_policy())
    r = engine.preflight(
        _clean_action(body="body with no markers"),
        now=_aware(10),
        today=date(2026, 6, 1),
    )
    assert r.gate == "legal_footer" and r.disposition == DISPOSITION_BLOCK


def test_engine_defers_outside_window():
    engine = PreflightEngine(_open_policy(send_window_start_hour=6, send_window_end_hour=15))
    r = engine.preflight(_clean_action(), now=_aware(22), today=date(2026, 6, 1))
    assert r.gate == "send_window" and r.disposition == DISPOSITION_DEFER


def test_engine_blocks_suppressed_entity():
    dnc = DoNotContactList(suppressed_statuses={"existing_relationship"})
    engine = PreflightEngine(_open_policy(), dnc_check=dnc.evaluate)
    action = _clean_action(entity={"status": "existing_relationship"})
    r = engine.preflight(action, now=_aware(10), today=date(2026, 6, 1))
    assert r.gate == "do_not_contact" and r.disposition == DISPOSITION_BLOCK


def test_engine_fails_closed_on_dnc_when_entity_present_but_no_check():
    engine = PreflightEngine(_open_policy(), dnc_check=None)
    action = _clean_action(entity={"status": "prospect"})
    r = engine.preflight(action, now=_aware(10), today=date(2026, 6, 1))
    assert r.gate == "do_not_contact" and r.disposition == DISPOSITION_DEFER


def test_engine_skips_dnc_when_no_entity():
    """With no entity to evaluate, the DNC gate is not run, so an unconfigured
    check does not spuriously defer a clean action (the recipient-issue gate
    still runs independently as gate 5)."""
    engine = PreflightEngine(_open_policy(), dnc_check=None)
    r = engine.preflight(_clean_action(), now=_aware(10), today=date(2026, 6, 1))
    assert r.passed


def test_engine_recipient_issue_caught_by_gate5_without_entity():
    """A recipient with a delivery issue but NO entity is blocked by gate 5,
    not the (entity-only) DNC gate — even with no DNC check configured."""
    engine = PreflightEngine(_open_policy(), dnc_check=None)
    action = _clean_action(recipient={"issue": True, "issue_type": "hard_bounce"})
    r = engine.preflight(action, now=_aware(10), today=date(2026, 6, 1))
    assert r.gate == "recipient_issue" and r.reason == "hard_bounce"


def test_engine_blocks_recipient_issue():
    engine = PreflightEngine(_open_policy())
    action = _clean_action(recipient={"issue": True, "issue_type": "complaint"})
    r = engine.preflight(action, now=_aware(10), today=date(2026, 6, 1))
    assert r.gate == "recipient_issue" and r.reason == "complaint"


def test_engine_defers_cadence_inside_gap():
    engine = PreflightEngine(_open_policy(min_cadence_days=7))
    action = _clean_action(last_action_date=date(2026, 5, 30))
    r = engine.preflight(action, now=_aware(10), today=date(2026, 6, 1))
    assert r.gate == "cadence" and r.disposition == DISPOSITION_DEFER


def test_engine_fails_closed_cadence_not_hydrated():
    engine = PreflightEngine(_open_policy())
    action = _clean_action()
    del action["last_action_date"]  # remove evidence
    r = engine.preflight(action, now=_aware(10), today=date(2026, 6, 1))
    assert r.gate == "cadence" and "cadence_not_hydrated" in r.reason


def test_engine_blocks_duplicate():
    engine = PreflightEngine(_open_policy())
    action = _clean_action(duplicate=True)
    r = engine.preflight(action, now=_aware(10), today=date(2026, 6, 1))
    assert r.gate == "idempotency" and r.disposition == DISPOSITION_BLOCK
