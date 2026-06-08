"""Minimal, runnable example — no domain dependencies.

    python examples/minimal/quickstart.py

Demonstrates the seven-gate fail-closed preflight: a clean action passes, a
malformed recipient is blocked, a suppressed entity is blocked, a missing
last-action date defers (fail-closed cadence), and an action outside the send
window defers — all returning a structured {passed, gate, reason, disposition}.
"""
from datetime import date, datetime, timezone

from outbound_preflight_gates import (
    DoNotContactList,
    PreflightEngine,
    PreflightPolicy,
)

# 1) Configure the policy — every value is the caller's (no jurisdiction baked
#    in): a legal name for the footer, a 6am–3pm local send window, a 7-day
#    minimum cadence gap. Wire a do-not-contact list with your own rules.
policy = PreflightPolicy(
    legal_name="Acme Holdings, Inc.",
    mailing_address="123 Main St, Anytown",
    timezone_name="UTC",
    send_window_start_hour=6,
    send_window_end_hour=15,
    min_cadence_days=7,
)
dnc = DoNotContactList(
    suppressed_statuses={"existing_relationship", "former_relationship"},
    suppressed_segments={"do_not_solicit"},
)
engine = PreflightEngine(policy, dnc_check=dnc.evaluate)

# A body that carries the configured legal footer (name + unsubscribe + address).
BODY = (
    "<p>Hello — a short note.</p><hr/>"
    "<p>Acme Holdings, Inc.<br/>123 Main St, Anytown<br/>"
    "If you no longer wish to hear from us, reply unsubscribe.</p>"
)

# Inject a fixed clock + date so the example is deterministic.
NOW = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)  # 10:00 — inside window
TODAY = date(2026, 6, 1)


def show(label, action):
    result = engine.preflight(action, now=NOW, today=TODAY)
    verdict = "PASS" if result.passed else f"{result.disposition.upper()} @ {result.gate}"
    print(f"{label:<34} {verdict}" + (f" — {result.reason}" if result.reason else ""))


clean = {
    "sender_address": "sender@example.com",
    "recipient_address": "recipient@example.org",
    "body": BODY,
    "entity": {"status": "prospect"},
    "last_action_date": None,  # never contacted -> cadence passes
}

# 2) A clean action clears all seven gates.
show("clean action:", clean)

# 3) A malformed recipient is a hard BLOCK (fix the action).
show("malformed recipient:", {**clean, "recipient_address": "not-an-address"})

# 4) A suppressed entity is a hard BLOCK.
show("suppressed entity:", {**clean, "entity": {"status": "existing_relationship"}})

# 5) Cadence with no hydrated history DEFERS — fail-closed; we never assume the
#    recipient has never been contacted.
no_history = {k: v for k, v in clean.items() if k != "last_action_date"}
show("cadence not hydrated:", no_history)

# 6) Outside the send window DEFERS (retry later).
late = engine.preflight(clean, now=datetime(2026, 6, 1, 22, 0, tzinfo=timezone.utc), today=TODAY)
print(f"{'outside send window:':<34} {late.disposition.upper()} @ {late.gate} — {late.reason}")
