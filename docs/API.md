# API reference

```python
from outbound_preflight_gates import (
    PreflightEngine, PreflightPolicy, GateResult,
    DISPOSITION_PASS, DISPOSITION_BLOCK, DISPOSITION_DEFER,
    gate_format, gate_legal_footer, gate_send_window, gate_do_not_contact,
    gate_recipient_issue, gate_cadence, gate_idempotency,
    validate_address_format, has_legal_footer, is_in_send_window,
    DoNotContactList, evaluate_recipient_issue, evaluate_delivery_events,
    DELIVERY_ISSUE_EVENT_TYPES,
    ChannelGateResult, ChannelReasonCode,
    preflight_linkedin_cadence, preflight_whatsapp_window,
    preflight_sms_quiet_hours, preflight_social_daily_cap,
)
```

## `GateResult`

Frozen dataclass — the verdict of a gate (or of the whole engine).

| Field | Type | Meaning |
|-------|------|---------|
| `passed` | `bool` | `True` if the gate cleared |
| `gate` | `str | None` | name of the gate that produced the verdict |
| `reason` | `str | None` | human-readable failure explanation (`None` on pass) |
| `disposition` | `str` | `DISPOSITION_PASS` / `DISPOSITION_BLOCK` / `DISPOSITION_DEFER` |

Constructors: `GateResult.ok(gate=None)`, `GateResult.block(gate, reason)`, `GateResult.defer(gate, reason)`. `to_dict()` returns the plain-dict form.

**Block vs defer.** A *block* means the action violated a rule and must not fire (fix it). A *defer* means the gate could not prove the action is safe right now, but a later attempt may clear it (retry).

## `PreflightPolicy(...)`

Frozen dataclass holding the caller's gate parameters. All defaults are *neutral* (always-open window, 1-day cadence, empty footer config) — set them to your real values.

| Field | Default | Used by |
|-------|---------|---------|
| `legal_name` | `""` | legal-footer gate (present in body ⇒ satisfied) |
| `mailing_address` | `""` | legal-footer gate (required with an unsubscribe marker when no `legal_name` match) |
| `unsubscribe_marker` | `"unsubscribe"` | legal-footer gate |
| `timezone_name` | `"UTC"` | send-window gate (IANA name) |
| `send_window_start_hour` | `0` | send-window gate (inclusive) |
| `send_window_end_hour` | `24` | send-window gate (exclusive) |
| `min_cadence_days` | `1` | cadence gate |

## `PreflightEngine(policy=None, *, dnc_check=None)`

The configured seven-gate chokepoint.

- `policy` — a `PreflightPolicy` (defaults to a neutral one).
- `dnc_check` — `(entity, recipient) -> (blocked, reasons)`; typically `DoNotContactList(...).evaluate`. If `None`, the do-not-contact gate **defers** when an entity is present (fail-closed).

### `engine.preflight(action, *, now=None, today=None) -> GateResult`

Runs all seven gates in order and returns the first failure (or `GateResult.ok()`).

`action` keys consulted:

| Key | Gate |
|-----|------|
| `sender_address`, `recipient_address` | format |
| `body` | legal_footer |
| `entity` | do_not_contact (gate runs only when `entity` is present) |
| `recipient` | do_not_contact (passed through), recipient_issue |
| `last_action_date` / `cadence_checked` | cadence |
| `duplicate` | idempotency |

`now` (timezone-aware `datetime`) and `today` (`date`) are injectable for deterministic send-window / cadence evaluation.

Gate order: `format` → `legal_footer` → `send_window` → `do_not_contact` → `recipient_issue` → `cadence` → `idempotency`.

## The seven gates (individually usable)

| Function | Returns failure as | Notes |
|----------|--------------------|-------|
| `gate_format(action)` | **block** `format` | sender + recipient via `validate_address_format` |
| `gate_legal_footer(action, *, legal_name="", mailing_address="", unsubscribe_marker="unsubscribe")` | **block** `legal_footer` | via `has_legal_footer` |
| `gate_send_window(*, timezone_name, start_hour, end_hour, now=None)` | **defer** `send_window` | **fail-closed**: tz error ⇒ defer |
| `gate_do_not_contact(action, *, dnc_check=None)` | **block** if suppressed / **defer** if check unavailable | **fail-closed**: `None` or raising check ⇒ defer |
| `gate_recipient_issue(action)` | **block** `recipient_issue` | recipient `issue`/`has_issue` truthy |
| `gate_cadence(action, *, min_gap_days, today=None)` | **defer** `cadence` | **fail-closed**: un-hydrated ⇒ `cadence_not_hydrated` defer |
| `gate_idempotency(action)` | **block** `idempotency` | `action["duplicate"] is True` |

### Predicates

- `validate_address_format(address) -> bool` — no spaces, single `@`, dotted TLD of ≥2 letters.
- `has_legal_footer(body, *, legal_name="", mailing_address="", unsubscribe_marker="unsubscribe") -> bool`.
- `is_in_send_window(*, timezone_name, start_hour, end_hour, now=None) -> bool` — **returns `False` on any timezone-infrastructure error** (fail-closed).

## `DoNotContactList(*, suppressed_statuses=None, suppressed_segments=None, status_field="status", segment_field="segment", suppressed_flag_field="suppressed")`

Config-driven suppression evaluator.

### `evaluate(entity=None, recipient=None) -> (blocked: bool, reasons: list[str])`

Accumulates every matching reason: `recipient_issue:<type>` (universal recipient layer), `suppressed_flag`, `status:<value>`, `segment:<value>`.

### Module helpers

- `evaluate_recipient_issue(recipient) -> (has_issue, reason)` — explicit `issue`/`has_issue` marker, then inline flags (hard bounce / complaint / opt-out / blocked / invalid).
- `evaluate_delivery_events(events) -> (has_issue, reason)` — scans `[{"event": ...}]` records against `DELIVERY_ISSUE_EVENT_TYPES`.
- `DELIVERY_ISSUE_EVENT_TYPES` — mapping of standard delivery-event names to normalized reasons.

## Per-channel statutory gates (`outbound_preflight_gates.channels`)

Each returns a frozen `ChannelGateResult(passed, reason, channel, reason_code)`; `reason_code` ∈ `ChannelReasonCode`.

| Function | Rule |
|----------|------|
| `preflight_linkedin_cadence(*, last_dispatched_at=None, daily_quota_remaining=None, now=None)` | min-gap cadence (default `LINKEDIN_CADENCE_DAYS=14`); first touch always passes; zero quota fails |
| `preflight_whatsapp_window(*, last_inbound_at=None, is_template_message=False, template_id=None, now=None)` | 24h customer-care window (`WHATSAPP_CUSTOMER_CARE_WINDOW_HOURS=24`); template path requires a non-empty `template_id` |
| `preflight_sms_quiet_hours(*, recipient_timezone, recipient_local_now=None, utc_now=None)` | quiet hours `[SMS_QUIET_HOURS_START=21, SMS_QUIET_HOURS_END=8)` local; **fails closed** on missing/invalid timezone |
| `preflight_social_daily_cap(*, platform, daily_dispatch_count)` | per-platform daily cap (`SOCIAL_DAILY_LIMITS`, default `SOCIAL_DEFAULT_DAILY_LIMIT=30`); empty `platform` raises `ValueError` |

Channel constants are tunable by overriding them on the `channels` module.

## Constants

- `DISPOSITION_PASS == "pass"`, `DISPOSITION_BLOCK == "block"`, `DISPOSITION_DEFER == "defer"`.
