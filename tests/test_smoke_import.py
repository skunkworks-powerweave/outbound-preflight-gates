"""Smoke test: the package and every public symbol import cleanly on bare 3.9."""


def test_package_imports():
    import outbound_preflight_gates  # noqa: F401

    assert outbound_preflight_gates.__version__


def test_public_symbols_present():
    import outbound_preflight_gates as opg

    for name in (
        "PreflightEngine",
        "PreflightPolicy",
        "GateResult",
        "DISPOSITION_PASS",
        "DISPOSITION_BLOCK",
        "DISPOSITION_DEFER",
        "gate_format",
        "gate_legal_footer",
        "gate_send_window",
        "gate_do_not_contact",
        "gate_recipient_issue",
        "gate_cadence",
        "gate_idempotency",
        "validate_address_format",
        "has_legal_footer",
        "is_in_send_window",
        "DoNotContactList",
        "evaluate_recipient_issue",
        "evaluate_delivery_events",
        "DELIVERY_ISSUE_EVENT_TYPES",
        "ChannelGateResult",
        "ChannelReasonCode",
        "preflight_linkedin_cadence",
        "preflight_whatsapp_window",
        "preflight_sms_quiet_hours",
        "preflight_social_daily_cap",
    ):
        assert hasattr(opg, name), f"missing public symbol: {name}"
        assert name in opg.__all__, f"{name} not exported in __all__"
