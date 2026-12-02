
import pytest

from store.db import get_session
from store.models import Order


@pytest.mark.parametrize("is_gift, message", [
    (True, "Happy birthday!"),
    (True, ""),
    (False, ""),
    (True, "<script>alert(1)</script>"),
])
def test_gift_presentation(app, client, is_gift, message):
    with app.app_context():
        db = get_session()

        order = Order(
            customer_name="Test Customer",
            customer_email="test@example.com",
            shipping_address="Test Address",
            fulfillment_code="standard",
            subtotal_cents=10000,
            shipping_cents=0,
            total_cents=10000,
            payment_reference="test-payment",
            is_gift=is_gift,
            gift_message=message,
        )

        db.add(order)
        db.commit()
        order_id = order.id

    for url in ["/orders", f"/orders/{order_id}"]:
        response = client.get(url)
        assert response.status_code == 200

        html = response.get_data(as_text=True)

        if is_gift:
            assert "Gift order" in html
        else:
            assert "Gift order" not in html

        if message == "<script>alert(1)</script>":
            assert message not in html
            assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        elif message:
            assert message in html
        else:
            assert "Gift message:" not in html
