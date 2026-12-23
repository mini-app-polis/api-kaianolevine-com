-- Migration 140: the New Year's Eve 2025 late-night set is December 31's
--
-- A set that starts before 6 AM is a late-night shift owned by the day before.
-- "2026-01-01 Countdown Swing Boston" was played from 3:05 AM on January 1, so
-- it is recorded under December 31. Its start time stays the real one.
--
-- The name is the set's identity (its sheet and playlists carry it), so
-- source_file changes with the date. The songs first or last played in this
-- set, the only one of that date, take the new date too.
--
-- A re-run finds no set of the old name and changes nothing.

UPDATE track_catalog
SET first_played = CASE WHEN first_played = DATE '2026-01-01'
                        THEN DATE '2025-12-31' ELSE first_played END,
    last_played = CASE WHEN last_played = DATE '2026-01-01'
                       THEN DATE '2025-12-31' ELSE last_played END
WHERE DATE '2026-01-01' IN (first_played, last_played)
  AND id IN (
      SELECT t.catalog_id
      FROM tracks t
      JOIN sets s ON s.id = t.set_id
      WHERE s.source_file = '2026-01-01 Countdown Swing Boston'
  );

UPDATE sets
SET set_date = DATE '2025-12-31',
    source_file = '2025-12-31 Countdown Swing Boston'
WHERE source_file = '2026-01-01 Countdown Swing Boston';
