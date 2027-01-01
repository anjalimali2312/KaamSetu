"""Phone + OTP authentication helpers.

Swap `send_otp` and `verify_otp` here when connecting a real SMS gateway (e.g. MSG91, Twilio).
Never log OTP values anywhere in this module.
"""
import hmac
import re

import config

PHONE_RE = re.compile(r"^[6-9]\d{9}$")
MAX_OTP_ATTEMPTS = 5
_DEMO_OTP = "123456"


def is_demo_otp_mode() -> bool:
    """Demo OTP is active unless a real SMS provider is configured."""
    return (getattr(config, "OTP_MODE", "demo") or "demo").lower() != "sms"


def demo_otp_hint() -> str:
    """Returns the demo OTP solely for displaying on the login verification page in demo mode."""
    return _DEMO_OTP if is_demo_otp_mode() else ""


def normalise_phone(raw: str) -> str:
    """Strip whitespace and separators, returning digits only."""
    return re.sub(r"[\s\-()]+", "", (raw or "").strip())


def is_valid_phone(phone: str) -> bool:
    return bool(PHONE_RE.fullmatch(phone or ""))


def send_otp(phone: str) -> bool:
    """Send an OTP to `phone`. In demo mode this is a no-op."""
    if is_demo_otp_mode():
        return True
    raise NotImplementedError("Connect an SMS provider in services/auth.py to send real OTPs.")


def verify_otp(phone: str, submitted_otp: str) -> bool:
    """Single function that verifies an OTP code. Replace body when connecting real SMS."""
    code = (submitted_otp or "").strip()
    if not code or not re.fullmatch(r"\d{6}", code):
        return False
    if is_demo_otp_mode():
        return hmac.compare_digest(code, _DEMO_OTP)
    raise NotImplementedError("Connect an SMS provider in services/auth.py to verify real OTPs.")
