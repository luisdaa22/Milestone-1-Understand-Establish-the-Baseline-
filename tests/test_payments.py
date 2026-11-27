import pytest

from store.payments import (
    FakePaymentProcessor,
    MarketplacePrepaid,
    PaymentDeclined,
    PaymentMethod,
)


@pytest.mark.parametrize("method", [FakePaymentProcessor(), MarketplacePrepaid()])
def test_both_methods_implement_the_payment_interface(method):
    assert isinstance(method, PaymentMethod)


def test_prepaid_never_touches_the_processor(monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("prepaid orders must not call the payment processor")

    monkeypatch.setattr(FakePaymentProcessor, "charge", fail)
    assert MarketplacePrepaid().charge(64800, "MKT-1001") == "prepaid_MKT-1001"


def test_prepaid_does_not_decline_like_the_processor():
    with pytest.raises(PaymentDeclined):
        FakePaymentProcessor().charge(64800, "tok_fail")
    assert MarketplacePrepaid().charge(64800, "tok_fail") == "prepaid_tok_fail"


def test_prepaid_requires_a_marketplace_reference():
    with pytest.raises(ValueError):
        MarketplacePrepaid().charge(64800, "")


def test_prepaid_rejects_a_negative_amount():
    with pytest.raises(ValueError):
        MarketplacePrepaid().charge(-1, "MKT-1001")


def test_fake_processor_still_charges_and_returns_a_reference():
    assert FakePaymentProcessor().charge(64800, "tok_success").startswith("pay_")
