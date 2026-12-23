import json
import smtplib
import ssl
from app.core.security import decrypt_secret
from app.domain.sending import OutboundMessage, SendResult

class SMTPAdapter:
    def __init__(self, config: dict, encrypted_credentials: str):
        self.config = config
        self.credentials = json.loads(decrypt_secret(encrypted_credentials))

    def _connect(self):
        host, port = self.config["host"], int(self.config["port"])
        security = self.config.get("security", "starttls")
        context = ssl.create_default_context()
        if security == "ssl":
            client = smtplib.SMTP_SSL(host, port, timeout=20, context=context)
        else:
            client = smtplib.SMTP(host, port, timeout=20)
            client.ehlo()
            if security == "starttls":
                client.starttls(context=context)
                client.ehlo()
        username = self.config.get("username")
        if username:
            client.login(username, self.credentials["password"])
        return client

    def verify_connection(self) -> tuple[bool, str]:
        try:
            with self._connect():
                return True, "SMTP connection and authentication succeeded"
        except (OSError, smtplib.SMTPException) as exc:
            return False, f"{type(exc).__name__}: {str(exc)[:240]}"

    def send(self, message: OutboundMessage) -> SendResult:
        from email.message import EmailMessage
        from email.utils import formataddr
        from html import unescape
        import re
        mail = EmailMessage()
        mail["From"] = formataddr((message.sender_name, message.sender_email))
        mail["To"] = message.recipient_email
        mail["Subject"] = message.subject
        for key, value in message.headers.items():
            if key.lower() not in {"from", "to", "subject", "bcc"}:
                mail[key] = value
        plain = message.text_body or re.sub(r"<[^>]+>", " ", message.html_body)
        mail.set_content(unescape(plain))
        if message.html_body:
            mail.add_alternative(message.html_body, subtype="html")
        try:
            with self._connect() as client:
                refused = client.send_message(mail)
            if refused:
                return SendResult(None, False, False, "recipient_refused", str(refused))
            return SendResult(None, True)
        except (OSError, smtplib.SMTPException) as exc:
            return SendResult(None, False, isinstance(exc, (smtplib.SMTPServerDisconnected, TimeoutError)),
                              type(exc).__name__, str(exc)[:240])
