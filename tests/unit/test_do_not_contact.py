"""Unit tests for the config-driven do-not-contact evaluator.

Covers the universal recipient-issue layer (hard bounce / complaint / opt-out /
blocked / invalid) and the caller-supplied entity rules (status, segment,
explicit flag). No business vocabulary is baked in — the suppression sets are
supplied per construction.
"""
from outbound_preflight_gates import (
    DELIVERY_ISSUE_EVENT_TYPES,
    DoNotContactList,
    evaluate_delivery_events,
    evaluate_recipient_issue,
)


# ── Recipient-issue layer (universal) ──────────────────────────────


def test_clean_recipient_has_no_issue():
    has_issue, reason = evaluate_recipient_issue({})
    assert has_issue is False and reason is None


def test_explicit_issue_marker():
    has_issue, reason = evaluate_recipient_issue(
        {"issue": True, "issue_type": "complaint"}
    )
    assert has_issue and reason == "complaint"


def test_explicit_issue_marker_defaults_reason_to_error():
    has_issue, reason = evaluate_recipient_issue({"has_issue": True})
    assert has_issue and reason == "error"


def test_inline_hard_bounce_flag():
    assert evaluate_recipient_issue({"hard_bounce": True}) == (True, "hard_bounce")


def test_inline_opt_out_normalizes_to_unsubscribed():
    assert evaluate_recipient_issue({"opt_out": True}) == (True, "unsubscribed")


def test_inline_blocked_and_invalid():
    assert evaluate_recipient_issue({"blocked": True}) == (True, "blocked")
    assert evaluate_recipient_issue({"invalid": True}) == (True, "invalid")


# ── Delivery-event scan ────────────────────────────────────────────


def test_delivery_events_finds_first_issue():
    events = [{"event": "delivered"}, {"event": "hardBounce"}]
    assert evaluate_delivery_events(events) == (True, "hard_bounce")


def test_delivery_events_clean():
    assert evaluate_delivery_events([{"event": "delivered"}, {"event": "opened"}]) == (
        False,
        None,
    )


def test_delivery_issue_event_types_cover_standard_events():
    for name in ("hardBounce", "complaint", "unsubscribed", "blocked", "invalid", "error"):
        assert name in DELIVERY_ISSUE_EVENT_TYPES


# ── Entity-level rules (caller-supplied) ───────────────────────────


def test_no_rules_no_inputs_is_not_blocked():
    dnc = DoNotContactList()
    assert dnc.evaluate() == (False, [])


def test_status_trigger_case_insensitive():
    dnc = DoNotContactList(suppressed_statuses={"Existing_Relationship"})
    blocked, reasons = dnc.evaluate(entity={"status": "existing_relationship"})
    assert blocked and reasons == ["status:existing_relationship"]


def test_segment_trigger():
    dnc = DoNotContactList(suppressed_segments={"do_not_solicit"})
    blocked, reasons = dnc.evaluate(entity={"segment": "do_not_solicit"})
    assert blocked and reasons == ["segment:do_not_solicit"]


def test_explicit_suppressed_flag():
    dnc = DoNotContactList()
    blocked, reasons = dnc.evaluate(entity={"suppressed": True})
    assert blocked and reasons == ["suppressed_flag"]


def test_multiple_reasons_accumulate():
    dnc = DoNotContactList(
        suppressed_statuses={"former_relationship"},
        suppressed_segments={"do_not_solicit"},
    )
    blocked, reasons = dnc.evaluate(
        entity={"status": "former_relationship", "segment": "do_not_solicit"},
        recipient={"hard_bounce": True},
    )
    assert blocked
    assert "recipient_issue:hard_bounce" in reasons
    assert "status:former_relationship" in reasons
    assert "segment:do_not_solicit" in reasons


def test_recipient_issue_alone_blocks_even_with_clean_entity():
    dnc = DoNotContactList(suppressed_statuses={"existing_relationship"})
    blocked, reasons = dnc.evaluate(
        entity={"status": "prospect"}, recipient={"unsubscribed": True}
    )
    assert blocked and reasons == ["recipient_issue:unsubscribed"]


def test_custom_field_names():
    dnc = DoNotContactList(
        suppressed_statuses={"closed"},
        status_field="lifecycle",
        suppressed_flag_field="hold",
    )
    blocked, reasons = dnc.evaluate(entity={"lifecycle": "closed"})
    assert blocked and reasons == ["status:closed"]
    assert dnc.evaluate(entity={"hold": 1})[0] is True
