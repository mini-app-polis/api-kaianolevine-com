-- Migration 130: a booking type's price options, as a feature flag (VN-7)
--
-- The options a visitor chooses from when booking, the owner's to change
-- with PATCH /v1/flags/{name}, no deploy:
--
--   flags.booking.<type>.prices   JSON list of {id, label, amount}
--
-- amount is in cents (USD). An option of 0 books with no card. A type with
-- no prices flag, or one that is off or unreadable, has no options and
-- books free. Stripe holds no products or prices for these: a payment
-- carries the type and option in its metadata.
--
-- Seeded for the first type with today's options. Created once: a value
-- changed since is not reset.

INSERT INTO feature_flags (id, owner_id, name, enabled, description, value)
VALUES
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-you-come-to-me.prices',
   TRUE, 'WCS lesson (you come to me): price options, a JSON list of {id, label, amount in cents}',
   '[{"id": "regular", "label": "Regular", "amount": 7000}, {"id": "discounted", "label": "Discounted rate", "amount": 5000}, {"id": "cash", "label": "Pay in cash", "amount": 0}]')
ON CONFLICT (name) DO NOTHING;
