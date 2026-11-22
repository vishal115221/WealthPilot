"""Central authorization policy for new paper-trading entries.

This policy is deliberately separate from the PAPER/LIVE portfolio display
selector. It authorizes entry intent only; risk, quote, capability, kill-switch,
and ledger validation remain mandatory at the execution boundary.
"""
from enum import Enum


class OperatingMode(str, Enum):
    MANUAL = "MANUAL"
    SEMI_AUTOMATED = "SEMI_AUTOMATED"
    FULLY_AUTOMATED = "FULLY_AUTOMATED"


class EntryPath(str, Enum):
    MANUAL = "MANUAL"
    APPROVAL = "APPROVAL"
    AUTONOMOUS = "AUTONOMOUS"


class OperatingModeError(RuntimeError):
    """Raised when an entry path is not authorized by the active operating mode."""


def normalize_operating_mode(value):
    """Return a supported operating mode; reject unknown values closed."""
    if isinstance(value, OperatingMode):
        return value
    if not isinstance(value, str):
        raise ValueError("Operating mode must be MANUAL, SEMI_AUTOMATED or FULLY_AUTOMATED.")
    try:
        return OperatingMode(value.strip().upper())
    except ValueError:
        raise ValueError(
            "Operating mode must be MANUAL, SEMI_AUTOMATED or FULLY_AUTOMATED."
        ) from None


def authorize_new_entry(
    *,
    mode,
    entry_path,
    explicit_user_action=False,
    approval_verified=False,
    autonomous_pipeline_ready=False,
    risk_limits_active=False,
):
    """Fail closed unless the active mode and entry authorization match.

    This is an additional policy gate, never a replacement for deterministic
    risk checks, fresh quotes, capability readiness, or emergency controls.
    """
    selected_mode = normalize_operating_mode(mode)
    if isinstance(entry_path, EntryPath):
        selected_path = entry_path
    else:
        try:
            selected_path = EntryPath(str(entry_path).strip().upper())
        except (ValueError, AttributeError):
            raise OperatingModeError("Unknown paper entry path; entry blocked.") from None

    flags = {
        "explicit_user_action": explicit_user_action,
        "approval_verified": approval_verified,
        "autonomous_pipeline_ready": autonomous_pipeline_ready,
        "risk_limits_active": risk_limits_active,
    }
    if any(not isinstance(value, bool) for value in flags.values()):
        raise OperatingModeError("Operating-mode authorization flags must be booleans.")

    if selected_mode is OperatingMode.MANUAL:
        allowed = selected_path is EntryPath.MANUAL and explicit_user_action
        reason = "MANUAL mode requires a direct, explicit user action."
    elif selected_mode is OperatingMode.SEMI_AUTOMATED:
        allowed = selected_path is EntryPath.APPROVAL and approval_verified
        reason = "SEMI_AUTOMATED mode requires a verified, explicit proposal approval."
    else:
        allowed = (
            selected_path is EntryPath.AUTONOMOUS
            and autonomous_pipeline_ready
            and risk_limits_active
        )
        reason = (
            "FULLY_AUTOMATED mode requires a validated autonomous entry pipeline "
            "and active deterministic risk limits."
        )

    if not allowed:
        raise OperatingModeError(reason)

    return {
        "authorized": True,
        "mode": selected_mode.value,
        "entry_path": selected_path.value,
    }
