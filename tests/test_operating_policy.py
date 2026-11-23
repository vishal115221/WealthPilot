import pytest

from config.settings import settings
from trading_modes.operating_policy import (
    EntryPath,
    OperatingMode,
    OperatingModeError,
    authorize_new_entry,
    normalize_operating_mode,
)


def test_operating_mode_is_separate_from_paper_live_portfolio_mode():
    assert settings.trading_mode == "PAPER"
    # OPERATING_MODE is intentionally configurable via the user's .env.
    # The entry mode must be a supported authorization mode, not the
    # independent PAPER/LIVE portfolio selector.
    assert settings.operating_mode in {
        "MANUAL",
        "SEMI_AUTOMATED",
        "FULLY_AUTOMATED",
    }


@pytest.mark.parametrize("mode", [
    "MANUAL",
    "SEMI_AUTOMATED",
    "FULLY_AUTOMATED",
])
def test_all_three_operating_modes_are_recognized(mode):
    assert normalize_operating_mode(mode).value == mode


@pytest.mark.parametrize("mode", ["", "AUTO", "LIVE", None, 123])
def test_unknown_operating_mode_is_rejected(mode):
    with pytest.raises(ValueError, match="Operating mode"):
        normalize_operating_mode(mode)


def test_manual_mode_requires_direct_user_action():
    result = authorize_new_entry(
        mode=OperatingMode.MANUAL,
        entry_path=EntryPath.MANUAL,
        explicit_user_action=True,
    )
    assert result == {
        "authorized": True,
        "mode": "MANUAL",
        "entry_path": "MANUAL",
    }


@pytest.mark.parametrize("kwargs", [
    {"entry_path": "MANUAL", "explicit_user_action": False},
    {"entry_path": "APPROVAL", "explicit_user_action": True},
    {"entry_path": "AUTONOMOUS", "explicit_user_action": True},
])
def test_manual_mode_rejects_non_manual_or_implicit_entry(kwargs):
    with pytest.raises(OperatingModeError):
        authorize_new_entry(mode="MANUAL", **kwargs)


def test_semi_automated_requires_verified_approval():
    result = authorize_new_entry(
        mode="SEMI_AUTOMATED",
        entry_path="APPROVAL",
        approval_verified=True,
    )
    assert result["authorized"] is True


@pytest.mark.parametrize("kwargs", [
    {"entry_path": "APPROVAL", "approval_verified": False},
    {"entry_path": "MANUAL", "explicit_user_action": True},
    {"entry_path": "AUTONOMOUS", "autonomous_pipeline_ready": True, "risk_limits_active": True},
])
def test_semi_automated_rejects_unapproved_or_wrong_entry_path(kwargs):
    with pytest.raises(OperatingModeError):
        authorize_new_entry(mode="SEMI_AUTOMATED", **kwargs)


def test_fully_automated_requires_ready_pipeline_and_risk_limits():
    result = authorize_new_entry(
        mode="FULLY_AUTOMATED",
        entry_path="AUTONOMOUS",
        autonomous_pipeline_ready=True,
        risk_limits_active=True,
    )
    assert result["authorized"] is True


@pytest.mark.parametrize("kwargs", [
    {"entry_path": "AUTONOMOUS", "autonomous_pipeline_ready": False, "risk_limits_active": True},
    {"entry_path": "AUTONOMOUS", "autonomous_pipeline_ready": True, "risk_limits_active": False},
    {"entry_path": "AUTONOMOUS", "autonomous_pipeline_ready": False, "risk_limits_active": False},
    {"entry_path": "MANUAL", "explicit_user_action": True, "autonomous_pipeline_ready": True, "risk_limits_active": True},
])
def test_fully_automated_fails_closed_without_all_prerequisites(kwargs):
    with pytest.raises(OperatingModeError):
        authorize_new_entry(mode="FULLY_AUTOMATED", **kwargs)


def test_non_boolean_authorization_flags_are_rejected():
    with pytest.raises(OperatingModeError, match="must be booleans"):
        authorize_new_entry(
            mode="MANUAL",
            entry_path="MANUAL",
            explicit_user_action=1,
        )
