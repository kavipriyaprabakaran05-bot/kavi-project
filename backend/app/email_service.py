import html

import httpx

from app.config import Settings

RESEND_API_URL = "https://api.resend.com/emails"
BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"


class EmailConfigError(RuntimeError):
    """Raised when no HTTPS email provider is configured."""


class EmailDeliveryError(RuntimeError):
    """Raised when the email provider rejects or fails to deliver the email."""


def _build_otp_content(name: str, otp: str) -> tuple[str, str, str]:
    safe_name = html.escape(name or "Fan")
    subject = "Your Krikbuzz Live verification code"
    html_body = (
        f"<p>Hi {safe_name},</p>"
        f"<p>Your Krikbuzz Live verification code is:</p>"
        f"<h2 style='letter-spacing:4px;'>{otp}</h2>"
        f"<p>This code expires in 5 minutes and can only be used once.</p>"
    )
    text_body = (
        f"Hi {name or 'Fan'},\n\n"
        f"Your Krikbuzz Live verification code is: {otp}\n\n"
        f"This code expires in 5 minutes and can only be used once."
    )
    return subject, html_body, text_body


async def _send_via_resend(
    to_email: str, subject: str, html_body: str, text_body: str, settings: Settings
) -> None:
    payload = {
        "from": settings.resend_sender_email,
        "to": [to_email],
        "subject": subject,
        "html": html_body,
        "text": text_body,
    }
    headers = {
        "Authorization": f"Bearer {settings.resend_api_key}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(RESEND_API_URL, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise EmailDeliveryError("Could not reach email service (Resend)") from exc

    if resp.status_code >= 400:
        detail = ""
        try:
            detail = resp.json().get("message", "")
        except ValueError:
            pass
        msg = f"Resend rejected request ({resp.status_code})"
        if detail:
            msg = f"{msg}: {detail}"
        raise EmailDeliveryError(msg)


async def _send_via_brevo(
    to_email: str, name: str, subject: str, html_body: str, text_body: str, settings: Settings
) -> None:
    payload = {
        "sender": {
            "name": settings.brevo_sender_name,
            "email": settings.brevo_sender_email,
        },
        "to": [{"email": to_email, "name": name or "Fan"}],
        "subject": subject,
        "htmlContent": html_body,
        "textContent": text_body,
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
        raise EmailDeliveryError("Could not reach email service (Brevo)") from exc

    if resp.status_code >= 400:
        raise EmailDeliveryError(f"Email service rejected request ({resp.status_code})")


async def send_otp_email(to_email: str, name: str, otp: str, settings: Settings) -> None:
    """Send a 6-digit OTP email via HTTPS API (Resend preferred, Brevo fallback)."""
    subject, html_body, text_body = _build_otp_content(name, otp)

    if settings.resend_api_key:
        await _send_via_resend(to_email, subject, html_body, text_body, settings)
        return

    if settings.brevo_api_key and settings.brevo_sender_email:
        await _send_via_brevo(to_email, name, subject, html_body, text_body, settings)
        return

    raise EmailConfigError(
        "Email service is not configured (set RESEND_API_KEY or BREVO_API_KEY)"
    )
