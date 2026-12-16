-- Migration 131: booking rules for the wcs-convention type (VN-7)
--
-- The flags the first WCS type has (migrations 127, 129 and 130), for a
-- lesson at a weekend convention: an hour, no buffer, a full refund with a
-- day's notice, and the typical rates. The owner changes any of them with
-- PATCH /v1/flags/{name}. Created once: a value changed since is not reset.

INSERT INTO feature_flags (id, owner_id, name, enabled, description, value)
VALUES
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-convention.duration_minutes',
   TRUE, 'WCS lesson (convention): how long a booking lasts, in minutes', '60'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-convention.buffer_minutes',
   FALSE, 'WCS lesson (convention): minutes kept clear on each side of a booking against another commitment that day', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-convention.refund_notice_hours',
   TRUE, 'WCS lesson (convention): hours of notice a cancellation needs for a full refund', '24'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-convention.late_refund_percent',
   TRUE, 'WCS lesson (convention): percent refunded when cancelled with less notice', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-convention.prices',
   TRUE, 'WCS lesson (convention): price options, a JSON list of {id, label, amount in cents}',
   '[{"id": "regular", "label": "Regular", "amount": 7000}, {"id": "discounted", "label": "Discounted rate", "amount": 5000}, {"id": "cash", "label": "Pay in cash", "amount": 0}]')
ON CONFLICT (name) DO NOTHING;
