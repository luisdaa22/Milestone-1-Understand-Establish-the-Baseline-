"""End-to-end marketplace scenarios (Milestone 3).

Every test drives the app over HTTP (marketplace API and storefront pages) and
then checks what was actually stored: orders, items and stock.
"""
import pytest
from sqlalchemy import func, select

from store.db import get_session
from store.models import Order, Product
from store.payments import FakePaymentProcessor

URL = "/api/marketplace/orders"


def _payload(external_order_id="MKT-2001", items=None, method="standard", **overrides):
    data = {
        "external_order_id": external_order_id,
        "buyer": {"name": "Grace Hopper", "email": "grace@example.com"},
        "shipping": {"method": method, "address": "Av. Chapultepec 500, Guadalajara"},
        "items": items if items is not None else [{"sku": "TEST-1", "quantity": 1}],
    }
    data.update(overrides)
    return data


def _orders(app):
    with app.app_context():
        return get_session().scalars(select(Order).order_by(Order.id)).all()


def _order_count(app):
    with app.app_context():
        return get_session().scalar(select(func.count()).select_from(Order))


def _stock(app, sku):
    with app.app_context():
        return get_session().scalar(select(Product.stock_quantity).where(Product.sku == sku))


@pytest.fixture()
def processor_must_not_run(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("a marketplace order must never reach the card processor")

    monkeypatch.setattr(FakePaymentProcessor, "charge", fail)


# --- successful order ------------------------------------------------------

def test_marketplace_order_is_created_and_visible_in_the_store(client, app, processor_must_not_run):
    response = client.post(URL, json=_payload(items=[
        {"sku": "TEST-1", "quantity": 1},
        {"sku": "TEST-2", "quantity": 1},
    ]))

    assert response.status_code == 201
    body = response.get_json()
    assert body["created"] is True
    assert body["subtotal_cents"] == 10_000 + 25_000
    assert body["shipping_cents"] == 9_900
    assert body["total_cents"] == 10_000 + 25_000 + 9_900

    [order] = _orders(app)
    assert order.id == body["order_id"]
    assert order.source == "marketplace"
    assert order.external_order_id == "MKT-2001"
    assert order.customer_email == "grace@example.com"
    assert client.get(f"/orders/{order.id}").status_code == 200


# --- idempotency -----------------------------------------------------------

def test_repeated_request_never_duplicates_the_order(client, app, processor_must_not_run):
    responses = [client.post(URL, json=_payload()) for _ in range(3)]

    assert [r.status_code for r in responses] == [201, 200, 200]
    assert {r.get_json()["order_id"] for r in responses} == {responses[0].get_json()["order_id"]}
    assert _order_count(app) == 1
    assert _stock(app, "TEST-1") == 4  # decremented once, not three times


def test_resent_order_with_different_content_keeps_the_original(client, app, processor_must_not_run):
    client.post(URL, json=_payload(items=[{"sku": "TEST-1", "quantity": 1}]))
    resent = client.post(URL, json=_payload(items=[{"sku": "TEST-2", "quantity": 2}]))

    assert resent.status_code == 200
    assert resent.get_json()["items"] == [{"sku": "TEST-1", "quantity": 1}]
    assert _order_count(app) == 1
    assert _stock(app, "TEST-2") == 2


def test_different_marketplace_ids_create_different_orders(client, app, processor_must_not_run):
    first = client.post(URL, json=_payload("MKT-2001"))
    second = client.post(URL, json=_payload("MKT-2002"))

    assert first.status_code == second.status_code == 201
    assert first.get_json()["order_id"] != second.get_json()["order_id"]
    assert _order_count(app) == 2


# --- no charge -------------------------------------------------------------

def test_marketplace_order_is_never_charged(client, app, processor_must_not_run):
    response = client.post(URL, json=_payload("MKT-2001"))

    assert response.status_code == 201
    assert response.get_json()["payment_reference"] == "prepaid_MKT-2001"


def test_token_the_processor_would_decline_is_still_accepted(client, app, processor_must_not_run):
    # "tok_fail" is declined by the card processor; a prepaid order ignores it.
    response = client.post(URL, json=_payload("tok_fail"))

    assert response.status_code == 201
    assert _order_count(app) == 1


# --- unknown SKU -----------------------------------------------------------

def test_unknown_sku_is_rejected_and_nothing_is_saved(client, app, processor_must_not_run):
    response = client.post(URL, json=_payload(items=[
        {"sku": "TEST-1", "quantity": 1},
        {"sku": "NOPE-404", "quantity": 1},
    ]))

    assert response.status_code == 422
    assert response.get_json()["sku"] == "NOPE-404"
    assert _order_count(app) == 0
    assert _stock(app, "TEST-1") == 5  # the valid line was not taken either


def test_rejected_id_can_be_sent_again_once_corrected(client, app, processor_must_not_run):
    client.post(URL, json=_payload(items=[{"sku": "NOPE-404", "quantity": 1}]))
    retry = client.post(URL, json=_payload(items=[{"sku": "TEST-1", "quantity": 1}]))

    assert retry.status_code == 201
    assert _order_count(app) == 1


# --- out of stock ----------------------------------------------------------

def test_order_over_stock_is_rejected_and_nothing_is_saved(client, app, processor_must_not_run):
    response = client.post(URL, json=_payload(items=[{"sku": "TEST-2", "quantity": 3}]))

    assert response.status_code == 409
    assert response.get_json()["sku"] == "TEST-2"
    assert _order_count(app) == 0
    assert _stock(app, "TEST-2") == 2


def test_order_for_exactly_the_remaining_stock_is_accepted(client, app, processor_must_not_run):
    response = client.post(URL, json=_payload(items=[{"sku": "TEST-2", "quantity": 2}]))

    assert response.status_code == 201
    assert _stock(app, "TEST-2") == 0

    sold_out = client.post(URL, json=_payload("MKT-2002", items=[{"sku": "TEST-2", "quantity": 1}]))
    assert sold_out.status_code == 409


# --- inventory -------------------------------------------------------------

def test_marketplace_order_decrements_inventory_per_item(client, app, processor_must_not_run):
    client.post(URL, json=_payload(items=[
        {"sku": "TEST-1", "quantity": 2},
        {"sku": "TEST-2", "quantity": 1},
    ]))

    assert _stock(app, "TEST-1") == 3
    assert _stock(app, "TEST-2") == 1


def test_same_sku_on_two_lines_is_counted_together(client, app, processor_must_not_run):
    response = client.post(URL, json=_payload(items=[
        {"sku": "TEST-1", "quantity": 2},
        {"sku": "TEST-1", "quantity": 3},
    ]))

    assert response.status_code == 201
    assert _stock(app, "TEST-1") == 0


def test_marketplace_and_storefront_share_the_same_inventory(client, app, first_product_id, processor_must_not_run):
    client.post(URL, json=_payload(items=[{"sku": "TEST-1", "quantity": 5}]))

    client.post(f"/cart/add/{first_product_id}")
    response = client.post("/checkout", data={
        "customer_name": "Ada Lovelace",
        "customer_email": "ada@example.com",
        "shipping_address": "123 Analytical Engine Way",
        "payment_token": "tok_success",
    }, follow_redirects=True)

    assert b"Not enough stock" in response.data
    assert _order_count(app) == 1


# --- storefront unchanged --------------------------------------------------

def _checkout(client, product_id, token="tok_success"):
    client.post(f"/cart/add/{product_id}")
    return client.post("/checkout", data={
        "customer_name": "Ada Lovelace",
        "customer_email": "ada@example.com",
        "shipping_address": "123 Analytical Engine Way",
        "payment_token": token,
    }, follow_redirects=True)


def test_storefront_checkout_still_charges_the_card(client, app, first_product_id):
    client.post(URL, json=_payload())
    response = _checkout(client, first_product_id)

    assert b"Order placed successfully" in response.data
    storefront = _orders(app)[-1]
    assert storefront.source == "storefront"
    assert storefront.external_order_id is None
    assert storefront.payment_reference.startswith("pay_")


def test_storefront_still_declines_a_bad_card(client, app, first_product_id):
    response = _checkout(client, first_product_id, token="tok_fail")

    assert b"Payment was declined" in response.data
    assert _order_count(app) == 0
    assert _stock(app, "TEST-1") == 5
