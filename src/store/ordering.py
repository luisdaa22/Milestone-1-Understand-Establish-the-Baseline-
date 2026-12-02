"""Core ordering behaviour shared by every entry point (Milestone 3).

The storefront checkout and the marketplace API both turn their input into an
``OrderRequest`` and call ``OrderService.place``. This module knows nothing
about Flask, forms, sessions or HTTP; entry points translate the errors below
into their own responses.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .fulfillment import get_option
from .models import Order, OrderItem, Product

STOREFRONT = "storefront"
GIFT_MESSAGE_MAX = 200


class OrderError(Exception):
    """Base class for reasons an order cannot be placed."""


class EmptyOrder(OrderError):
    pass


class GiftMessageTooLong(OrderError):
    """A gift message exceeds the 200-character limit."""


class InvalidFulfillment(OrderError):
    pass


class MissingCustomerData(OrderError):
    pass


class UnknownProduct(OrderError):
    def __init__(self, sku: str):
        super().__init__(f"Unknown product: {sku}")
        self.sku = sku


class InsufficientStock(OrderError):
    def __init__(self, product: Product):
        super().__init__(f"Not enough stock for {product.name}")
        self.product_name = product.name
        self.sku = product.sku


@dataclass(frozen=True)
class OrderLine:
    sku: str
    quantity: int


@dataclass(frozen=True)
class OrderRequest:
    customer_name: str
    customer_email: str
    shipping_address: str
    fulfillment_code: str
    lines: tuple[OrderLine, ...]
    payment_token: str
    source: str = STOREFRONT
    external_order_id: str | None = None
    is_gift: bool = False
    gift_message: str = ""


@dataclass
class OrderResult:
    order: Order
    created: bool = field(default=True)


class OrderService:
    """Places orders against the shared inventory, fulfillment and persistence.

    ``payment`` is anything with ``charge(amount_cents, token) -> reference``:
    the storefront passes the card processor, the marketplace passes a
    prepaid method that never charges.
    """

    def __init__(self, db: Session, payment):
        self.db = db
        self.payment = payment

    def place(self, request: OrderRequest) -> OrderResult:
        existing = self._find_existing(request)
        if existing is not None:
            return OrderResult(existing, created=False)

        if not request.lines:
            raise EmptyOrder()

        option = get_option(request.fulfillment_code)
        if option is None:
            raise InvalidFulfillment()

        customer_name = request.customer_name.strip()
        customer_email = request.customer_email.strip()
        shipping_address = request.shipping_address.strip() if option.requires_address else ""
        payment_token = request.payment_token.strip()

        required = [customer_name, customer_email, payment_token]
        if option.requires_address:
            required.append(shipping_address)
        if not all(required):
            raise MissingCustomerData()

        is_gift = bool(request.is_gift)
        gift_message = request.gift_message.strip() if is_gift else ""
        if len(gift_message) > GIFT_MESSAGE_MAX:
            raise GiftMessageTooLong(f"Gift message must be {GIFT_MESSAGE_MAX} characters or fewer.")

        lines = self._resolve_lines(request.lines)
        for product, quantity in lines:
            if quantity > product.stock_quantity:
                raise InsufficientStock(product)

        subtotal = sum(product.price_cents * quantity for product, quantity in lines)
        total = subtotal + option.price_cents
        payment_reference = self.payment.charge(total, payment_token)

        order = Order(
            source=request.source,
            external_order_id=request.external_order_id,
            customer_name=customer_name,
            customer_email=customer_email,
            shipping_address=shipping_address,
            fulfillment_code=option.code,
            subtotal_cents=subtotal,
            shipping_cents=option.price_cents,
            total_cents=total,
            payment_reference=payment_reference,
            status="confirmed",
            is_gift=is_gift,
            gift_message=gift_message,
        )
        self.db.add(order)
        self.db.flush()

        for product, quantity in lines:
            order.items.append(
                OrderItem(
                    product_id=product.id,
                    sku=product.sku,
                    product_name=product.name,
                    unit_price_cents=product.price_cents,
                    quantity=quantity,
                )
            )
            product.stock_quantity -= quantity

        try:
            self.db.commit()
        except IntegrityError:
            # Another request stored the same external order first.
            self.db.rollback()
            existing = self._find_existing(request)
            if existing is None:
                raise
            return OrderResult(existing, created=False)
        return OrderResult(order, created=True)

    def _find_existing(self, request: OrderRequest) -> Order | None:
        if not request.external_order_id:
            return None
        return self.db.scalar(
            select(Order).where(
                Order.source == request.source,
                Order.external_order_id == request.external_order_id,
            )
        )

    def _resolve_lines(self, lines: tuple[OrderLine, ...]) -> list[tuple[Product, int]]:
        quantities: dict[str, int] = {}
        for line in lines:
            quantities[line.sku] = quantities.get(line.sku, 0) + line.quantity

        resolved: list[tuple[Product, int]] = []
        for sku, quantity in quantities.items():
            product = self.db.scalar(select(Product).where(Product.sku == sku, Product.active == 1))
            if product is None:
                raise UnknownProduct(sku)
            if quantity <= 0:
                raise EmptyOrder()
            resolved.append((product, quantity))
        return resolved
