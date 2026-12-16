-- Migration 128: booking rules for the general-meeting type (VN-7)
--
-- The same two flags migration 127 seeds for the first type, for the
-- general-meeting type: an hour and no buffer, a guess for the owner to set
-- through PATCH /v1/flags/{name}. Created once: a value changed since is
-- not reset.

INSERT INTO feature_flags (id, owner_id, name, enabled, description, value)
VALUES
  (gen_random_uuid(), 'kaiano', 'flags.booking.general-meeting.duration_minutes',
   TRUE, 'General meeting: how long a booking lasts, in minutes', '60'),
  (gen_random_uuid(), 'kaiano', 'flags.booking.general-meeting.buffer_minutes',
   FALSE, 'General meeting: minutes kept clear on each side of a booking against another commitment that day', '0')
ON CONFLICT (name) DO NOTHING;
