# Architecture

`outbound-preflight-gates` is a small, zero-dependency library with no I/O and no domain vocabulary — a result type, seven gate functions, a configured engine that composes them, a config-driven do-not-contact evaluator, and an optional per-channel gate module.

## Module map

| Module | Responsibility |
|--------|----------------|
| `outbound_preflight_gates/result.py` | `GateResult` — the frozen `{passed, gate, reason, disposition}` verdict, plus the `DISPOSITION_*` constants and the `ok` / `block` / `defer` constructors. No logic. |
| `outbound_preflight_gates/gates.py` | The seven gate functions (`gate_format`, `gate_legal_footer`, `gate_send_window`, `gate_do_not_contact`, `gate_recipient_issue`, `gate_cadence`, `gate_idempotency`), the address regex `_ADDRESS_RE`, and the fail-closed helpers (`is_in_send_window`, `validate_address_format`, `has_legal_footer`). No I/O, no domain. |
| `outbound_preflight_gates/engine.py` | `PreflightEngine` (the configured chokepoint) + `PreflightPolicy` (the caller's gate parameters). Runs the gates in a fixed order; returns the first failure. The do-not-contact check and the clock are injected. |
| `outbound_preflight_gates/do_not_contact.py` | `DoNotContactList` (config-driven suppression by status / segment / flag) + the universal recipient-issue layer (`evaluate_recipient_issue`, `evaluate_delivery_events`, `DELIVERY_ISSUE_EVENT_TYPES`). |
| `outbound_preflight_gates/channels.py` | Optional per-channel statutory gates: cadence cap, 24h customer-care window, quiet-hours, per-platform daily caps. `ChannelGateResult` + tunable window constants. |
| `outbound_preflight_gates/__init__.py` | Re-exports the public API and `__version__`. |

## How the engine works

A candidate **action** is a plain dict. The engine reads only the keys each gate needs and runs the gates in order, short-circuiting on the first failure:

```
preflight(action)
   │
   ├─ 1. gate_format          sender_address, recipient_address ─► block on malformed
   ├─ 2. gate_legal_footer    body + policy footer markers       ─► block if footer absent
   ├─ 3. gate_send_window     policy window + injected clock      ─► DEFER outside window / on tz failure  ★fail-closed
   ├─ 4. gate_do_not_contact  entity (+ recipient) via dnc_check  ─► block if suppressed / DEFER if check unavailable  ★fail-closed
   │        (run only when an `entity` is present)
   ├─ 5. gate_recipient_issue recipient issue flag                ─► block if recipient flagged
   ├─ 6. gate_cadence         last_action_date / cadence_checked  ─► DEFER inside gap / DEFER if not hydrated  ★fail-closed
   └─ 7. gate_idempotency     duplicate flag                      ─► block if duplicate
   │
   ▼
GateResult.ok()    (only if all seven clear)
```

`★fail-closed` marks the three gates whose default — when evidence is missing or infrastructure fails — is to **deny**, not allow.

## The three fail-closed gates in detail

```
send_window:   ZoneInfo(timezone) ──raises──► except: log + return False  (read as "outside window" -> DEFER)
do_not_contact: dnc_check is None ─────────► DEFER "check_unavailable"
                dnc_check(...) ──raises──► except: DEFER "check_unavailable"  (read as "suppressed")
cadence:       neither last_action_date key nor cadence_checked=True ──► DEFER "cadence_not_hydrated"
               (the gate refuses to assume "never contacted")
```

Each of these is a place where the *obvious* default is permissive and *wrong*. The library makes the restrictive default structural, not a thing each caller has to remember.

## Seams (injection points)

| Seam | How to use it |
|------|----------------|
| **Do-not-contact check** | `PreflightEngine(..., dnc_check=callable)` — `(entity, recipient) -> (blocked, reasons)`. Typically `DoNotContactList(...).evaluate`, but any callable with that shape works (a DB query, a remote service wrapper). |
| **Clock** | `engine.preflight(action, now=<aware datetime>, today=<date>)` — inject deterministic time for the send-window and cadence gates. |
| **Legal footer markers** | `PreflightPolicy(legal_name=..., mailing_address=..., unsubscribe_marker=...)` — what counts as a present footer is yours. |
| **Send window** | `PreflightPolicy(timezone_name=..., send_window_start_hour=..., send_window_end_hour=...)`. |
| **Cadence gap** | `PreflightPolicy(min_cadence_days=...)`. |
| **Suppression rules** | `DoNotContactList(suppressed_statuses=..., suppressed_segments=..., status_field=..., segment_field=..., suppressed_flag_field=...)`. |
| **Per-channel windows** | Override the module constants in `channels.py` (`LINKEDIN_CADENCE_DAYS`, `WHATSAPP_CUSTOMER_CARE_WINDOW_HOURS`, `SMS_QUIET_HOURS_START/END`, `SOCIAL_DAILY_LIMITS`). |
| Runtime dependencies | **None.** (`zoneinfo` is stdlib on 3.9+; the `tzdata`/`backports.zoneinfo` extra covers <3.9.) |

## Design invariants

- **Fail-closed on every ambiguous gate** — send-window, do-not-contact, and cadence deny when they cannot prove safety. An infrastructure error or un-hydrated input never reads as "allowed".
- **First-failure short-circuit** — `preflight` returns the first failing gate's verdict, so the cheapest/most-fundamental checks (format, footer) run before the costlier ones.
- **Block vs defer is explicit** — a `GateResult` carries a `disposition` so callers route "fix the action" (block) and "retry later" (defer) without re-parsing the reason string.
- **Verdicts are immutable** — `GateResult` and `ChannelGateResult` are frozen dataclasses; a recorded decision cannot be edited in place.
- **Domain-neutral** — every policy value (footer markers, window, timezone, cadence, suppression rules) is caller-supplied. The library knows nothing about what is being sent or to whom.
- **Offline + injectable** — no network I/O; the do-not-contact check and the clock are seams, so the whole engine is exercisable in-process.
