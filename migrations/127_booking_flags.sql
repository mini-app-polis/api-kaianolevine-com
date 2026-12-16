-- Migration 127: booking rules as feature flags (VN-7)
--
-- A booking type's length and the buffer kept around other commitments are
-- the owner's to change at any time (PATCH /v1/flags/{name}), with no
-- deploy, so they are flag values rather than configuration:
--
--   flags.booking.<type>.duration_minutes   how long a booking lasts
--   flags.booking.<type>.buffer_minutes     kept clear on each side
--
-- The value is a whole number of minutes; enabled says whether the rule is
-- used (a disabled duration falls back to 60, a disabled buffer to none).
-- Seeded for the first type with an hour and no buffer, which offers
-- exactly YouCanBookMe's open times until the owner sets his own. Created
-- once: a value changed since is not reset.

INSERT INTO feature_flags (id, owner_id, name, enabled, description, value)
VALUES
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-you-come-to-me.duration_minutes',
   TRUE, 'WCS lesson (you come to me): how long a booking lasts, in minutes', '60'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.wcs-you-come-to-me.buffer_minutes',
   FALSE, 'WCS lesson (you come to me): minutes kept clear on each side of a booking against another commitment that day', '0')
ON CONFLICT (name) DO NOTHING;
