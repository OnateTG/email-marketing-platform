import json
import smtplib
import ssl
from email.utils import parseaddr
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.security import encrypt_secret
from app.models.entities import SendingAccount, AccountType, AccountStatus

def normalize_email(value: str) -> str:
    _, address = parseaddr(value.strip())
    address = address.lower()
    if not address or "@" not in address:
        raise ValueError("Enter a valid email address")
    return address

def verify_smtp(host: str, port: int, security: str, username: str, password: str) -> tuple[bool, str]:
    if security not in {"ssl", "starttls", "none"}:
        return False, "Security must be SSL, STARTTLS, or none"
    if security == "none" and username:
        return False, "Authentication over an unencrypted SMTP connection is blocked"
    if not host.strip() or not (1 <= port <= 65535):
        return False, "A valid SMTP host and port are required"
    try:
        context = ssl.create_default_context()
        if security == "ssl":
            client = smtplib.SMTP_SSL(host, port, timeout=12, context=context)
        else:
            client = smtplib.SMTP(host, port, timeout=12)
        with client:
            client.ehlo()
            if security == "starttls":
                client.starttls(context=context)
                client.ehlo()
            if username:
                client.login(username, password)
        return True, "SMTP connection and authentication succeeded"
    except (OSError, smtplib.SMTPException) as exc:
        return False, f"{type(exc).__name__}: {str(exc)[:240]}"

def create_smtp_account(db: Session, payload: dict) -> SendingAccount:
    email = normalize_email(payload["email"])
    if db.scalar(select(SendingAccount).where(SendingAccount.email == email)):
        raise ValueError("A sending account with this email already exists")
    config = {
        "host": payload["host"], "port": payload["port"],
        "security": payload["security"], "username": (payload.get("username") or "").strip(),
    }
    credentials = json.dumps({"password": payload["password"]})
    account = SendingAccount(
        account_type=AccountType.SMTP, email=email,
        display_name=payload.get("display_name", ""), status=AccountStatus.CONNECTED,
        config=config, encrypted_credentials=encrypt_secret(credentials),
        daily_limit=payload.get("daily_limit"), hourly_limit=payload.get("hourly_limit"),
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    return account
