from app.domain.sending import OutboundMessage, SendResult

def test_send_result_contract():
    result = SendResult(provider_message_id="provider-1", accepted=True)
    assert result.accepted
    assert result.provider_message_id == "provider-1"

def test_message_is_provider_neutral():
    message = OutboundMessage(
        delivery_id="delivery-1", sender_email="news@example.com",
        sender_name="Example", recipient_email="subscriber@example.net",
        subject="News", html_body="<p>Hello</p>", text_body="Hello", headers={}
    )
    assert message.recipient_email == "subscriber@example.net"
