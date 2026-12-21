-- Migration 139: booking rules for Libby's sports massage types
--
-- The flags the WCS types have (migrations 127, 129, 130 and 132), for her
-- three sports massage lengths on one booking page: how long a booking
-- lasts, no buffer, a full refund with a day's notice, and the price or
-- paying at the appointment. The owner changes any of them with
-- PATCH /v1/flags/{name}. Created once: a value changed since is not reset.

INSERT INTO feature_flags (id, owner_id, name, enabled, description, value)
VALUES
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-20.duration_minutes',
   TRUE, 'Sports massage (20 minutes): how long a booking lasts, in minutes', '20'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-20.buffer_minutes',
   FALSE, 'Sports massage (20 minutes): minutes kept clear on each side of a booking against another commitment that day', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-20.refund_notice_hours',
   TRUE, 'Sports massage (20 minutes): hours of notice a cancellation needs for a full refund', '24'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-20.late_refund_percent',
   TRUE, 'Sports massage (20 minutes): percent refunded when cancelled with less notice', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-20.prices',
   TRUE, 'Sports massage (20 minutes): price options, a JSON list of {id, label, amount in cents}',
   '[{"id": "regular", "label": "Pay now", "amount": 4300}, {"id": "cash", "label": "Pay at the appointment", "amount": 0}]'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-40.duration_minutes',
   TRUE, 'Sports massage (40 minutes): how long a booking lasts, in minutes', '40'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-40.buffer_minutes',
   FALSE, 'Sports massage (40 minutes): minutes kept clear on each side of a booking against another commitment that day', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-40.refund_notice_hours',
   TRUE, 'Sports massage (40 minutes): hours of notice a cancellation needs for a full refund', '24'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-40.late_refund_percent',
   TRUE, 'Sports massage (40 minutes): percent refunded when cancelled with less notice', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-40.prices',
   TRUE, 'Sports massage (40 minutes): price options, a JSON list of {id, label, amount in cents}',
   '[{"id": "regular", "label": "Pay now", "amount": 8600}, {"id": "cash", "label": "Pay at the appointment", "amount": 0}]'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-60.duration_minutes',
   TRUE, 'Sports massage (60 minutes): how long a booking lasts, in minutes', '60'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-60.buffer_minutes',
   FALSE, 'Sports massage (60 minutes): minutes kept clear on each side of a booking against another commitment that day', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-60.refund_notice_hours',
   TRUE, 'Sports massage (60 minutes): hours of notice a cancellation needs for a full refund', '24'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-60.late_refund_percent',
   TRUE, 'Sports massage (60 minutes): percent refunded when cancelled with less notice', '0'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.libby-convention-60.prices',
   TRUE, 'Sports massage (60 minutes): price options, a JSON list of {id, label, amount in cents}',
   '[{"id": "regular", "label": "Pay now", "amount": 12800}, {"id": "cash", "label": "Pay at the appointment", "amount": 0}]')
ON CONFLICT (name) DO NOTHING;
