"""Order origin (source + external_order_id) for the marketplace integration.

Persistence only: the new columns, their defaults and the uniqueness rule.
"""
import pytest
from sqlalchemy import func, inspect, select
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


def _count(db):
    return db.scalar(select(func.count()).select_from(Order))


def test_orders_table_has_source_and_external_order_id(app):
    with app.app_context():
        columns = {c["name"]: c for c in inspect(get_session().get_bind()).get_columns("orders")}
        assert "source" in columns
        assert columns["external_order_id"]["nullable"] is True


def test_new_order_defaults_to_storefront_without_external_id(app):
    with app.app_context():
        db = get_session()
        db.add(_order())
        db.commit()
        order = db.scalar(select(Order))
        assert order.source == "storefront"
        assert order.external_order_id is None


def test_checkout_orders_are_storefront_orders(client, app, first_product_id):
    client.post(f"/cart/add/{first_product_id}")
    client.post(
        "/checkout",
        data={
            "customer_name": "Ada Lovelace",
            "customer_email": "ada@example.com",
            "shipping_address": "123 Analytical Engine Way",
            "payment_token": "tok_success",
        },
    )
    with app.app_context():
        order = get_session().scalar(select(Order))
        assert order.source == "storefront"
        assert order.external_order_id is None


def test_storefront_orders_without_external_id_do_not_collide(app):
    with app.app_context():
        db = get_session()
        db.add_all([_order(), _order(), _order()])
        db.commit()
        assert _count(db) == 3


def test_same_marketplace_id_twice_is_rejected(app):
    with app.app_context():
        db = get_session()
        db.add(_order(source="marketplace", external_order_id="MKT-1001"))
        db.commit()

        db.add(_order(source="marketplace", external_order_id="MKT-1001"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        assert _count(db) == 1


def test_same_external_id_from_different_sources_is_allowed(app):
    with app.app_context():
        db = get_session()
        db.add_all([
            _order(source="marketplace", external_order_id="A-1"),
            _order(source="other_marketplace", external_order_id="A-1"),
        ])
        db.commit()
        assert _count(db) == 2
