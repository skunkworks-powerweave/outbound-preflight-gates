# Forking this into your product

No domain code to strip — you supply your footer markers, send window, cadence gap, and suppression rules. The gate *logic* (and its fail-closed defaults) is fixed; you tune its *parameters*.

## 1. Configure the policy

```python
from outbound_preflight_gates import PreflightPolicy

policy = PreflightPolicy(
    legal_name="Your Legal Entity, Inc.",   # if present in the body, footer is satisfied
    mailing_address="123 Main St, Anytown",  # required alongside an unsubscribe marker otherwise
    unsubscribe_marker="unsubscribe",        # the opt-out text your footer must contain
    timezone_name="America/New_York",        # IANA name for the send window
    send_window_start_hour=6,                # 6am local …
    send_window_end_hour=15,                 # … to 3pm local (end exclusive)
    min_cadence_days=7,                      # minimum days between actions per recipient
)
```

## 2. Wire a do-not-contact check

The check is any callable `(entity, recipient) -> (blocked: bool, reasons: list[str])`. The bundled `DoNotContactList` is config-driven:

```python
from outbound_preflight_gates import DoNotContactList

dnc = DoNotContactList(
    suppressed_statuses={"existing_relationship", "former_relationship"},
    suppressed_segments={"do_not_solicit"},
    # custom field names if your entities differ:
    # status_field="lifecycle", segment_field="bucket", suppressed_flag_field="hold",
)
```

Or back it with your own store — anything with the right shape works:

```python
def dnc_check(entity, recipient):
    if my_db.is_suppressed(entity.get("id")):
        return True, ["suppressed_in_store"]
    return False, []
```

> **Fail-closed:** if you pass `dnc_check=None`, the do-not-contact gate **defers** whenever an entity is present (it cannot prove the entity is contactable). Wire a real check before you go live.

## 3. Build the engine and run it per action

```python
from outbound_preflight_gates import PreflightEngine

engine = PreflightEngine(policy, dnc_check=dnc.evaluate)

result = engine.preflight({
    "sender_address": "sender@example.com",
    "recipient_address": "recipient@example.org",
    "body": rendered_body_with_footer,
    "entity": {"status": "prospect"},        # for the do-not-contact gate
    "recipient": {"issue": False},           # for the recipient-issue gate
    "last_action_date": last_sent_or_None,   # for the cadence gate (None = never)
    "duplicate": already_recorded,           # for the idempotency gate
})

if result.passed:
    send(...)
elif result.disposition == "defer":
    requeue_for_later(reason=result.reason)  # window/cadence/check-unavailable
else:  # "block"
    drop_and_alert(gate=result.gate, reason=result.reason)  # fix the action
```

## 4. Hydrate the cadence evidence (don't skip this)

The cadence gate **defers** unless you prove the gap was checked. Supply one of:

- `"last_action_date": <date | datetime | "YYYY-MM-DD" | None>` — `None` means "I looked, the recipient has never been contacted";
- `"cadence_checked": True` — "I hydrated cross-channel history elsewhere".

Omitting both yields a `cadence_not_hydrated` defer. That is intentional — it is the gate refusing to assume a first touch.

## 5. (Optional) per-channel statutory gates

For non-email channels, `outbound_preflight_gates.channels` adds gates with the same fail-closed discipline:

```python
from outbound_preflight_gates import (
    preflight_linkedin_cadence,   # min-gap cadence cap (default 14d)
    preflight_whatsapp_window,    # 24h customer-care window (template bypass)
    preflight_sms_quiet_hours,    # quiet-hours; fails closed on bad/missing timezone
    preflight_social_daily_cap,   # per-platform daily anti-spam cap
)

r = preflight_sms_quiet_hours(recipient_timezone="America/Chicago")
```

Tune the windows by overriding the module constants (`LINKEDIN_CADENCE_DAYS`, `WHATSAPP_CUSTOMER_CARE_WINDOW_HOURS`, `SMS_QUIET_HOURS_START`/`END`, `SOCIAL_DAILY_LIMITS`).

## What NOT to change

- The **fail-closed branches** in `is_in_send_window` (returns `False` on tz error), `gate_do_not_contact` (defers when the check is `None` or raises), and `gate_cadence` (defers on un-hydrated input). They are the entire reason this library exists; making any of them permissive reopens the exact hole it closes.
- The **address regex** `_ADDRESS_RE` unless you genuinely need a different format — it is deliberately conservative (rejects spaces, requires a dotted TLD of ≥2 letters).
- The **block/defer disposition** of each gate — downstream queues route on it.
- Running the gates **in order** — the engine returns the first failure, and the order puts the cheapest, most-fundamental checks first.
