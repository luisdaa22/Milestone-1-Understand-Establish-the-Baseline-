"""Marketplace entry point (Milestone 3).

Translates the marketplace JSON payload into an ``OrderRequest`` and uses the
same ``OrderService`` as the storefront. Marketplace orders are already paid,
so they go through ``MarketplacePrepaid`` and never reach the card processor.
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from ..db import get_session
from ..fulfillment import DEFAULT_OPTION
from ..ordering import (
    EmptyOrder,
    InsufficientStock,
    InvalidFulfillment,
    MissingCustomerData,
    OrderLine,
    OrderRequest,
    OrderService,
    UnknownProduct,
)
from ..payments import MarketplacePrepaid

bp = Blueprint("marketplace", __name__, url_prefix="/api/marketplace")
SOURCE = "marketplace"


class InvalidPayload(Exception):
    pass


def _text(container: dict, key: str) -> str:
    value = container.get(key, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidPayload(f"'{key}' must be a string")
    return value


def _section(payload: dict, key: str) -> dict:
    value = payload.get(key) or {}
    if not isinstance(value, dict):
        raise InvalidPayload(f"'{key}' must be an object")
    return value


def _lines(payload: dict) -> tuple[OrderLine, ...]:
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise InvalidPayload("'items' must be a non-empty list")
    lines = []
    for item in items:
        if not isinstance(item, dict):
            raise InvalidPayload("each item must be an object")
        sku = item.get("sku")
        quantity = item.get("quantity")
        if not isinstance(sku, str) or not sku.strip():
            raise InvalidPayload("each item needs a 'sku'")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise InvalidPayload("each item needs a positive integer 'quantity'")
        lines.append(OrderLine(sku.strip(), quantity))
    return tuple(lines)


def _order_request(payload) -> OrderRequest:
    if not isinstance(payload, dict):
        raise InvalidPayload("request body must be a JSON object")
    external_order_id = _text(payload, "external_order_id").strip()
    if not external_order_id:
        raise InvalidPayload("'external_order_id' is required")
    buyer = _section(payload, "buyer")
    shipping = _section(payload, "shipping")
    return OrderRequest(
        customer_name=_text(buyer, "name"),
        customer_email=_text(buyer, "email"),
        shipping_address=_text(shipping, "address"),
        fulfillment_code=_text(shipping, "method") or DEFAULT_OPTION,
        lines=_lines(payload),
        payment_token=external_order_id,
        source=SOURCE,
        external_order_id=external_order_id,
    )


def _error(status: int, message: str, **extra):
    return jsonify({"error": message, **extra}), status


def _order_json(order, created: bool) -> dict:
    return {
        "order_id": order.id,
        "external_order_id": order.external_order_id,
        "created": created,
        "status": order.status,
        "fulfillment": order.fulfillment_code,
        "subtotal_cents": order.subtotal_cents,
        "shipping_cents": order.shipping_cents,
        "total_cents": order.total_cents,
        "payment_reference": order.payment_reference,
        "items": [{"sku": item.sku, "quantity": item.quantity} for item in order.items],
    }


@bp.post("/orders")
def create_order():
    try:
        order_request = _order_request(request.get_json(silent=True))
    except InvalidPayload as error:
        return _error(400, str(error))

    try:
        result = OrderService(get_session(), MarketplacePrepaid()).place(order_request)
    except EmptyOrder:
        return _error(400, "order has no items")
    except InvalidFulfillment:
        return _error(400, "unknown shipping method")
    except MissingCustomerData:
        return _error(400, "buyer name, email and (for shipping methods) address are required")
    except UnknownProduct as error:
        return _error(422, "unknown sku", sku=error.sku)
    except InsufficientStock as error:
        return _error(409, "not enough stock", sku=error.sku)

    return jsonify(_order_json(result.order, result.created)), 201 if result.created else 200
