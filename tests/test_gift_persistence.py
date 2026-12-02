"""Gift orders — persistence only: the new Order columns and their defaults."""
from sqlalchemy import inspect, select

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
        assert "is_gift" in columns
        assert columns["gift_message"]["type"].length == 200


def test_new_order_is_a_regular_order_by_default(app):
    with app.app_context():
        db = get_session()
        db.add(_order())
        db.commit()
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
