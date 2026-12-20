-- Migration 137: venue and event aliases
--
-- Venues and events are written more than one way: a set file named "GNDC",
-- a SwingStation event "Grand National Dance Championship", a calendar
-- location "Triune Masonic Temple". Migration 136 gave the stored sets one
-- name each. This keeps the other names as aliases, so a set file written
-- the short way is stored the long way (services/venues.py), and the cogs
-- resolve the names they meet the same way (GET /v1/venues/aliases).
--
-- Aliases are compared by letters and digits only, case ignored (the
-- resolver in common-python-utils), so one row covers every spelling of an
-- alias. A name that starts with an alias and goes on ("DCSX Saturday")
-- keeps the rest after the full name.
--
-- A re-run adds nothing it already has.

CREATE TABLE IF NOT EXISTS venue_aliases (
    alias TEXT PRIMARY KEY,
    venue TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO venue_aliases (alias, venue) VALUES
    ('DCSX', 'DC Swing eXperience'),
    ('GNDC', 'Grand National Dance Championship'),
    ('LSDC', 'Liberty Swing Dance Championships'),
    ('NEDF', 'New England Dance Festival'),
    ('The Open', 'The Open World Swing Dance Championships'),
    ('The Open Swing Dance Championships', 'The Open World Swing Dance Championships'),
    ('Lelsey University', 'Lesley University'),
    ('Triune Masonic Temple', 'The Historic Triune Masonic Temple')
ON CONFLICT (alias) DO NOTHING;
