"""Unit tests for services/stripe_payments.py, with Stripe stubbed, and one
real Stripe test-mode payment that runs only when a test-mode key is set."""

from __future__ import annotations

import os

import httpx
import pytest

from kaianolevine_api.services.stripe_payments import StripeError, StripePayments


def _client(handler) -> StripePayments:
    return StripePayments("rk_test_secret", transport=httpx.MockTransport(handler))


async def test_a_payment_is_opened_for_manual_capture_with_its_metadata() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(
            200,
            json={
                "id": "pi_1",
                "status": "requires_payment_method",
                "amount": 7000,
                "currency": "usd",
                "client_secret": "pi_1_secret_x",
                "metadata": {"booking_type": "t"},
            },
        )

    intent = await _client(handler).hold(
        amount=7000, currency="usd", metadata={"booking_type": "t", "option_id": "o"}
    )

    form = dict(httpx.QueryParams(sent[0].content.decode()))
    assert sent[0].url.path == "/v1/payment_intents"
    assert form == {
        "amount": "7000",
        "currency": "usd",
        "capture_method": "manual",
        "automatic_payment_methods[enabled]": "true",
        "metadata[booking_type]": "t",
        "metadata[option_id]": "o",
    }
    assert (intent.id, intent.amount, intent.client_secret) == (
        "pi_1",
        7000,
        "pi_1_secret_x",
    )


async def test_a_refund_is_for_the_amount_with_an_idempotency_key() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"id": "re_1"})

    refund_id = await _client(handler).refund(
        "pi_1", amount=3500, key="booking-1-refund"
    )

    assert refund_id == "re_1"
    assert sent[0].url.path == "/v1/refunds"
    assert dict(httpx.QueryParams(sent[0].content.decode())) == {
        "payment_intent": "pi_1",
        "amount": "3500",
    }
    assert sent[0].headers["Idempotency-Key"] == "booking-1-refund"


async def test_capture_and_cancel_reach_the_intent() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(f"{request.method} {request.url.path}")
        return httpx.Response(200, json={"id": "pi_1", "status": "succeeded"})

    client = _client(handler)
    await client.capture("pi_1")
    await client.cancel("pi_1")
    await client.get("pi_1")
    assert paths == [
        "POST /v1/payment_intents/pi_1/capture",
        "POST /v1/payment_intents/pi_1/cancel",
        "GET /v1/payment_intents/pi_1",
    ]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(402, json={"error": {"message": "card declined"}}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"no": "id"}),
    ],
)
async def test_a_refusal_or_odd_answer_is_a_stripe_error(answer) -> None:
    with pytest.raises(StripeError) as caught:
        await _client(lambda request: answer).get("pi_1")
    assert "rk_test_secret" not in str(caught.value)


async def test_a_refusal_says_why_in_stripes_words() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={
                "error": {
                    "type": "invalid_request_error",
                    "message": "The provided key does not have the required permissions",
                }
            },
        )

    with pytest.raises(StripeError, match="required permissions") as caught:
        await _client(refuse).get("pi_1")
    assert caught.value.status == 403


async def test_stripe_unreachable_is_a_stripe_error_without_the_key() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(StripeError) as caught:
        await _client(down).capture("pi_1")
    assert "rk_test_secret" not in str(caught.value)


TEST_KEY = os.environ.get("STRIPE_BOOKING_API_KEY", "")


@pytest.mark.skipif(
    not TEST_KEY.startswith("rk_test_"),
    reason="a real payment runs only with a Stripe test-mode key",
)
async def test_a_real_test_mode_payment_is_authorized_then_captured() -> None:
    """The success path against Stripe itself, once: open, authorize with
    Stripe's test card (as Stripe.js would), capture."""
    stripe = StripePayments(TEST_KEY)
    intent = await stripe.hold(
        amount=100,
        currency="usd",
        metadata={"source": "api-kaianolevine-com", "booking_type": "test"},
    )
    async with httpx.AsyncClient(auth=(TEST_KEY, "")) as http:
        confirmed = await http.post(
            f"https://api.stripe.com/v1/payment_intents/{intent.id}/confirm",
            data={
                "payment_method": "pm_card_visa",
                "return_url": "https://wcs.kaianolevine.com",
            },
        )
    assert confirmed.json()["status"] == "requires_capture"

    captured = await stripe.capture(intent.id)
    assert captured.status == "succeeded"
