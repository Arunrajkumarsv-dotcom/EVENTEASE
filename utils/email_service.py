"""Real email delivery service for EventEase OTP verification.

Supports configurable SMTP (STARTTLS/SSL) and HTTP email APIs (Resend, SendGrid).
Never simulates successful delivery when provider configuration is missing or fails.
"""

from email.message import EmailMessage
import html
import json
import smtplib
import ssl
import urllib.error
import urllib.request

import certifi
from flask import current_app, has_app_context

from config import Config


def _cfg(key: str, default=""):
    if has_app_context() and key in current_app.config:
        return current_app.config[key]
    return getattr(Config, key, default)


def build_otp_email_html(otp_code: str, purpose: str, recipient_name: str = "Student") -> str:
    """Render the dark-and-lime EventEase HTML OTP verification email."""
    safe_name = html.escape(recipient_name or "Student")
    safe_otp = html.escape(otp_code)
    action_text = (
        "complete your new student registration"
        if purpose == "registration"
        else "sign in to your EventEase student account"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>Your EventEase Verification Code</title>
</head>
<body style="margin:0;padding:0;background-color:#080808;color:#F4F2EA;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#080808;padding:32px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;background-color:#111111;border:1px solid #292929;">
          <tr>
            <td style="padding:28px 32px;border-bottom:1px solid #292929;">
              <table role="presentation" cellspacing="0" cellpadding="0">
                <tr>
                  <td style="width:14px;height:14px;background-color:#C7FF36;"></td>
                  <td style="padding-left:10px;font-size:18px;font-weight:700;letter-spacing:0.04em;color:#F4F2EA;">EventEase</td>
                </tr>
              </table>
            </td>
          </tr>
          <tr>
            <td style="padding:32px;">
              <p style="margin:0 0 8px 0;font-size:11px;font-weight:700;letter-spacing:0.14em;text-transform:uppercase;color:#C7FF36;">
                Security Verification
              </p>
              <h1 style="margin:0 0 16px 0;font-size:24px;line-height:1.25;font-weight:700;color:#F4F2EA;">
                Your EventEase Verification Code
              </h1>
              <p style="margin:0 0 24px 0;font-size:15px;line-height:1.6;color:#A1A1A1;">
                Hi {safe_name}, enter the 6-digit verification code below to {action_text}:
              </p>
              <div style="background-color:#080808;border:1px solid #C7FF36;padding:22px 24px;text-align:center;margin:0 0 24px 0;">
                <span style="font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;font-size:34px;font-weight:700;letter-spacing:0.32em;color:#C7FF36;">
                  {safe_otp}
                </span>
              </div>
              <p style="margin:0 0 14px 0;font-size:14px;line-height:1.6;color:#F4F2EA;">
                <strong>Expires in 5 minutes.</strong> This code can only be used once.
              </p>
              <div style="background-color:#080808;border-left:3px solid #FF4D4D;padding:12px 16px;margin:20px 0 0 0;">
                <p style="margin:0;font-size:13px;line-height:1.5;color:#A1A1A1;">
                  <strong style="color:#F4F2EA;">Security Warning:</strong> Never share this verification code with anyone. EventEase organizers and staff will never ask you for your OTP.
                </p>
              </div>
            </td>
          </tr>
          <tr>
            <td style="padding:20px 32px;border-top:1px solid #292929;font-size:12px;color:#A1A1A1;">
              EventEase &mdash; Your Campus. Your Moment.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def build_otp_email_text(otp_code: str, purpose: str, recipient_name: str = "Student") -> str:
    """Plain-text fallback for email clients."""
    action_text = (
        "complete your student registration"
        if purpose == "registration"
        else "sign in to your EventEase account"
    )
    return (
        f"EventEase - Your Verification Code\n\n"
        f"Hi {recipient_name or 'Student'},\n\n"
        f"Use this 6-digit code to {action_text}:\n\n"
        f"    {otp_code}\n\n"
        f"This code expires in 5 minutes and can only be used once.\n"
        f"SECURITY WARNING: Never share this code with anyone.\n"
    )


def _send_via_smtp(to_email: str, subject: str, text_body: str, html_body: str) -> tuple[bool, str]:
    host = _cfg("SMTP_HOST", "")
    port = int(_cfg("SMTP_PORT", 587) or 587)
    username = _cfg("SMTP_USERNAME", "")
    password = _cfg("SMTP_PASSWORD", "")
    email_from = _cfg("EMAIL_FROM", "") or username

    if not host or not username or not password or not email_from:
        return False, "SMTP email provider is not fully configured. Set SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, and EMAIL_FROM."

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = email_from
    msg["To"] = to_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    ssl_context = ssl.create_default_context(cafile=certifi.where())

    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=12, context=ssl_context) as server:
                server.login(username, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=12) as server:
                server.ehlo()
                server.starttls(context=ssl_context)
                server.ehlo()
                server.login(username, password)
                server.send_message(msg)
        return True, "Verification code sent to your email."
    except (smtplib.SMTPException, OSError, TimeoutError) as exc:
        return False, f"Failed to send verification email via SMTP: {type(exc).__name__}"


def _send_via_resend(to_email: str, subject: str, text_body: str, html_body: str) -> tuple[bool, str]:
    api_key = _cfg("EMAIL_API_KEY", "")
    email_from = _cfg("EMAIL_FROM", "")
    if not api_key or not email_from:
        return False, "Resend email provider requires EMAIL_API_KEY and EMAIL_FROM."

    payload = json.dumps({
        "from": email_from,
        "to": [to_email],
        "subject": subject,
        "html": html_body,
        "text": text_body,
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "EventEase/1.0",
        },
        method="POST",
    )
    ssl_context = ssl.create_default_context(cafile=certifi.where())
    try:
        with urllib.request.urlopen(req, timeout=12, context=ssl_context) as resp:
            if 200 <= resp.status < 300:
                return True, "Verification code sent to your email."
            return False, f"Email API returned HTTP {resp.status}."
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            body_text = exc.read().decode("utf-8", errors="ignore")
            parsed = json.loads(body_text)
            detail = str(parsed.get("message") or parsed.get("name") or "").strip()
        except Exception:
            detail = ""
        suffix = f" ({detail[:140]})" if detail else ""
        return False, f"Failed to deliver verification email via Resend: HTTP {exc.code}{suffix}"
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return False, f"Failed to deliver verification email via Resend: {type(exc).__name__}"


def _send_via_sendgrid(to_email: str, subject: str, text_body: str, html_body: str) -> tuple[bool, str]:
    api_key = _cfg("EMAIL_API_KEY", "")
    email_from = _cfg("EMAIL_FROM", "")
    if not api_key or not email_from:
        return False, "SendGrid email provider requires EMAIL_API_KEY and EMAIL_FROM."

    payload = json.dumps({
        "personalizations": [{"to": [{"email": to_email}]}],
        "from": {"email": email_from},
        "subject": subject,
        "content": [
            {"type": "text/plain", "value": text_body},
            {"type": "text/html", "value": html_body},
        ],
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://api.sendgrid.com/v3/mail/send",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    ssl_context = ssl.create_default_context(cafile=certifi.where())
    try:
        with urllib.request.urlopen(req, timeout=12, context=ssl_context) as resp:
            if 200 <= resp.status < 300:
                return True, "Verification code sent to your email."
            return False, f"SendGrid API returned HTTP {resp.status}."
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, TimeoutError) as exc:
        return False, f"Failed to deliver verification email via SendGrid: {type(exc).__name__}"


def send_otp_email(to_email: str, otp_code: str, purpose: str, recipient_name: str = "Student") -> tuple[bool, str]:
    """Send the 6-digit OTP using the configured email provider."""
    subject = "Your EventEase Verification Code"
    html_body = build_otp_email_html(otp_code, purpose, recipient_name=recipient_name)
    text_body = build_otp_email_text(otp_code, purpose, recipient_name=recipient_name)

    # Allow explicit test transport injection ONLY during automated unit tests
    if has_app_context() and current_app.config.get("TESTING") and callable(current_app.config.get("EMAIL_SENDER")):
        return current_app.config["EMAIL_SENDER"](to_email, subject, otp_code, purpose, text_body, html_body)

    provider = (_cfg("EMAIL_PROVIDER", "") or "").strip().lower()
    if not provider:
        if _cfg("SMTP_HOST", ""):
            provider = "smtp"
        elif _cfg("EMAIL_API_KEY", ""):
            provider = "resend"

    if provider == "smtp":
        return _send_via_smtp(to_email, subject, text_body, html_body)
    if provider == "resend":
        return _send_via_resend(to_email, subject, text_body, html_body)
    if provider == "sendgrid":
        return _send_via_sendgrid(to_email, subject, text_body, html_body)

    return False, (
        "Email delivery provider is not configured. Set EMAIL_PROVIDER (smtp, resend, or sendgrid) "
        "and its credentials in .env or Vercel Environment Variables."
    )
