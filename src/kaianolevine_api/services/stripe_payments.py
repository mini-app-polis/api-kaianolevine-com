"""Card payment for a booking, through Stripe PaymentIntents.

A priced booking is paid in two steps. The API opens a PaymentIntent with
``capture_method=manual`` for the chosen option's amount, and the browser
confirms the card against it with Stripe.js: the card is authorized, not
charged. The book call then books through YouCanBookMe and captures the
authorization, or cancels it when the booking fails, so a time that was
taken is never charged.

Stripe holds no products or prices for bookings: each PaymentIntent carries
what it is for in its metadata (source, booking type, option), which is how
these charges are told apart in a Stripe account other things also use.

The key is ``STRIPE_BOOKING_API_KEY``, a restricted key (test mode outside
production). Requests are form-encoded, as Stripe's API takes them. Nothing
here logs a key, a client secret or a response body.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

BASE_URL = "https://api.stripe.com/v1"
TIMEOUT = httpx.Timeout(20.0)

#: What every booking payment says it came from.
SOURCE = "api-kaianolevine-com"

#: A PaymentIntent whose card is authorized and waiting to be captured.
HELD = "requires_capture"


class StripeError(Exception):
    """Stripe refused or could not be reached. Never holds a secret."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Intent:
    """What the booking flow reads of a PaymentIntent."""

    id: str
    status: str
    amount: int
    currency: str
    metadata: dict[str, str]
    client_secret: str | None = None


def _reason(response: httpx.Response) -> str:
    """Stripe's own explanation of a refusal (its error type, code and
    message, which name a missing permission but never a key), cut short."""
    try:
        error = response.json().get("error") or {}
    except (ValueError, AttributeError):
        return ""
    parts = [str(error[k]) for k in ("type", "code", "message") if error.get(k)]
    return f" ({'; '.join(parts)[:300]})" if parts else ""


def _intent(body: dict[str, Any]) -> Intent:
    return Intent(
        id=str(body["id"]),
        status=str(body.get("status") or ""),
        amount=int(body.get("amount") or 0),
        currency=str(body.get("currency") or ""),
        metadata={str(k): str(v) for k, v in (body.get("metadata") or {}).items()},
        client_secret=body.get("client_secret"),
    )


class StripePayments:
    """The PaymentIntent calls a booking needs. Pass ``transport`` to test
    without the network."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._key = api_key
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    async def _call(
        self,
        method: str,
        path: str,
        data: dict[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        async with httpx.AsyncClient(
            timeout=TIMEOUT, transport=self._transport, auth=(self._key, "")
        ) as client:
            try:
                response = await client.request(
                    method, f"{self._base_url}{path}", data=data, headers=headers
                )
            except httpx.HTTPError as exc:
                raise StripeError(f"{method} {path}: {type(exc).__name__}") from None
        if response.status_code >= 400:
            raise StripeError(
                f"{method} {path}: HTTP {response.status_code}{_reason(response)}",
                response.status_code,
            )
        try:
            body = response.json()
        except ValueError:
            raise StripeError(f"{method} {path}: not JSON") from None
        if not isinstance(body, dict) or "id" not in body:
            raise StripeError(f"{method} {path}: unexpected answer")
        return body

    async def hold(
        self, *, amount: int, currency: str, metadata: dict[str, str]
    ) -> Intent:
        """Open a manual-capture PaymentIntent the browser confirms the card on."""
        data: dict[str, Any] = {
            "amount": amount,
            "currency": currency,
            "capture_method": "manual",
            "automatic_payment_methods[enabled]": "true",
        }
        for key, value in metadata.items():
            data[f"metadata[{key}]"] = value
        return _intent(await self._call("POST", "/payment_intents", data))

    async def get(self, intent_id: str) -> Intent:
        """A PaymentIntent as it stands."""
        return _intent(await self._call("GET", f"/payment_intents/{intent_id}"))

    async def capture(self, intent_id: str) -> Intent:
        """Charge an authorized PaymentIntent in full."""
        return _intent(
            await self._call("POST", f"/payment_intents/{intent_id}/capture")
        )

    async def refund(self, intent_id: str, *, amount: int, key: str) -> str:
        """Refund ``amount`` of a captured PaymentIntent; the refund's id.
        ``key`` is Stripe's idempotency key, so a repeat refunds once."""
        body = await self._call(
            "POST",
            "/refunds",
            {"payment_intent": intent_id, "amount": amount},
            idempotency_key=key,
        )
        return str(body["id"])

    async def cancel(self, intent_id: str) -> Intent:
        """Release an authorization; nothing is charged."""
        return _intent(await self._call("POST", f"/payment_intents/{intent_id}/cancel"))
