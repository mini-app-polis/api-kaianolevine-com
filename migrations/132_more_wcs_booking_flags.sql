-- Migration 132: booking rules for the I come to you and SWINGesota types (VN-7)
--
-- The flags the other WCS types have (migrations 127, 129 and 130): how
-- long a booking lasts, no buffer, a full refund with a day's notice, and
-- the rates. I come to you is the typical rates plus $10; a 25-minute
-- SWINGesota lesson is half the 50-minute one. The owner changes any of
-- them with PATCH /v1/flags/{name}. Created once: a value changed since is
-- not reset.

INSERT INTO feature_flags (id, owner_id, name, enabled, description, value)
VALUES
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-i-come-to-you.duration_minutes',
   TRUE, 'WCS lesson (I come to you): how long a booking lasts, in minutes', '60'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-i-come-to-you.buffer_minutes',
   FALSE, 'WCS lesson (I come to you): minutes kept clear on each side of a booking against another commitment that day', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-i-come-to-you.refund_notice_hours',
   TRUE, 'WCS lesson (I come to you): hours of notice a cancellation needs for a full refund', '24'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-i-come-to-you.late_refund_percent',
   TRUE, 'WCS lesson (I come to you): percent refunded when cancelled with less notice', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-i-come-to-you.prices',
   TRUE, 'WCS lesson (I come to you): price options, a JSON list of {id, label, amount in cents}',
   '[{"id": "regular", "label": "Regular", "amount": 8000}, {"id": "discounted", "label": "Discounted rate", "amount": 6000}, {"id": "cash", "label": "Pay in cash", "amount": 0}]'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-swingesota.duration_minutes',
   TRUE, 'WCS lesson (SWINGesota, 50 minutes): how long a booking lasts, in minutes', '50'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-swingesota.buffer_minutes',
   FALSE, 'WCS lesson (SWINGesota, 50 minutes): minutes kept clear on each side of a booking against another commitment that day', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-swingesota.refund_notice_hours',
   TRUE, 'WCS lesson (SWINGesota, 50 minutes): hours of notice a cancellation needs for a full refund', '24'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-swingesota.late_refund_percent',
   TRUE, 'WCS lesson (SWINGesota, 50 minutes): percent refunded when cancelled with less notice', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-swingesota.prices',
   TRUE, 'WCS lesson (SWINGesota, 50 minutes): price options, a JSON list of {id, label, amount in cents}',
   '[{"id": "regular", "label": "Regular", "amount": 7000}, {"id": "discounted", "label": "Discounted rate", "amount": 5000}, {"id": "cash", "label": "Pay in cash", "amount": 0}]'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-swingesota-25.duration_minutes',
   TRUE, 'WCS lesson (SWINGesota, 25 minutes): how long a booking lasts, in minutes', '25'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-swingesota-25.buffer_minutes',
   FALSE, 'WCS lesson (SWINGesota, 25 minutes): minutes kept clear on each side of a booking against another commitment that day', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-swingesota-25.refund_notice_hours',
   TRUE, 'WCS lesson (SWINGesota, 25 minutes): hours of notice a cancellation needs for a full refund', '24'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-swingesota-25.late_refund_percent',
   TRUE, 'WCS lesson (SWINGesota, 25 minutes): percent refunded when cancelled with less notice', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-swingesota-25.prices',
   TRUE, 'WCS lesson (SWINGesota, 25 minutes): price options, a JSON list of {id, label, amount in cents}',
   '[{"id": "regular", "label": "Regular", "amount": 3500}, {"id": "discounted", "label": "Discounted rate", "amount": 2500}, {"id": "cash", "label": "Pay in cash", "amount": 0}]')
ON CONFLICT (name) DO NOTHING;
