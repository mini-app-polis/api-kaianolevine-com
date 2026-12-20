-- Migration 136: one name per venue
--
-- A read on 2026-12-20 of every set's venue found venues stored under more
-- than one name. Pages and stats group by the stored name, so each read as
-- several venues.
--
-- Spelling (case and spaces): "TCRebels" beside "TC Rebels", and "Ballroom In
-- Boston" beside "Ballroom in Boston". Each goes to the spelling most of its
-- sets use. Ingest now stores a new set's venue under the existing spelling
-- (services/venues.py), so these do not come back. And "Lelsey University", a
-- typo for Lesley University.
--
-- Short and long names for one event, the owner's choice of name kept: DCSX
-- is DC Swing eXperience, GNDC is Grand National Dance Championship, LSDC is
-- Liberty Swing Dance Championships, NEDF is New England Dance Festival, and
-- "The Open" and "The Open Swing Dance Championships" are The Open World
-- Swing Dance Championships. A name that adds a day or a part after the short
-- one ("DCSX Saturday", "NEDF Friday Night") keeps it after the long one. Ingest
-- does not match short names to long ones, so a new set file named the short
-- way is stored that way.
--
-- Venues are not catalog entries: the set pages show them as stored, so the
-- stored name is what changes. A re-run finds no venue named the old way and
-- changes nothing.

UPDATE sets SET venue = 'TC Rebels' WHERE venue = 'TCRebels';
UPDATE sets SET venue = 'Ballroom in Boston' WHERE venue = 'Ballroom In Boston';
UPDATE sets SET venue = 'Lesley University' WHERE venue = 'Lelsey University';

UPDATE sets SET venue = 'DC Swing eXperience' || substr(venue, 5)
WHERE venue = 'DCSX' OR venue LIKE 'DCSX %';
UPDATE sets SET venue = 'Grand National Dance Championship' || substr(venue, 5)
WHERE venue = 'GNDC' OR venue LIKE 'GNDC %';
UPDATE sets SET venue = 'Liberty Swing Dance Championships' || substr(venue, 5)
WHERE venue = 'LSDC' OR venue LIKE 'LSDC %';
UPDATE sets SET venue = 'New England Dance Festival' || substr(venue, 5)
WHERE venue = 'NEDF' OR venue LIKE 'NEDF %';
UPDATE sets SET venue = 'The Open World Swing Dance Championships'
WHERE venue IN ('The Open', 'The Open Swing Dance Championships');
