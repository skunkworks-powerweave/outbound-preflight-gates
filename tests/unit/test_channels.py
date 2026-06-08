"""Unit tests for the per-channel statutory gates.

Covers the cadence cap, the 24h customer-care window, quiet-hours, and the
per-platform daily anti-spam cap — including the fail-closed quiet-hours path
when the timezone is missing/invalid. The clock is injected so the tests are
deterministic and pure stdlib on 3.9.
"""
from datetime import datetime, timedelta, timezone

import pytest

from outbound_preflight_gates import (
    ChannelReasonCode,
    preflight_linkedin_cadence,
    preflight_social_daily_cap,
    preflight_sms_quiet_hours,
    preflight_whatsapp_window,
)
from outbound_preflight_gates.channels import (
    LINKEDIN_CADENCE_DAYS,
    WHATSAPP_CUSTOMER_CARE_WINDOW_HOURS,
)

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


# ── Connection-channel cadence cap ─────────────────────────────────


def test_linkedin_first_touch_passes():
    assert preflight_linkedin_cadence(last_dispatched_at=None, now=NOW).passed


def test_linkedin_inside_cadence_blocks():
    recent = NOW - timedelta(days=LINKEDIN_CADENCE_DAYS - 1)
    r = preflight_linkedin_cadence(last_dispatched_at=recent, now=NOW)
    assert not r.passed and r.reason_code == ChannelReasonCode.LINKEDIN_CADENCE


def test_linkedin_after_cadence_passes():
    old = NOW - timedelta(days=LINKEDIN_CADENCE_DAYS + 1)
    assert preflight_linkedin_cadence(last_dispatched_at=old, now=NOW).passed


def test_linkedin_quota_exhausted_blocks():
    r = preflight_linkedin_cadence(
        last_dispatched_at=None, daily_quota_remaining=0, now=NOW
    )
    assert not r.passed and r.reason_code == ChannelReasonCode.LINKEDIN_QUOTA


# ── 24h customer-care window ───────────────────────────────────────


def test_whatsapp_within_window_passes():
    inbound = NOW - timedelta(hours=WHATSAPP_CUSTOMER_CARE_WINDOW_HOURS - 1)
    assert preflight_whatsapp_window(last_inbound_at=inbound, now=NOW).passed


def test_whatsapp_expired_window_blocks():
    inbound = NOW - timedelta(hours=WHATSAPP_CUSTOMER_CARE_WINDOW_HOURS + 1)
    r = preflight_whatsapp_window(last_inbound_at=inbound, now=NOW)
    assert not r.passed and r.reason_code == ChannelReasonCode.WHATSAPP_WINDOW_EXPIRED


def test_whatsapp_no_inbound_blocks():
    r = preflight_whatsapp_window(last_inbound_at=None, now=NOW)
    assert not r.passed and r.reason_code == ChannelReasonCode.WHATSAPP_NO_INBOUND


def test_whatsapp_template_bypasses_window():
    r = preflight_whatsapp_window(
        last_inbound_at=None, is_template_message=True, template_id="tmpl_42", now=NOW
    )
    assert r.passed


def test_whatsapp_template_requires_template_id():
    r = preflight_whatsapp_window(
        last_inbound_at=None, is_template_message=True, template_id="", now=NOW
    )
    assert not r.passed and r.reason_code == ChannelReasonCode.WHATSAPP_TEMPLATE_ID_MISSING


# ── Quiet hours (FAIL-CLOSED) ──────────────────────────────────────


def _local(hour: int) -> datetime:
    return datetime(2026, 6, 1, hour, 0, tzinfo=timezone.utc)


def test_sms_daytime_passes():
    r = preflight_sms_quiet_hours(
        recipient_timezone="UTC", recipient_local_now=_local(12)
    )
    assert r.passed


def test_sms_late_night_blocks():
    r = preflight_sms_quiet_hours(
        recipient_timezone="UTC", recipient_local_now=_local(22)
    )
    assert not r.passed and r.reason_code == ChannelReasonCode.SMS_QUIET_HOURS


def test_sms_early_morning_blocks():
    r = preflight_sms_quiet_hours(
        recipient_timezone="UTC", recipient_local_now=_local(6)
    )
    assert not r.passed and r.reason_code == ChannelReasonCode.SMS_QUIET_HOURS


def test_sms_fails_closed_on_missing_timezone():
    r = preflight_sms_quiet_hours(recipient_timezone="")
    assert not r.passed and r.reason_code == ChannelReasonCode.SMS_INVALID_TIMEZONE


def test_sms_fails_closed_on_invalid_timezone():
    """Invalid IANA name -> ZoneInfo raises -> gate fails (not passes)."""
    r = preflight_sms_quiet_hours(recipient_timezone="Not/Real", utc_now=NOW)
    assert not r.passed and r.reason_code == ChannelReasonCode.SMS_INVALID_TIMEZONE


def test_sms_computes_local_time_from_utc_now():
    # 12:00 UTC is 08:00 in a -4h zone -> just past quiet hours -> passes.
    r = preflight_sms_quiet_hours(
        recipient_timezone="America/New_York", utc_now=_local(12)
    )
    assert r.passed


# ── Per-platform daily anti-spam cap ───────────────────────────────


def test_social_under_limit_passes():
    assert preflight_social_daily_cap(platform="platform_a", daily_dispatch_count=10).passed


def test_social_at_limit_blocks():
    r = preflight_social_daily_cap(platform="platform_a", daily_dispatch_count=50)
    assert not r.passed and r.reason_code == ChannelReasonCode.SOCIAL_DAILY_LIMIT


def test_social_unknown_platform_uses_default_cap():
    r = preflight_social_daily_cap(platform="obscure_net", daily_dispatch_count=30)
    assert not r.passed  # default cap is 30


def test_social_empty_platform_raises():
    with pytest.raises(ValueError):
        preflight_social_daily_cap(platform="", daily_dispatch_count=0)
