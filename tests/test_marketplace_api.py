"""Marketplace entry point (Milestone 3)."""
import pytest
from sqlalchemy import func, select

from store.db import get_session
from store.models import Order, Product
from store.payments import FakePaymentProcessor

URL = "/api/marketplace/orders"


def _payload(**overrides):
    payload = {
        "external_order_id": "MKT-1001",
        "buyer": {"name": "Grace Hopper", "email": "grace@example.com"},
        "shipping": {"method": "express", "address": "Av. Vallarta 100, Guadalajara"},
        "items": [{"sku": "TEST-1", "quantity": 2}],
    }
    payload.update(overrides)
    return payload


def _order_count(app):
    with app.app_context():
        return get_session().scalar(select(func.count()).select_from(Order))


def _stock(app, sku):
    with app.app_context():
        return get_session().scalar(select(Product.stock_quantity).where(Product.sku == sku))


@pytest.fixture()
def no_card_charges(monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("marketplace orders must not call the payment processor")

    monkeypatch.setattr(FakePaymentProcessor, "charge", fail)


def test_creates_a_prepaid_marketplace_order(client, app, no_card_charges):
    response = client.post(URL, json=_payload())
    assert response.status_code == 201
    body = response.get_json()
    assert body["created"] is True
    assert body["external_order_id"] == "MKT-1001"
    assert body["total_cents"] == 20_000 + 19_900
    assert body["payment_reference"] == "prepaid_MKT-1001"
    with app.app_context():
        order = get_session().get(Order, body["order_id"])
        assert order.source == "marketplace"
        assert order.fulfillment_code == "express"
        assert order.shipping_address == "Av. Vallarta 100, Guadalajara"
        assert [(item.sku, item.quantity) for item in order.items] == [("TEST-1", 2)]
    assert _stock(app, "TEST-1") == 3


def test_repeated_request_returns_the_same_order(client, app, no_card_charges):
    first = client.post(URL, json=_payload())
    second = client.post(URL, json=_payload())
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.get_json()["created"] is False
    assert second.get_json()["order_id"] == first.get_json()["order_id"]
    assert _order_count(app) == 1
    assert _stock(app, "TEST-1") == 3


def test_pickup_order_needs_no_address(client, app, no_card_charges):
    response = client.post(URL, json=_payload(shipping={"method": "pickup"}))
    assert response.status_code == 201
    assert response.get_json()["shipping_cents"] == 0


def test_missing_shipping_method_defaults_to_standard(client, no_card_charges):
    response = client.post(URL, json=_payload(shipping={"address": "Av. Vallarta 100"}))
    assert response.status_code == 201
    assert response.get_json()["fulfillment"] == "standard"


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        (_payload(items=[{"sku": "NOPE-1", "quantity": 1}]), 422),
        (_payload(items=[{"sku": "TEST-2", "quantity": 3}]), 409),
        (_payload(shipping={"method": "drone", "address": "x"}), 400),
        (_payload(shipping={"method": "standard"}), 400),
        (_payload(buyer={"name": "Grace Hopper"}), 400),
        (_payload(external_order_id=""), 400),
        (_payload(items=[]), 400),
        (_payload(items=[{"sku": "TEST-1", "quantity": 0}]), 400),
        (_payload(items=[{"sku": "TEST-1", "quantity": "2"}]), 400),
        (_payload(buyer="Grace"), 400),
    ],
)
def test_rejected_requests_save_nothing(client, app, no_card_charges, payload, status):
    response = client.post(URL, json=payload)
    assert response.status_code == status
    assert "error" in response.get_json()
    assert _order_count(app) == 0
    assert _stock(app, "TEST-1") == 5
    assert _stock(app, "TEST-2") == 2


def test_non_json_body_is_rejected(client, app):
    response = client.post(URL, data="not json", content_type="text/plain")
    assert response.status_code == 400
    assert _order_count(app) == 0


def test_marketplace_order_appears_in_order_history(client):
    order_id = client.post(URL, json=_payload()).get_json()["order_id"]
    assert b"Marketplace MKT-1001" in client.get("/orders").data
    detail = client.get(f"/orders/{order_id}").data
    assert b"Marketplace order MKT-1001" in detail
    assert b"Express shipping" in detail


def test_storefront_checkout_still_charges_after_a_marketplace_order(client, app, first_product_id):
    client.post(URL, json=_payload())
    client.post(f"/cart/add/{first_product_id}")
    response = client.post("/checkout", data={
        "customer_name": "Ada Lovelace",
        "customer_email": "ada@example.com",
        "shipping_address": "123 Analytical Engine Way",
        "payment_token": "tok_success",
    }, follow_redirects=True)
    assert b"Order placed successfully" in response.data
    with app.app_context():
        storefront = get_session().scalar(select(Order).where(Order.source == "storefront"))
        assert storefront.payment_reference.startswith("pay_")
        assert storefront.external_order_id is None
    assert _stock(app, "TEST-1") == 2
