from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable
from uuid import uuid4


class PaymentDeclined(Exception):
    pass


@runtime_checkable
class PaymentMethod(Protocol):
    """What checkout needs from any way of paying: charge and get a reference back."""

    def charge(self, amount_cents: int, token: str) -> str: ...


@dataclass
class FakePaymentProcessor:
    """A tiny stand-in for an external payment provider.

    Any non-empty token succeeds except ``tok_fail``, which is intentionally
    available for tests and demos of the failure path.
    """

    def charge(self, amount_cents: int, token: str) -> str:
        if amount_cents <= 0:
            raise ValueError("amount must be positive")
        if not token or token == "tok_fail":
            raise PaymentDeclined("Payment was declined")
        return f"pay_{uuid4().hex[:12]}"


@dataclass
class MarketplacePrepaid:
    """Marketplace orders arrive already paid, so nothing is charged here.

    ``token`` is the marketplace's order reference; it becomes the payment
    reference so the order can be traced back to the marketplace.
    """

    def charge(self, amount_cents: int, token: str) -> str:
        if amount_cents < 0:
            raise ValueError("amount must not be negative")
        if not token:
            raise ValueError("marketplace order reference is required")
        return f"prepaid_{token}"
