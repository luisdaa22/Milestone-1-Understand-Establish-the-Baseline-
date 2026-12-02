from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    price_cents: Mapped[int] = mapped_column(Integer)
    stock_quantity: Mapped[int] = mapped_column(Integer, default=0)
    image_url: Mapped[str] = mapped_column(String(255))
    active: Mapped[int] = mapped_column(Integer, default=1)


class Order(Base):
    __tablename__ = "orders"
    # A marketplace may resend the same order; this rejects the duplicate.
    # Storefront orders have no external id (NULL) and NULLs never collide.
    __table_args__ = (
        UniqueConstraint("source", "external_order_id", name="uq_orders_source_external_id"),
        # Only gift orders may carry a message.
        CheckConstraint("is_gift OR gift_message = ''", name="ck_orders_gift_message_only_on_gifts"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Where the order came from: "storefront" (our checkout) or a marketplace name.
    source: Mapped[str] = mapped_column(String(30), default="storefront")
    # The order id in the external channel; None for storefront orders.
    external_order_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    customer_name: Mapped[str] = mapped_column(String(120))
    customer_email: Mapped[str] = mapped_column(String(160))
    # "" for pickup orders; kept NOT NULL so templates never render "None".
    shipping_address: Mapped[str] = mapped_column(Text)
    fulfillment_code: Mapped[str] = mapped_column(String(30), default="standard")
    # server_default too, so the columns could be added to an existing table with ALTER TABLE.
    is_gift: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # "" when there is no message; NOT NULL like shipping_address.
    # SQLite does not enforce String(200): the 200-character limit lives in OrderService.
    gift_message: Mapped[str] = mapped_column(String(200), default="", server_default="")
    subtotal_cents: Mapped[int] = mapped_column(Integer)
    shipping_cents: Mapped[int] = mapped_column(Integer)
    total_cents: Mapped[int] = mapped_column(Integer)
    payment_reference: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(30), default="confirmed")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
    )

    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        order_by="OrderItem.id",
    )


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    sku: Mapped[str] = mapped_column(String(40))
    product_name: Mapped[str] = mapped_column(String(120))
    unit_price_cents: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)

    order: Mapped[Order] = relationship(back_populates="items")
