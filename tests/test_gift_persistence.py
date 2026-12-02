"""Gift orders — persistence only: the new Order columns and their defaults.

The 200-character message limit is not tested here: SQLite does not enforce
String(200), so the limit belongs to OrderService (P2).
"""
import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from store.db import get_session
from store.models import Order


def _order(**overrides):
    data = dict(
        customer_name="Ada Lovelace",
        customer_email="ada@example.com",
        shipping_address="123 Analytical Engine Way",
        subtotal_cents=10_000,
        shipping_cents=9_900,
        total_cents=19_900,
        payment_reference="pay_test",
    )
    data.update(overrides)
    return Order(**data)


def test_orders_table_has_gift_columns(app):
    with app.app_context():
        columns = {c["name"]: c for c in inspect(get_session().get_bind()).get_columns("orders")}
        assert columns["is_gift"]["nullable"] is False
        assert columns["gift_message"]["nullable"] is False


def test_new_order_is_a_regular_order_by_default(app):
    with app.app_context():
        db = get_session()
        db.add(_order())
        db.commit()
        db.expire_all()  # read back from the database, not the session cache
        order = db.scalar(select(Order))
        assert order.is_gift is False
        assert order.gift_message == ""


def test_gift_flag_and_message_are_persisted(app):
    with app.app_context():
        db = get_session()
        db.add(_order(is_gift=True, gift_message="Happy birthday!"))
        db.commit()
        db.expire_all()  # read back from the database, not the session cache
        order = db.scalar(select(Order))
        assert order.is_gift is True
        assert order.gift_message == "Happy birthday!"


def test_raw_insert_without_gift_columns_gets_database_defaults(app):
    with app.app_context():
        db = get_session()
        db.execute(text(
            "INSERT INTO orders (source, customer_name, customer_email, shipping_address, fulfillment_code,"
            " subtotal_cents, shipping_cents, total_cents, payment_reference, status, created_at)"
            " VALUES ('storefront', 'Ada', 'ada@example.com', '', 'pickup', 100, 0, 100, 'pay_raw',"
            " 'confirmed', CURRENT_TIMESTAMP)"
        ))
        db.commit()
        is_gift, gift_message = db.execute(text("SELECT is_gift, gift_message FROM orders")).one()
        assert (is_gift, gift_message) == (0, "")


def test_message_on_a_non_gift_order_is_rejected(app):
    with app.app_context():
        db = get_session()
        db.add(_order(is_gift=False, gift_message="Hi"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_checkout_orders_are_still_regular_orders(client, app, first_product_id):
    client.post(f"/cart/add/{first_product_id}")
    client.post("/checkout", data={
        "customer_name": "Ada Lovelace",
        "customer_email": "ada@example.com",
        "shipping_address": "123 Analytical Engine Way",
        "payment_token": "tok_success",
    })
    with app.app_context():
        order = get_session().scalar(select(Order))
        assert order.is_gift is False
        assert order.gift_message == ""
