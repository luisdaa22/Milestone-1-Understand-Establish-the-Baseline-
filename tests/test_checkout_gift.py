"""Gift fields in the storefront checkout form and route (same-day change request)."""
from sqlalchemy import func, select

from store.db import get_session
from store.models import Order, Product
from store.payments import FakePaymentProcessor

CUSTOMER = {
    "customer_name": "Ada Lovelace",
    "customer_email": "ada@example.com",
    "shipping_address": "123 Analytical Engine Way",
    "payment_token": "tok_success",
}


def _checkout(client, product_id, **form):
    client.post(f"/cart/add/{product_id}")
    return client.post("/checkout", data={**CUSTOMER, **form}, follow_redirects=True)


def _only_order(app):
    with app.app_context():
        return get_session().scalar(select(Order))


def _order_count(app):
    with app.app_context():
        return get_session().scalar(select(func.count()).select_from(Order))


def test_form_offers_an_unchecked_gift_box_and_a_limited_message(client, first_product_id):
    client.post(f"/cart/add/{first_product_id}")
    page = client.get("/checkout").data
    assert b'name="is_gift"' in page
    assert b'name="is_gift" value="yes" checked' not in page
    assert b'name="gift_message"' in page
    assert b'maxlength="200"' in page


def test_checked_box_saves_a_gift_order_with_its_message(client, app, first_product_id):
    response = _checkout(client, first_product_id, is_gift="yes", gift_message="  Happy birthday, Ana!  ")
    assert b"Order placed successfully" in response.data
    order = _only_order(app)
    assert order.is_gift is True
    assert order.gift_message == "Happy birthday, Ana!"


def test_gift_without_message_is_allowed(client, app, first_product_id):
    _checkout(client, first_product_id, is_gift="yes")
    order = _only_order(app)
    assert order.is_gift is True
    assert order.gift_message == ""


def test_message_without_checked_box_is_discarded(client, app, first_product_id):
    _checkout(client, first_product_id, gift_message="Not a gift")
    order = _only_order(app)
    assert order.is_gift is False
    assert order.gift_message == ""


def test_message_of_200_characters_is_accepted(client, app, first_product_id):
    _checkout(client, first_product_id, is_gift="yes", gift_message="x" * 200)
    assert len(_only_order(app).gift_message) == 200


def test_message_over_200_characters_shows_a_warning_and_saves_nothing(client, app, first_product_id, monkeypatch):
    calls = []
    real_charge = FakePaymentProcessor.charge

    def spy(self, amount_cents, token):
        calls.append(amount_cents)
        return real_charge(self, amount_cents, token)

    monkeypatch.setattr(FakePaymentProcessor, "charge", spy)
    response = _checkout(client, first_product_id, is_gift="yes", gift_message="x" * 201)
    assert b"Gift message must be 200 characters or fewer." in response.data
    assert b"Complete your order" in response.data
    assert calls == []
    assert _order_count(app) == 0
    with app.app_context():
        assert get_session().get(Product, first_product_id).stock_quantity == 5


def test_long_message_without_checked_box_is_ignored_not_rejected(client, app, first_product_id):
    response = _checkout(client, first_product_id, gift_message="x" * 500)
    assert b"Order placed successfully" in response.data
    assert _only_order(app).gift_message == ""


def test_gift_works_with_store_pickup(client, app, first_product_id):
    _checkout(client, first_product_id, fulfillment_option="pickup", shipping_address="", is_gift="yes", gift_message="For you")
    order = _only_order(app)
    assert order.fulfillment_code == "pickup"
    assert order.is_gift is True
    assert order.gift_message == "For you"
