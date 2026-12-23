from dataclasses import dataclass
from typing import Protocol

@dataclass(frozen=True)
class OutboundMessage:
    delivery_id: str
    sender_email: str
    sender_name: str
    recipient_email: str
    subject: str
    html_body: str
    text_body: str | None
    headers: dict[str, str]

@dataclass(frozen=True)
class SendResult:
    provider_message_id: str | None
    accepted: bool
    transient: bool = False
    error_code: str | None = None
    error_message: str | None = None

class SendingAdapter(Protocol):
    def send(self, message: OutboundMessage) -> SendResult: ...
    def verify_connection(self) -> tuple[bool, str]: ...
