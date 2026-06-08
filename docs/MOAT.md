# The moat: preflight that fails closed where the safe answer isn't obvious

## The problem

Any system that sends on its own — messages, notifications, outreach — needs a gauntlet of checks before each send: is the address valid, is there a legal footer, is it the right hour, has the recipient opted out, did they already get this, are we sending too often. Writing those checks is easy. Writing them so they fail *safely* is not, and that is exactly where teams get burned.

The trap is that for three of these checks the *obvious* default is permissive and the *correct* default is restrictive:

- The timezone library throws (bad tz name, missing tzdata) → the easy code returns "yes, we're in the window" and sends at 3am.
- The do-not-contact service is unreachable → the easy code returns "not suppressed" and contacts someone who opted out.
- Nobody hydrated the recipient's cross-channel history → the easy code assumes "first touch" and sends, blowing the minimum-gap rule.

Each of these is a single missing `else` away from a real incident — a statutory-window violation, an opt-out breach, a complaint spike — and none of them shows up in a green test suite, because the happy path works. They only surface when infrastructure degrades, which is the worst possible time to discover that your safety checks default to "send it".

## The structural advantage

`outbound-preflight-gates` makes the restrictive default *the* default on every ambiguous gate, as a structural property rather than a thing each caller has to remember:

- **Send window** — `is_in_send_window` wraps the timezone resolution in a try/except that logs and returns `False` on **any** error. An infrastructure failure reads as "outside the window", so the gate defers. There is no code path where a timezone error produces a send.
- **Do-not-contact** — `gate_do_not_contact` defers if no check is wired *and* defers if the injected check raises. The recipient is treated as suppressed until something proves otherwise. "We couldn't check" is never "go ahead".
- **Cadence** — `gate_cadence` refuses to evaluate the gap unless the caller either supplies a last-action date (possibly `None`, meaning "I checked, there isn't one") or explicitly asserts `cadence_checked=True`. Absent that evidence it defers with `cadence_not_hydrated`. The gate will not invent a "first touch" assumption to let a send through.

The other four gates are conventional hard checks (a malformed address, a missing footer, a flagged recipient, a duplicate are all blocks), but the three above are the ones that are *hard to get right* and *expensive to get wrong*, and they are correct here by construction.

Two more properties make the gauntlet usable in production:

- **Block vs defer.** A `GateResult` says not just "no" but *which kind of no*: a **block** ("the address is malformed", "no footer") means fix the action; a **defer** ("outside window", "cadence gap", "check unavailable") means retry later. A dispatcher can drop blocks and re-queue defers without re-parsing prose — which is what lets a queue keep moving while still never sending something unsafe.
- **Immutable verdicts.** Results are frozen, so a recorded preflight decision can be trusted as-emitted in an audit trail.

## Why it is hard to retrofit

The fail-closed gaps are invisible until infrastructure degrades. A team ships preflight checks, the suite is green, and the permissive defaults sit there as latent landmines. The fix, after the incident, is to audit every check for "what does this do when its dependency is down or its input is missing" — and to re-derive the block/defer taxonomy under pressure. Adopting this engine means the safe defaults, the statutory-window comparisons, the address regex, and the block/defer split arrive together, already proven, in a zero-dependency module. The same logic shipped in a high-volume send pipeline; here it is lifted out, de-domained, and made injectable.

## Where it pays off most

Anywhere code dispatches to people without a human in the loop on each send, and where a bad send has real cost: outreach and notification systems, drip sequences, alerting that respects quiet hours, anything under a statutory send-window or opt-out regime. It composes naturally with a do-not-contact store (inject `evaluate`), a per-recipient cadence ledger (hydrate `last_action_date`), and — for non-email channels — the per-channel statutory gates in `channels.py` (quiet hours, the 24h customer-care window, daily anti-spam caps).
