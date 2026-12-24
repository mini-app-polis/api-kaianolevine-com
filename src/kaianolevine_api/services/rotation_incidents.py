"""Rotation incidents: secrets rotated, compromised, under one id.

The owner declares an incident through ``POST /v1/secrets/rotation-incidents``.
This module mints its id and start time, and the route queues one
``rotation.incident`` for rotator-cog (services/rotation_dispatch.py). The
rotator registers the incident's entries (its inventory as it stood when the
incident was declared), queues a compromised ``rotation.job`` for each secret
it rotates, and asks for a board task for each one a person rotates, marking
the entry here once the ask is accepted.

An entry's state is derived, never stored. In precedence order:

``rotated``
    a rotation event for its name and config with verification ``ok`` or
    ``unchecked`` was minted after the incident started, tagged with the
    incident or not (so a hand-run ``scripts/rotate.py`` rotation counts);
``failed``
    the latest such event since the start failed;
``task-opened``
    its board task has been asked for;
``outstanding``
    none of those yet.

An incident may name what it covers: the owner reports a secret that leaked,
and only the named ones are rotated. Such an incident refuses any other
entry, whatever the rotator sends, so a rotator from before named incidents
cannot turn a report into a rotation of everything: it registers first and
stops when that is refused. A secret already reported and not yet rotated
stays with the incident it has.

An entry can be switched off at its provider before it is rotated. That is
kept beside its state and changes nothing about it.

The read never calls the board or the queue: the registered entries, the
events and the task flag are all it needs. No row or answer holds a secret
value. See ``mini_app_polis.api.contract.secret_rotations``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    CompromisedEntry,
    ReportedEntry,
    ReportedEntryAnswer,
    RotationConfig,
    RotationIncident,
    RotationIncidentEntryStatus,
    RotationIncidentRegistration,
    RotationIncidentSwitchedOff,
)

#: Where an unrotated entry sorts in the outstanding list: failed first.
_OUTSTANDING_RANK = {"failed": 0, "task-opened": 1, "outstanding": 1}
_CONFIG_RANK = {"prd": 0, "dev": 1}

# The state of one name and config (``k``) in one incident (``i``), given its
# registered entry (``e``) if there is one. The two lateral reads look only
# at events minted at or after the incident started.
_STATE = """
           CASE
             WHEN ok.found THEN 'rotated'
             WHEN latest.verification = 'failed' THEN 'failed'
             WHEN e.task_requested THEN 'task-opened'
             ELSE 'outstanding'
           END"""
_STATE_JOINS = """
      CROSS JOIN LATERAL (
        SELECT EXISTS (
          SELECT 1 FROM rotation_events r
           WHERE r.name = k.name AND r.config = k.config
             AND r.minted >= i.started_at
             AND r.verification IN ('ok', 'unchecked')
        ) AS found
      ) ok
      LEFT JOIN LATERAL (
        SELECT r.verification FROM rotation_events r
         WHERE r.name = k.name AND r.config = k.config
           AND r.minted >= i.started_at
         ORDER BY r.minted DESC
         LIMIT 1
      ) latest ON true
      LEFT JOIN rotation_incident_switched_off s
        ON s.incident_id = k.incident_id AND s.name = k.name AND s.config = k.config
"""

# Each registered entry with its state.
_ENTRIES = f"""
    SELECT e.name, e.config, e.tier, e.handling, e.task_requested,
           {_STATE} AS state,
           s.switched_off_at, s.verdict AS switched_off_check
      FROM rotation_incident_entries k
      JOIN rotation_incident_entries e
        ON e.incident_id = k.incident_id AND e.name = k.name AND e.config = k.config
      JOIN rotation_incidents i ON i.id = k.incident_id
      {_STATE_JOINS}
     WHERE e.incident_id = CAST(:incident_id AS UUID)
"""


def _compromised(keys: str) -> str:
    """Each name and config in ``keys`` (a table of incident_id, name and
    config) with its state, whether or not the rotator has registered it."""
    return f"""
    SELECT k.name, k.config, CAST(k.incident_id AS TEXT) AS incident_id,
           i.started_at AS reported_at, i.reason, i.queued_at,
           {_STATE} AS state,
           s.switched_off_at, s.verdict AS switched_off_check
      FROM {keys} k
      JOIN rotation_incidents i ON i.id = k.incident_id
      LEFT JOIN rotation_incident_entries e
        ON e.incident_id = k.incident_id AND e.name = k.name AND e.config = k.config
      {_STATE_JOINS}
    """


# Every reported secret not yet rotated, oldest report first.
_OPEN_REPORTS = f"""
    SELECT * FROM ({_compromised("rotation_incident_reported")}) open
     WHERE state <> 'rotated'
     ORDER BY reported_at, incident_id, name, config DESC
"""
_ONE_ENTRY = _compromised(
    "(SELECT CAST(:incident_id AS UUID) AS incident_id, "
    "CAST(:name AS TEXT) AS name, CAST(:config AS TEXT) AS config)"
)

#: Held while a report is judged and recorded, so two reports of one secret
#: at once make one incident.
_REPORT_LOCK = "SELECT pg_advisory_xact_lock(hashtext('rotation-incident-report'))"


class IncidentNotFound(LookupError):
    """No incident has this id."""


class EntryNotFound(LookupError):
    """The incident has no entry for this name and config."""


class NotReported(ValueError):
    """An incident over named secrets was sent an entry it does not name."""


@dataclass(frozen=True)
class Report:
    """What reporting some secrets came to."""

    #: The incident made for the ones not already reported, else the oldest
    #: that covers any of them.
    incident_id: str
    started_at: datetime
    answers: list[ReportedEntryAnswer]
    #: The incidents to send the rotator: the new one, and any an earlier
    #: report recorded but could not send.
    to_queue: list[str]


async def start_incident(session: AsyncSession) -> tuple[str, datetime]:
    """Record a new incident; returns its id and start time.

    Committed before anything is queued, so the rotator can register the
    incident as soon as it receives it.
    """
    row = (
        await session.execute(
            text(
                "INSERT INTO rotation_incidents DEFAULT VALUES RETURNING id, started_at"
            )
        )
    ).one()
    await session.commit()
    return str(row.id), row.started_at


async def report(
    session: AsyncSession, entries: list[ReportedEntry], reason: str
) -> Report:
    """Record that ``entries`` leaked, in one new incident.

    One already reported and not yet rotated stays with its incident, so a
    report of only those makes none. Committed before anything is queued.
    """
    await session.execute(text(_REPORT_LOCK))
    open_now: dict[tuple[str, str], Any] = {}
    for row in await session.execute(text(_OPEN_REPORTS)):
        open_now.setdefault((row.name, row.config), row)
    covered = [
        open_now[key] for e in entries if (key := (e.name, e.config)) in open_now
    ]
    fresh = [e for e in entries if (e.name, e.config) not in open_now]
    if fresh:
        made = (
            await session.execute(
                text(
                    "INSERT INTO rotation_incidents (reason) VALUES (:reason) "
                    "RETURNING CAST(id AS TEXT) AS id, started_at"
                ),
                {"reason": reason},
            )
        ).one()
        for position, entry in enumerate(fresh):
            await session.execute(
                text(
                    "INSERT INTO rotation_incident_reported "
                    "(incident_id, name, config, position) VALUES "
                    "(CAST(:incident_id AS UUID), :name, :config, :position)"
                ),
                {"incident_id": made.id, "position": position, **entry.model_dump()},
            )
        incident_id, start = made.id, made.started_at
    else:
        oldest = min(covered, key=lambda row: row.reported_at)
        incident_id, start = oldest.incident_id, oldest.reported_at
    await session.commit()
    unsent = {row.incident_id for row in covered if row.queued_at is None}
    return Report(
        incident_id=incident_id,
        started_at=start,
        answers=[
            ReportedEntryAnswer(
                name=e.name,
                config=e.config,
                incident_id=known.incident_id if known else incident_id,
                already_reported=known is not None,
            )
            for e in entries
            for known in [open_now.get((e.name, e.config))]
        ],
        to_queue=sorted(unsent) + ([incident_id] if fresh else []),
    )


async def reported(
    session: AsyncSession, incident_id: str
) -> list[ReportedEntry] | None:
    """The secrets the incident names, or None when it covers every one."""
    rows = await session.execute(
        text(
            "SELECT name, config FROM rotation_incident_reported "
            "WHERE incident_id = CAST(:incident_id AS UUID) ORDER BY position"
        ),
        {"incident_id": incident_id},
    )
    return [ReportedEntry.model_validate(dict(row._mapping)) for row in rows] or None


async def mark_queued(session: AsyncSession, incident_id: str) -> None:
    """Record that the rotator has been sent the incident."""
    await session.execute(
        text(
            "UPDATE rotation_incidents SET queued_at = now() "
            "WHERE id = CAST(:incident_id AS UUID)"
        ),
        {"incident_id": incident_id},
    )
    await session.commit()


async def list_compromised(session: AsyncSession) -> list[CompromisedEntry]:
    """Every reported secret not yet rotated, oldest report first."""
    rows = await session.execute(text(_OPEN_REPORTS))
    return [_compromised_entry(row) for row in rows]


async def mark_switched_off(
    session: AsyncSession, incident_id: str, payload: RotationIncidentSwitchedOff
) -> CompromisedEntry:
    """Record that the entry was switched off at its provider.

    Marking it again keeps when it was first switched off, and a refusal
    once seen. Raises IncidentNotFound, or EntryNotFound for a secret the
    incident does not cover.
    """
    await started_at(session, incident_id)
    key = {"incident_id": incident_id, "name": payload.name, "config": payload.config}
    marked = (
        await session.execute(
            text(
                """
                INSERT INTO rotation_incident_switched_off AS s
                  (incident_id, name, config, verdict)
                SELECT CAST(:incident_id AS UUID), :name, :config, :verdict
                 WHERE EXISTS (
                   SELECT 1 FROM rotation_incident_reported
                    WHERE incident_id = CAST(:incident_id AS UUID)
                      AND name = :name AND config = :config
                 ) OR EXISTS (
                   SELECT 1 FROM rotation_incident_entries
                    WHERE incident_id = CAST(:incident_id AS UUID)
                      AND name = :name AND config = :config
                 )
                ON CONFLICT (incident_id, name, config) DO UPDATE SET
                  verdict = CASE WHEN s.verdict = 'refused' THEN s.verdict
                                 ELSE EXCLUDED.verdict END
                RETURNING s.name
                """
            ),
            {**key, "verdict": payload.check},
        )
    ).scalar_one_or_none()
    if marked is None:
        await session.rollback()
        raise EntryNotFound(f"{payload.name} in {payload.config}")
    await session.commit()
    return _compromised_entry((await session.execute(text(_ONE_ENTRY), key)).one())


def _compromised_entry(row: Any) -> CompromisedEntry:
    fields = {k: v for k, v in row._mapping.items() if k != "queued_at"}
    return CompromisedEntry.model_validate(fields)


async def started_at(session: AsyncSession, incident_id: str) -> datetime:
    """When the incident started. Raises IncidentNotFound."""
    value = (
        await session.execute(
            text(
                "SELECT started_at FROM rotation_incidents "
                "WHERE id = CAST(:incident_id AS UUID)"
            ),
            {"incident_id": incident_id},
        )
    ).scalar_one_or_none()
    if value is None:
        raise IncidentNotFound(incident_id)
    return value


async def register_entries(
    session: AsyncSession, incident_id: str, registration: RotationIncidentRegistration
) -> RotationIncident:
    """Register the incident's entries, replacing an earlier registration.

    An entry registered again keeps what is recorded for it (its task flag);
    an entry missing from the new list is dropped. Raises IncidentNotFound,
    or NotReported, with nothing registered, when the incident names its
    secrets and an entry is not one of them.
    """
    await started_at(session, incident_id)
    keys = [(entry.name, entry.config) for entry in registration.entries]
    named = await reported(session, incident_id)
    if named is not None:
        extra = [key for key in keys if key not in {(e.name, e.config) for e in named}]
        if extra:
            raise NotReported(f"{len(extra)} of {len(keys)} entries were not reported")
    await session.execute(
        text(
            """
            DELETE FROM rotation_incident_entries
             WHERE incident_id = CAST(:incident_id AS UUID)
               AND NOT ((name, config) IN (
                 SELECT * FROM unnest(CAST(:names AS TEXT[]), CAST(:configs AS TEXT[]))
               ))
            """
        ),
        {
            "incident_id": incident_id,
            "names": [name for name, _ in keys],
            "configs": [config for _, config in keys],
        },
    )
    for position, entry in enumerate(registration.entries):
        await session.execute(
            text(
                """
                INSERT INTO rotation_incident_entries
                  (incident_id, name, config, tier, handling, position)
                VALUES (CAST(:incident_id AS UUID), :name, :config, :tier,
                        :handling, :position)
                ON CONFLICT (incident_id, name, config) DO UPDATE SET
                  tier = EXCLUDED.tier,
                  handling = EXCLUDED.handling,
                  position = EXCLUDED.position
                """
            ),
            {"incident_id": incident_id, "position": position, **entry.model_dump()},
        )
    await session.commit()
    return await read_incident(session, incident_id)


async def mark_task_requested(
    session: AsyncSession, incident_id: str, name: str, config: RotationConfig
) -> RotationIncidentEntryStatus:
    """Record that the entry's board task has been asked for. Idempotent.

    Raises IncidentNotFound, or EntryNotFound for an entry not registered.
    """
    await started_at(session, incident_id)
    updated = (
        await session.execute(
            text(
                """
                UPDATE rotation_incident_entries SET task_requested = true
                 WHERE incident_id = CAST(:incident_id AS UUID)
                   AND name = :name AND config = :config
                RETURNING name
                """
            ),
            {"incident_id": incident_id, "name": name, "config": config},
        )
    ).scalar_one_or_none()
    if updated is None:
        await session.rollback()
        raise EntryNotFound(f"{name} in {config}")
    await session.commit()
    row = (
        await session.execute(
            text(_ENTRIES + " AND e.name = :name AND e.config = :config"),
            {"incident_id": incident_id, "name": name, "config": config},
        )
    ).one()
    return _status(row)


def _status(row: Any) -> RotationIncidentEntryStatus:
    return RotationIncidentEntryStatus.model_validate(dict(row._mapping))


def outstanding_order(
    entries: list[RotationIncidentEntryStatus],
) -> list[RotationIncidentEntryStatus]:
    """Every entry not rotated: failed first, then prd before dev, then by
    tier, then in registration order."""
    pending = [(i, e) for i, e in enumerate(entries) if e.state != "rotated"]
    pending.sort(
        key=lambda pair: (
            _OUTSTANDING_RANK[pair[1].state],
            _CONFIG_RANK[pair[1].config],
            pair[1].tier,
            pair[0],
        )
    )
    return [entry for _, entry in pending]


async def read_incident(session: AsyncSession, incident_id: str) -> RotationIncident:
    """The incident, each registered entry's state, and what is outstanding.

    Raises IncidentNotFound.
    """
    start = await started_at(session, incident_id)
    reason = (
        await session.execute(
            text(
                "SELECT reason FROM rotation_incidents "
                "WHERE id = CAST(:incident_id AS UUID)"
            ),
            {"incident_id": incident_id},
        )
    ).scalar_one()
    rows = await session.execute(
        text(_ENTRIES + " ORDER BY e.position"), {"incident_id": incident_id}
    )
    entries = [_status(row) for row in rows]
    return RotationIncident(
        incident_id=incident_id,
        started_at=start,
        entries=entries,
        outstanding=outstanding_order(entries),
        reason=reason,
    )
