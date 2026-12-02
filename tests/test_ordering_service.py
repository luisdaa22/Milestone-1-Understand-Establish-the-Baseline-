"""OrderService used directly, without HTTP (Milestone 3)."""
import ast
import pathlib

import pytest
from sqlalchemy import func, select

import store.ordering
from store.db import get_session
from store.models import Order, Product
from store.ordering import (
    EmptyOrder,
    GiftMessageTooLong,
    InsufficientStock,
    InvalidFulfillment,
    MissingCustomerData,
    OrderLine,
    OrderRequest,
    OrderService,
    UnknownProduct,
)
from store.payments import FakePaymentProcessor, PaymentDeclined


class SpyPayment:
    def __init__(self):
        self.calls = []

    def charge(self, amount_cents, token):
        self.calls.append((amount_cents, token))
        return f"spy_{len(self.calls)}"


def _request(**overrides):
    values = {
        "customer_name": "Ada Lovelace",
        "customer_email": "ada@example.com",
        "shipping_address": "123 Analytical Engine Way",
        "fulfillment_code": "standard",
        "lines": (OrderLine("TEST-1", 2),),
        "payment_token": "tok_success",
    }
    values.update(overrides)
    return OrderRequest(**values)


@pytest.fixture()
def db(app):
    with app.app_context():
        yield get_session()


def _order_count(db):
    return db.scalar(select(func.count()).select_from(Order))


def _stock(db, sku):
    return db.scalar(select(Product.stock_quantity).where(Product.sku == sku))


def test_places_order_with_items_stock_and_payment_reference(db):
    payment = SpyPayment()
    result = OrderService(db, payment).place(_request())
    assert result.created
    order = result.order
    assert order.source == "storefront"
    assert order.external_order_id is None
    assert order.subtotal_cents == 20_000
    assert order.total_cents == 29_900
    assert order.payment_reference == "spy_1"
    assert [(item.sku, item.quantity, item.unit_price_cents) for item in order.items] == [("TEST-1", 2, 10_000)]
    assert payment.calls == [(29_900, "tok_success")]
    assert _stock(db, "TEST-1") == 3


def test_repeated_skus_are_merged_into_one_line(db):
    request = _request(lines=(OrderLine("TEST-1", 1), OrderLine("TEST-1", 2)))
    order = OrderService(db, SpyPayment()).place(request).order
    assert [(item.sku, item.quantity) for item in order.items] == [("TEST-1", 3)]


def test_same_external_order_is_created_once(db):
    payment = SpyPayment()
    service = OrderService(db, payment)
    request = _request(source="marketplace", external_order_id="MKT-1", payment_token="MKT-1")
    first = service.place(request)
    second = service.place(request)
    assert first.created and not second.created
    assert second.order.id == first.order.id
    assert len(payment.calls) == 1
    assert _order_count(db) == 1
    assert _stock(db, "TEST-1") == 3


def test_same_external_id_from_another_source_is_a_different_order(db):
    service = OrderService(db, SpyPayment())
    service.place(_request(source="marketplace", external_order_id="X-1"))
    other = service.place(_request(source="other_market", external_order_id="X-1"))
    assert other.created
    assert _order_count(db) == 2


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"lines": ()}, EmptyOrder),
        ({"lines": (OrderLine("TEST-1", 0),)}, EmptyOrder),
        ({"fulfillment_code": "drone"}, InvalidFulfillment),
        ({"customer_email": "  "}, MissingCustomerData),
        ({"shipping_address": ""}, MissingCustomerData),
        ({"payment_token": ""}, MissingCustomerData),
        ({"lines": (OrderLine("NOPE-1", 1),)}, UnknownProduct),
        ({"lines": (OrderLine("TEST-2", 3),)}, InsufficientStock),
    ],
)
def test_invalid_requests_save_nothing_and_charge_nothing(db, overrides, error):
    payment = SpyPayment()
    with pytest.raises(error):
        OrderService(db, payment).place(_request(**overrides))
    assert payment.calls == []
    assert _order_count(db) == 0
    assert _stock(db, "TEST-1") == 5
    assert _stock(db, "TEST-2") == 2


def test_inactive_product_is_unknown(db):
    db.scalar(select(Product).where(Product.sku == "TEST-1")).active = 0
    db.commit()
    with pytest.raises(UnknownProduct):
        OrderService(db, SpyPayment()).place(_request())


def test_pickup_ignores_the_address(db):
    order = OrderService(db, SpyPayment()).place(_request(fulfillment_code="pickup")).order
    assert order.shipping_address == ""
    assert order.shipping_cents == 0


def test_declined_payment_saves_nothing(db):
    with pytest.raises(PaymentDeclined):
        OrderService(db, FakePaymentProcessor()).place(_request(payment_token="tok_fail"))
    assert _order_count(db) == 0
    assert _stock(db, "TEST-1") == 5


def test_ordering_module_does_not_depend_on_flask():
    tree = ast.parse(pathlib.Path(store.ordering.__file__).read_text())
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert "flask" not in imported


def test_accepts_and_saves_gift_message_at_limit_after_trimming(db):
    message = "a" * 200
    request = _request(is_gift=True, gift_message=f"  {message}  ")
    order = OrderService(db, SpyPayment()).place(request).order
    db.refresh(order)
    assert order.is_gift is True
    assert order.gift_message == message


def test_rejects_gift_message_over_limit_before_charging(db):
    payment = SpyPayment()
    request = _request(is_gift=True, gift_message="a" * 201)
    with pytest.raises(GiftMessageTooLong):
        OrderService(db, payment).place(request)
    assert payment.calls == []
    assert _order_count(db) == 0
    assert _stock(db, "TEST-1") == 5


def test_regular_order_discards_gift_message_even_if_over_limit(db):
    order = OrderService(db, SpyPayment()).place(
        _request(gift_message="a" * 201)
    ).order
    db.refresh(order)
    assert order.is_gift is False
    assert order.gift_message == ""


def test_accepts_checkbox_gift_value(db):
    order = OrderService(db, SpyPayment()).place(
        _request(is_gift="on", gift_message="hi")
    ).order
    db.refresh(order)
    assert order.is_gift is True
    assert order.gift_message == "hi"
