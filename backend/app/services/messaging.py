"""Configurable Email and Indian SMS OTP/Invitation delivery adapters.

Never fabricates delivery success when credentials are missing or upstream gateways fail.
Never logs OTP digits, invitation secrets, API keys, or SMTP credentials.
"""

from dataclasses import dataclass
from email.message import EmailMessage
import smtplib
import ssl

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.core.security import mask_email, mask_phone

logger = get_logger("messaging")


class ProviderDeliveryError(Exception):
    """Raised when an Email or SMS provider is unconfigured, times out, or fails delivery."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        is_unconfigured: bool = False,
        provider_name: str = "none",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.is_unconfigured = is_unconfigured
        self.provider_name = provider_name


@dataclass(frozen=True, slots=True)
class DeliveryReceipt:
    """Non-secret confirmation of an accepted provider dispatch."""

    channel: str
    provider: str
    message_id: str | None = None


def is_email_configured(settings: Settings) -> bool:
    """Return True only when an explicit Email provider and required credentials exist."""
    provider = (settings.EMAIL_PROVIDER or "none").lower()
    if provider == "none" or not settings.EMAIL_FROM_ADDRESS:
        return False
    if provider == "smtp":
        return bool(settings.SMTP_HOST and settings.SMTP_PORT)
    if provider in {"resend", "sendgrid"}:
        return bool(settings.EMAIL_API_KEY)
    if provider == "webhook":
        return bool(settings.EMAIL_API_URL)
    return False


def is_sms_configured(settings: Settings) -> bool:
    """Return True only when an explicit Indian SMS OTP gateway and credentials exist."""
    provider = (settings.SMS_PROVIDER or "none").lower()
    if provider == "none":
        return False
    if provider == "msg91":
        return bool(settings.SMS_API_KEY and settings.SMS_SENDER_ID)
    if provider == "fast2sms":
        return bool(settings.SMS_API_KEY)
    if provider == "twilio":
        return bool(settings.SMS_ACCOUNT_SID and settings.SMS_API_KEY and settings.SMS_FROM_NUMBER)
    if provider == "webhook":
        return bool(settings.SMS_API_URL)
    return False


def get_provider_status(settings: Settings) -> dict[str, object]:
    """Return safe public status of configured Email and SMS verification channels."""
    email_ok = is_email_configured(settings)
    sms_ok = is_sms_configured(settings)
    return {
        "email_configured": email_ok,
        "email_provider": settings.EMAIL_PROVIDER if email_ok else "none",
        "sms_configured": sms_ok,
        "sms_provider": settings.SMS_PROVIDER if sms_ok else "none",
    }


def _send_via_smtp(settings: Settings, *, to_email: str, subject: str, text_body: str, html_body: str) -> str | None:
    msg = EmailMessage()
    msg["From"] = f"{settings.EMAIL_FROM_NAME} <{settings.EMAIL_FROM_ADDRESS}>"
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    timeout = settings.PROVIDER_TIMEOUT_SECONDS
    if settings.SMTP_USE_SSL:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL(settings.SMTP_HOST or "", settings.SMTP_PORT, timeout=timeout, context=ctx) as server:
            if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
                server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
            server.send_message(msg)
    else:
        with smtplib.SMTP(settings.SMTP_HOST or "", settings.SMTP_PORT, timeout=timeout) as server:
            if settings.SMTP_USE_TLS:
                server.starttls(context=ssl.create_default_context())
            if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
                server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
            server.send_message(msg)
    return None


def _send_email_http(settings: Settings, *, to_email: str, subject: str, text_body: str, html_body: str) -> str | None:
    provider = settings.EMAIL_PROVIDER.lower()
    timeout = httpx.Timeout(settings.PROVIDER_TIMEOUT_SECONDS)

    if provider == "resend":
        url = settings.EMAIL_API_URL or "https://api.resend.com/emails"
        headers = {"Authorization": f"Bearer {settings.EMAIL_API_KEY}", "Content-Type": "application/json"}
        payload = {
            "from": f"{settings.EMAIL_FROM_NAME} <{settings.EMAIL_FROM_ADDRESS}>",
            "to": [to_email],
            "subject": subject,
            "text": text_body,
            "html": html_body,
        }
    elif provider == "sendgrid":
        url = settings.EMAIL_API_URL or "https://api.sendgrid.com/v3/mail/send"
        headers = {"Authorization": f"Bearer {settings.EMAIL_API_KEY}", "Content-Type": "application/json"}
        payload = {
            "personalizations": [{"to": [{"email": to_email}]}],
            "from": {"email": settings.EMAIL_FROM_ADDRESS, "name": settings.EMAIL_FROM_NAME},
            "subject": subject,
            "content": [
                {"type": "text/plain", "value": text_body},
                {"type": "text/html", "value": html_body},
            ],
        }
    elif provider == "webhook":
        url = settings.EMAIL_API_URL or ""
        headers = {"Content-Type": "application/json"}
        if settings.EMAIL_API_KEY:
            headers["Authorization"] = f"Bearer {settings.EMAIL_API_KEY}"
        payload = {
            "from": settings.EMAIL_FROM_ADDRESS,
            "from_name": settings.EMAIL_FROM_NAME,
            "to": to_email,
            "subject": subject,
            "text": text_body,
            "html": html_body,
        }
    else:
        raise ProviderDeliveryError("Email provider is not supported.", status_code=503, is_unconfigured=True)

    with httpx.Client(timeout=timeout) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise ProviderDeliveryError(
                f"Email gateway returned HTTP {resp.status_code}.",
                status_code=502,
                provider_name=provider,
            )
        try:
            data = resp.json()
            if isinstance(data, dict):
                return str(data.get("id") or data.get("message_id") or "") or None
        except Exception:
            pass
        return None


def send_email_message(
    settings: Settings,
    *,
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str,
    purpose_label: str,
) -> DeliveryReceipt:
    """Dispatch an email via the configured provider with safe retry and strict non-secret logging."""
    provider = (settings.EMAIL_PROVIDER or "none").lower()
    if not is_email_configured(settings):
        raise ProviderDeliveryError(
            "Email provider is not configured. Configure SMTP or Email API credentials in .env.",
            status_code=503,
            is_unconfigured=True,
            provider_name=provider,
        )

    last_exc: Exception | None = None
    attempts = 1 + max(0, settings.PROVIDER_MAX_RETRIES)
    for attempt in range(1, attempts + 1):
        try:
            if provider == "smtp":
                msg_id = _send_via_smtp(
                    settings,
                    to_email=to_email,
                    subject=subject,
                    text_body=text_body,
                    html_body=html_body,
                )
            else:
                msg_id = _send_email_http(
                    settings,
                    to_email=to_email,
                    subject=subject,
                    text_body=text_body,
                    html_body=html_body,
                )
            logger.info(
                "Email dispatch succeeded purpose=%s provider=%s recipient=%s",
                purpose_label,
                provider,
                mask_email(to_email),
            )
            return DeliveryReceipt(channel="EMAIL", provider=provider, message_id=msg_id)
        except ProviderDeliveryError as exc:
            last_exc = exc
        except Exception as exc:
            last_exc = exc
        logger.warning(
            "Email dispatch attempt=%s/%s failed purpose=%s provider=%s recipient=%s",
            attempt,
            attempts,
            purpose_label,
            provider,
            mask_email(to_email),
        )

    logger.error(
        "email_delivery_failed",
        extra={
            "extra_fields": {
                "provider": provider,
                "purpose": purpose_label,
                "recipient": mask_email(to_email),
                "error_type": type(last_exc).__name__ if last_exc else "UnknownError",
            }
        },
    )
    raise ProviderDeliveryError(
        f"Failed to deliver verification email via {provider}. Please verify provider settings.",
        status_code=502,
        provider_name=provider,
    ) from last_exc


def send_sms_otp_message(
    settings: Settings,
    *,
    phone_e164: str,
    otp_code: str | None = None,
    text_message: str,
    purpose_label: str,
) -> DeliveryReceipt:
    """Dispatch an OTP or invite SMS to an Indian mobile number (+91XXXXXXXXXX) via configured gateway."""
    provider = (settings.SMS_PROVIDER or "none").lower()
    if not is_sms_configured(settings):
        raise ProviderDeliveryError(
            "SMS OTP provider is not configured. Configure Indian SMS gateway credentials in .env.",
            status_code=503,
            is_unconfigured=True,
            provider_name=provider,
        )

    digits10 = phone_e164[-10:] if len(phone_e164) >= 10 else phone_e164
    timeout = httpx.Timeout(settings.PROVIDER_TIMEOUT_SECONDS)

    def _dispatch_once() -> str | None:
        if provider == "msg91":
            url = settings.SMS_API_URL or "https://control.msg91.com/api/v5/flow/"
            headers = {
                "authkey": settings.SMS_API_KEY or "",
                "Content-Type": "application/json",
            }
            payload: dict[str, object] = {
                "sender": settings.SMS_SENDER_ID,
                "short_url": "0",
                "mobiles": f"91{digits10}",
                "recipients": [
                    {
                        "mobiles": f"91{digits10}",
                        **({"otp": otp_code} if otp_code else {"message": text_message}),
                    }
                ],
            }
            if settings.SMS_TEMPLATE_ID:
                payload["template_id"] = settings.SMS_TEMPLATE_ID
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(url, headers=headers, json=payload)
        elif provider == "fast2sms":
            url = settings.SMS_API_URL or "https://www.fast2sms.com/dev/bulkV2"
            headers = {
                "authorization": settings.SMS_API_KEY or "",
                "Content-Type": "application/json",
            }
            payload = {
                "route": "dlt" if settings.SMS_TEMPLATE_ID else "otp",
                "sender_id": settings.SMS_SENDER_ID or "FSTSMS",
                "numbers": digits10,
                "message": settings.SMS_TEMPLATE_ID or text_message,
                **({"variables_values": otp_code} if otp_code and settings.SMS_TEMPLATE_ID else {}),
            }
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(url, headers=headers, json=payload)
        elif provider == "twilio":
            sid = settings.SMS_ACCOUNT_SID or ""
            url = settings.SMS_API_URL or f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(
                    url,
                    auth=(sid, settings.SMS_API_KEY or ""),
                    data={
                        "To": phone_e164,
                        "From": settings.SMS_FROM_NUMBER or "",
                        "Body": text_message,
                    },
                )
        elif provider == "webhook":
            url = settings.SMS_API_URL or ""
            headers = {"Content-Type": "application/json"}
            if settings.SMS_API_KEY:
                headers["Authorization"] = f"Bearer {settings.SMS_API_KEY}"
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(
                    url,
                    headers=headers,
                    json={
                        "to": phone_e164,
                        "sender_id": settings.SMS_SENDER_ID,
                        "template_id": settings.SMS_TEMPLATE_ID,
                        "entity_id": settings.SMS_ENTITY_ID,
                        "message": text_message,
                        **({"otp": otp_code} if otp_code else {}),
                    },
                )
        else:
            raise ProviderDeliveryError("SMS provider is not supported.", status_code=503, is_unconfigured=True)

        if resp.status_code >= 400:
            raise ProviderDeliveryError(
                f"SMS gateway returned HTTP {resp.status_code}.",
                status_code=502,
                provider_name=provider,
            )
        try:
            data = resp.json()
            if isinstance(data, dict):
                return str(data.get("request_id") or data.get("sid") or data.get("message_id") or "") or None
        except Exception:
            pass
        return None

    last_exc: Exception | None = None
    attempts = 1 + max(0, settings.PROVIDER_MAX_RETRIES)
    for attempt in range(1, attempts + 1):
        try:
            msg_id = _dispatch_once()
            logger.info(
                "SMS dispatch succeeded purpose=%s provider=%s recipient=%s",
                purpose_label,
                provider,
                mask_phone(phone_e164),
            )
            return DeliveryReceipt(channel="SMS", provider=provider, message_id=msg_id)
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "SMS dispatch attempt=%s/%s failed purpose=%s provider=%s recipient=%s",
                attempt,
                attempts,
                purpose_label,
                provider,
                mask_phone(phone_e164),
            )

    logger.error(
        "sms_delivery_failed",
        extra={
            "extra_fields": {
                "provider": provider,
                "purpose": purpose_label,
                "recipient": mask_phone(phone_e164),
                "error_type": type(last_exc).__name__ if last_exc else "UnknownError",
            }
        },
    )
    raise ProviderDeliveryError(
        f"Failed to deliver SMS OTP via {provider}. Please verify SMS gateway settings.",
        status_code=502,
        provider_name=provider,
    ) from last_exc


def send_otp_email(settings: Settings, *, to_email: str, otp_code: str, purpose_title: str) -> DeliveryReceipt:
    """Format and deliver a 6-digit OTP email valid for 5 minutes."""
    subject = f"Adinath Agro Service — {purpose_title} Code"
    text_body = (
        f"Adinath Agro Service ERP\n\n"
        f"Your 6-digit verification code for {purpose_title} is: {otp_code}\n\n"
        f"This code expires in {settings.OTP_EXPIRE_MINUTES} minutes. "
        f"Do not share this code with anyone.\n"
    )
    html_body = (
        "<div style='font-family:Arial,sans-serif;max-width:520px;margin:0 auto;padding:20px;border:1px solid #D5DDE5;border-radius:8px;'>"
        "<h2 style='color:#123B63;margin:0 0 8px;'>Adinath Agro Service</h2>"
        f"<p style='color:#263445;margin:0 0 12px;'>Use the verification code below for <strong>{purpose_title}</strong>:</p>"
        f"<div style='font-size:28px;font-weight:700;letter-spacing:6px;color:#123B63;background:#F3F6F9;padding:12px 16px;text-align:center;border-radius:6px;'>{otp_code}</div>"
        f"<p style='color:#718096;font-size:13px;margin-top:14px;'>This code expires in {settings.OTP_EXPIRE_MINUTES} minutes. If you did not request this, ignore this email.</p>"
        "</div>"
    )
    return send_email_message(
        settings,
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        purpose_label=purpose_title,
    )


def send_invitation_email(
    settings: Settings,
    *,
    to_email: str,
    full_name: str,
    role_display: str,
    invite_link: str,
    otp_code: str,
    expire_hours: int,
) -> DeliveryReceipt:
    """Send an Owner/Admin-issued employee invitation link and verification OTP."""
    subject = "Invitation to Join Adinath Agro Service ERP"
    text_body = (
        f"Hello {full_name},\n\n"
        f"You have been invited to join Adinath Agro Service ERP with the role: {role_display}.\n\n"
        f"Open this link to verify your contact details and set your password:\n{invite_link}\n\n"
        f"Email verification code: {otp_code}\n"
        f"This invitation expires in {expire_hours} hours.\n"
    )
    html_body = (
        "<div style='font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:20px;border:1px solid #D5DDE5;border-radius:8px;'>"
        "<h2 style='color:#123B63;margin:0 0 8px;'>Adinath Agro Service ERP</h2>"
        f"<p style='color:#263445;'>Hello <strong>{full_name}</strong>,</p>"
        f"<p style='color:#263445;'>You have been invited to activate an employee account with role <strong>{role_display}</strong>.</p>"
        f"<p style='margin:16px 0;'><a href='{invite_link}' style='background:#2867A5;color:#ffffff;padding:10px 18px;text-decoration:none;border-radius:6px;display:inline-block;font-weight:600;'>Accept Invitation</a></p>"
        f"<p style='color:#263445;'>Verification OTP code: <strong style='font-size:18px;letter-spacing:3px;'>{otp_code}</strong></p>"
        f"<p style='color:#718096;font-size:13px;'>Valid for {expire_hours} hours. If unexpected, contact the store Owner.</p>"
        "</div>"
    )
    return send_email_message(
        settings,
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        purpose_label="EMPLOYEE_INVITATION",
    )
