import json
import httpx
from app.core.security import decrypt_secret, encrypt_secret
from app.core.config import settings
from app.domain.sending import OutboundMessage, SendResult

class GmailAdapter:
    """Gmail API sender. Credentials are encrypted at rest in the account record."""
    def __init__(self, encrypted_credentials: str):
        self.credentials = json.loads(decrypt_secret(encrypted_credentials))

    def _access_token(self) -> str:
        token = self.credentials.get("access_token")
        refresh = self.credentials.get("refresh_token")
        if not refresh:
            raise RuntimeError("Gmail account has no refresh token; reconnect it")
        response = httpx.post("https://oauth2.googleapis.com/token", data={
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "refresh_token": refresh,
            "grant_type": "refresh_token",
        }, timeout=20)
        response.raise_for_status()
        data = response.json()
        self.credentials["access_token"] = data["access_token"]
        self.credentials["expires_in"] = data.get("expires_in")
        # The caller must persist updated encrypted credentials after refresh.
        return data["access_token"]

    def verify_connection(self) -> tuple[bool, str]:
        try:
            token = self._access_token()
            response = httpx.get("https://gmail.googleapis.com/gmail/v1/users/me/profile",
                                 headers={"Authorization": f"Bearer {token}"}, timeout=20)
            response.raise_for_status()
            return True, "Gmail API connection succeeded"
        except Exception as exc:
            return False, f"{type(exc).__name__}: {str(exc)[:200]}"

    def send(self, message: OutboundMessage) -> SendResult:
        import base64
        from email.message import EmailMessage
        from email.utils import formataddr
        mail = EmailMessage()
        mail["From"] = formataddr((message.sender_name, message.sender_email))
        mail["To"] = message.recipient_email
        mail["Subject"] = message.subject
        for key, value in message.headers.items():
            if key.lower() not in {"from", "to", "subject", "bcc"}:
                mail[key] = value
        mail.set_content(message.text_body or "This email requires an HTML-capable client.")
        if message.html_body:
            mail.add_alternative(message.html_body, subtype="html")
        try:
            token = self._access_token()
            raw = base64.urlsafe_b64encode(mail.as_bytes()).decode().rstrip("=")
            response = httpx.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={"Authorization": f"Bearer {token}"},
                json={"raw": raw}, timeout=30
            )
            response.raise_for_status()
            return SendResult(response.json().get("id"), True)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            return SendResult(None, False, status >= 500 or status == 429,
                              f"http_{status}", exc.response.text[:240])
        except Exception as exc:
            return SendResult(None, False, True, type(exc).__name__, str(exc)[:240])
