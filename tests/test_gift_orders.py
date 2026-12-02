"""End-to-end tests for gift orders (Milestone 4).

They go through HTTP like a real customer: cart -> checkout form -> order
confirmation -> history, plus the marketplace API to prove it did not change.
"""
from sqlalchemy import func, select

from store.db import get_session
from store.models import Order, Product
from store.payments import FakePaymentProcessor

CUSTOMER = {
    "customer_name": "Ada Lovelace",
    "customer_email": "ada@example.com",
    "shipping_address": "123 Analytical Engine Way",
    "fulfillment_option": "standard",
    "payment_token": "tok_success",
}
TOO_LONG = "Gift message must be 200 characters or fewer."


def _checkout(client, product_id, **form):
    client.post(f"/cart/add/{product_id}")
    return client.post("/checkout", data={**CUSTOMER, **form}, follow_redirects=True)


def _orders(app):
    with app.app_context():
        return get_session().scalars(select(Order)).all()


def _order_count(app):
    with app.app_context():
        return get_session().scalar(select(func.count()).select_from(Order))


def _stock(app, sku):
    with app.app_context():
        return get_session().scalar(select(Product.stock_quantity).where(Product.sku == sku))


# --- Storefront: gift order -------------------------------------------------

def test_checkout_form_offers_gift_checkbox_and_message(client, first_product_id):
    client.post(f"/cart/add/{first_product_id}")
    page = client.get("/checkout").get_data(as_text=True)
    assert 'name="is_gift"' in page
    assert 'name="gift_message"' in page


def test_gift_order_end_to_end(client, app, first_product_id):
    response = _checkout(client, first_product_id, is_gift="on", gift_message="  Happy birthday, Ana!  ")

    html = response.get_data(as_text=True)
    assert "Order #1" in html
    assert "Gift order" in html
    assert "Happy birthday, Ana!" in html

    [order] = _orders(app)
    assert order.is_gift is True
    assert order.gift_message == "Happy birthday, Ana!"  # spaces trimmed
    assert order.total_cents == 10_000 + 9_900  # gifts cost nothing extra
    assert _stock(app, "TEST-1") == 4

    history = client.get("/orders").get_data(as_text=True)
    assert "Gift order" in history
    assert "Happy birthday, Ana!" in history


def test_gift_order_without_message_is_allowed(client, app, first_product_id):
    response = _checkout(client, first_product_id, is_gift="on", gift_message="")
    assert "Gift order" in response.get_data(as_text=True)
    [order] = _orders(app)
    assert order.is_gift is True
    assert order.gift_message == ""


def test_gift_message_of_200_characters_is_accepted(client, app, first_product_id):
    _checkout(client, first_product_id, is_gift="on", gift_message="a" * 200)
    [order] = _orders(app)
    assert len(order.gift_message) == 200


def test_gift_message_over_200_characters_is_rejected_end_to_end(client, app, first_product_id, monkeypatch):
    charges = []
    real_charge = FakePaymentProcessor.charge
    monkeypatch.setattr(
        FakePaymentProcessor, "charge",
        lambda self, amount, token: charges.append(amount) or real_charge(self, amount, token),
    )

    response = _checkout(client, first_product_id, is_gift="on", gift_message="a" * 201)

    assert TOO_LONG in response.get_data(as_text=True)
    assert _order_count(app) == 0
    assert charges == []
    assert _stock(app, "TEST-1") == 5
    # the cart is kept so the customer can shorten the message and retry
    assert "First Product" in client.get("/cart").get_data(as_text=True)


def test_gift_message_is_shown_as_text_not_html(client, first_product_id):
    response = _checkout(client, first_product_id, is_gift="on", gift_message="<script>alert(1)</script>")
    html = response.get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_gift_works_with_store_pickup(client, app, first_product_id):
    _checkout(client, first_product_id, fulfillment_option="pickup", shipping_address="",
              is_gift="on", gift_message="For you")
    [order] = _orders(app)
    assert order.is_gift is True
    assert order.fulfillment_code == "pickup"
    assert order.total_cents == 10_000


# --- Storefront: regular order is unchanged ---------------------------------

def test_regular_order_end_to_end_is_unchanged(client, app, first_product_id):
    response = _checkout(client, first_product_id)  # no gift fields at all
    html = response.get_data(as_text=True)
    assert "Order #1" in html
    assert "Gift order" not in html

    [order] = _orders(app)
    assert order.is_gift is False
    assert order.gift_message == ""
    assert order.source == "storefront"
    assert order.total_cents == 10_000 + 9_900
    assert "Gift order" not in client.get("/orders").get_data(as_text=True)


def test_message_without_gift_checkbox_is_discarded(client, app, first_product_id):
    response = _checkout(client, first_product_id, gift_message="should be ignored " * 20)
    assert "Order #1" in response.get_data(as_text=True)  # even > 200 chars is not an error
    [order] = _orders(app)
    assert order.is_gift is False
    assert order.gift_message == ""


# --- Marketplace is unchanged -----------------------------------------------

def _marketplace_payload(**overrides):
    payload = {
        "external_order_id": "MKT-2001",
        "buyer": {"name": "Grace Hopper", "email": "grace@example.com"},
        "shipping": {"method": "standard", "address": "Av. Vallarta 100, Guadalajara"},
        "items": [{"sku": "TEST-1", "quantity": 1}],
    }
    payload.update(overrides)
    return payload


def test_marketplace_order_is_unchanged_and_never_a_gift(client, app):
    response = client.post("/api/marketplace/orders", json=_marketplace_payload())
    assert response.status_code == 201
    body = response.get_json()
    assert body["created"] is True
    assert body["payment_reference"] == "prepaid_MKT-2001"

    [order] = _orders(app)
    assert order.source == "marketplace"
    assert order.is_gift is False
    assert order.gift_message == ""


def test_marketplace_ignores_gift_fields_in_payload(client, app):
    payload = _marketplace_payload(is_gift=True, gift_message="x" * 500)
    response = client.post("/api/marketplace/orders", json=payload)
    assert response.status_code == 201
    [order] = _orders(app)
    assert order.is_gift is False
    assert order.gift_message == ""
