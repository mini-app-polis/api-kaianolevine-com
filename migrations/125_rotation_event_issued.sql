-- Migration 125: a secret's first value is recorded as issued
--
-- A secret put in place for the first time is not a rotation, but its
-- rotation cadence starts there. rotator-cog records it as an event in mode
-- 'issued' (common-python-utils RotationEventMode), so the sweep no longer
-- treats a newly placed secret as never rotated and overdue.

ALTER TABLE rotation_events DROP CONSTRAINT IF EXISTS rotation_events_mode_check;
ALTER TABLE rotation_events ADD CONSTRAINT rotation_events_mode_check
  CHECK (mode IN ('routine', 'compromised', 'issued'));
