import html

import httpx

from app.config import Settings

BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"


class EmailConfigError(RuntimeError):
    """Raised when Brevo HTTPS API credentials are missing."""


class EmailDeliveryError(RuntimeError):
    """Raised when Brevo rejects or fails to deliver the email."""


async def send_otp_email(to_email: str, name: str, otp: str, settings: Settings) -> None:
    """Send a 6-digit OTP email using the Brevo HTTPS API (never SMTP)."""
    if not settings.brevo_api_key or not settings.brevo_sender_email:
        raise EmailConfigError("Brevo email service is not configured")

    safe_name = html.escape(name or "Fan")
    payload = {
        "sender": {
            "name": settings.brevo_sender_name,
            "email": settings.brevo_sender_email,
        },
        "to": [{"email": to_email, "name": name or "Fan"}],
        "subject": "Your Krikbuzz Live verification code",
        "htmlContent": (
            f"<p>Hi {safe_name},</p>"
            f"<p>Your Krikbuzz Live verification code is:</p>"
            f"<h2 style='letter-spacing:4px;'>{otp}</h2>"
            f"<p>This code expires in 5 minutes and can only be used once.</p>"
        ),
        "textContent": (
            f"Hi {name or 'Fan'},\n\n"
            f"Your Krikbuzz Live verification code is: {otp}\n\n"
            f"This code expires in 5 minutes and can only be used once."
        ),
    }
    headers = {
        "api-key": settings.brevo_api_key,
        "accept": "application/json",
        "content-type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(BREVO_API_URL, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise EmailDeliveryError("Could not reach email service") from exc

    if resp.status_code >= 400:
        raise EmailDeliveryError(f"Email service rejected request ({resp.status_code})")
