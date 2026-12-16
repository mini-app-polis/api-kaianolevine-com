-- Migration 129: what was booked, and the refund policy's flags (VN-7)
--
-- One row per booking made through POST /v1/booking/types/{id}/bookings,
-- written once YouCanBookMe has confirmed it. owner_id is the booking
-- type's person (booking_types.yaml), whose booking it is. Payment
-- (VN-7-06-06) fills the price, amount and PaymentIntent; a refund on
-- cancellation (VN-7-06-07) fills the refund amount and the rule that
-- decided it. Until then those stay empty. Amounts are in the currency's
-- smallest unit, as Stripe gives them.
--
-- status is 'booked' for now; the payment and refund work adds its states.
--
-- Each type's cancellation policy is two flags beside its duration and
-- buffer, the owner's to change with PATCH /v1/flags/{name}, no deploy:
--
--   flags.booking.<type>.refund_notice_hours   notice for a full refund
--   flags.booking.<type>.late_refund_percent   refunded with less notice
--
-- Seeded for every type in booking_types.yaml with 24 hours and nothing
-- refunded late. Created once: a value changed since is not reset.

CREATE TABLE IF NOT EXISTS bookings (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id                TEXT NOT NULL,
    type_id                 TEXT NOT NULL,
    youcanbookme_booking_id TEXT NOT NULL UNIQUE,
    starts_at               TIMESTAMPTZ NOT NULL,
    stripe_price_id         TEXT,
    price_nickname          TEXT,
    amount                  INTEGER,
    payment_intent_id       TEXT,
    status                  TEXT NOT NULL,
    refund_amount           INTEGER,
    refund_rule             TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS bookings_owner_starts
    ON bookings (owner_id, starts_at DESC);

INSERT INTO feature_flags (id, owner_id, name, enabled, description, value)
VALUES
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-you-come-to-me.refund_notice_hours',
   TRUE, 'WCS lesson (you come to me): hours of notice a cancellation needs for a full refund', '24'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-you-come-to-me.late_refund_percent',
   TRUE, 'WCS lesson (you come to me): percent refunded when cancelled with less notice', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.general-meeting.refund_notice_hours',
   TRUE, 'General meeting: hours of notice a cancellation needs for a full refund', '24'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.general-meeting.late_refund_percent',
   TRUE, 'General meeting: percent refunded when cancelled with less notice', '0')
ON CONFLICT (name) DO NOTHING;
