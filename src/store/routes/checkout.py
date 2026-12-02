from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from ..db import get_session
from ..fulfillment import DEFAULT_OPTION, FULFILLMENT_OPTIONS, get_option
from ..ordering import (
    GIFT_MESSAGE_MAX,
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
from ..payments import FakePaymentProcessor, PaymentDeclined
from .cart import get_cart_lines

bp = Blueprint("checkout", __name__, url_prefix="/checkout")


@bp.get("")
def checkout_form():
    db = get_session()
    lines = get_cart_lines(db)
    if not lines:
        flash("Your cart is empty.", "error")
        return redirect(url_for("cart.view_cart"))
    subtotal = sum(line.line_total_cents for line in lines)
    default_option = get_option(DEFAULT_OPTION)
    return render_template(
        "checkout.html",
        lines=lines,
        options=FULFILLMENT_OPTIONS,
        selected_option=default_option,
        subtotal_cents=subtotal,
        shipping_cents=default_option.price_cents,
        total_cents=subtotal + default_option.price_cents,
        gift_message_max=GIFT_MESSAGE_MAX,
    )


@bp.post("")
def place_order():
    db = get_session()
    lines = get_cart_lines(db)
    order_request = OrderRequest(
        customer_name=request.form.get("customer_name", ""),
        customer_email=request.form.get("customer_email", ""),
        shipping_address=request.form.get("shipping_address", ""),
        fulfillment_code=request.form.get("fulfillment_option", DEFAULT_OPTION),
        lines=tuple(OrderLine(line.product.sku, line.quantity) for line in lines),
        payment_token=request.form.get("payment_token", ""),
        is_gift="is_gift" in request.form,
        gift_message=request.form.get("gift_message", ""),
    )

    try:
        result = OrderService(db, FakePaymentProcessor()).place(order_request)
    except EmptyOrder:
        flash("Your cart is empty.", "error")
        return redirect(url_for("cart.view_cart"))
    except InvalidFulfillment:
        flash("Please choose a valid fulfillment option.", "error")
        return redirect(url_for("checkout.checkout_form"))
    except MissingCustomerData:
        flash("Please complete all checkout fields.", "error")
        return redirect(url_for("checkout.checkout_form"))
    except GiftMessageTooLong:
        flash(f"Gift message must be {GIFT_MESSAGE_MAX} characters or fewer.", "error")
        return redirect(url_for("checkout.checkout_form"))
    except InsufficientStock as error:
        flash(f"Not enough stock for {error.product_name}.", "error")
        return redirect(url_for("cart.view_cart"))
    except UnknownProduct:
        flash("Product not found.", "error")
        return redirect(url_for("cart.view_cart"))
    except PaymentDeclined:
        flash("Payment was declined. Try a different test token.", "error")
        return redirect(url_for("checkout.checkout_form"))

    session["cart"] = {}
    flash("Order placed successfully.", "success")
    return redirect(url_for("orders.order_detail", order_id=result.order.id))
