-- Migration 142: an incident over named secrets, reported by the owner
--
-- A rotation incident (migration 082) covers every secret. One known leak
-- of one secret needs the same tracking for that secret alone, so an
-- incident may name what it covers:
--
-- rotation_incident_reported  the secrets a report named. An incident with
--     rows here covers those alone, and the rotator may register no other
--     entry for it. An incident with none covers every secret.
-- rotation_incidents.reason   why they were reported. Never a value.
-- rotation_incidents.queued_at  when the rotator was last sent the incident;
--     null when no send succeeded, so reporting again sends it.
-- rotation_incident_switched_off  an entry a person switched off at its
--     provider, and whether the provider was seen to refuse it. Kept apart
--     from the registered entries: a secret can be switched off before the
--     rotator has registered the incident. It never counts as rotated.
--
-- No column holds a secret value.
--
-- secrets.rotation-incidents.report
--   held by compromise-reporter → may report named secrets, which rotates
--   those alone. identity_registry gives it to owner-console, the owner's
--   key, so a report can be one command.
--   held by wcs-admin → the same, signed in.
--   An incident over every secret stays secrets.rotations.create, which no
--   machine holds (migration 074).

ALTER TABLE rotation_incidents ADD COLUMN IF NOT EXISTS reason TEXT
  CHECK (length(reason) BETWEEN 1 AND 300);
ALTER TABLE rotation_incidents ADD COLUMN IF NOT EXISTS queued_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS rotation_incident_reported (
  incident_id  UUID     NOT NULL REFERENCES rotation_incidents (id) ON DELETE CASCADE,
  name         TEXT     NOT NULL
                 CHECK (name ~ '^[A-Z][A-Z0-9_]*$' AND length(name) <= 128),
  config       TEXT     NOT NULL CHECK (config IN ('prd', 'dev')),
  -- The order the report named them in.
  position     INTEGER  NOT NULL CHECK (position >= 0),
  PRIMARY KEY (incident_id, name, config)
);

-- A report first looks for an open incident that already covers the secret.
CREATE INDEX IF NOT EXISTS ix_rotation_incident_reported_name_config
  ON rotation_incident_reported (name, config);

CREATE TABLE IF NOT EXISTS rotation_incident_switched_off (
  incident_id      UUID         NOT NULL REFERENCES rotation_incidents (id) ON DELETE CASCADE,
  name             TEXT         NOT NULL
                     CHECK (name ~ '^[A-Z][A-Z0-9_]*$' AND length(name) <= 128),
  config           TEXT         NOT NULL CHECK (config IN ('prd', 'dev')),
  switched_off_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
  verdict          TEXT         NOT NULL CHECK (verdict IN ('refused', 'unchecked')),
  PRIMARY KEY (incident_id, name, config)
);

INSERT INTO identity_roles (name, description) VALUES
  ('compromise-reporter', 'May report named secrets as compromised.')
ON CONFLICT (name) DO NOTHING;

INSERT INTO identity_role_scopes (role_name, scope) VALUES
  ('compromise-reporter', 'secrets.rotation-incidents.report'),
  ('wcs-admin', 'secrets.rotation-incidents.report')
ON CONFLICT (role_name, scope) DO NOTHING;
