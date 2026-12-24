"""Declared machine principals — the source of truth for who the cogs are.

Adding a machine to the fleet is a code change here and nothing else. No
manual seeding, no database access, no script run against production. The
declaration below is reconciled into the principal store on every boot, so a
deploy is what applies it.

Revocation is a code change too: delete the entry, or remove a role from one,
and the next deploy takes the grant away. That is the point of declaring it
rather than seeding it — the grant lives in git, reviewable and reversible,
instead of in whatever state someone left the database in.

Two deliberate limits on what reconciliation touches:

  * Only machines. Human principals are backfilled from wcs_user_profiles and
    granted through the admin UI; a code deploy must never silently re-grant
    or revoke a person's access.

  * Only grants it made itself. Role rows carry ``granted_by``, and
    reconciliation only ever removes rows it wrote (``identity_registry``).
    A role granted by hand for a one-off is left alone rather than being
    quietly reverted by the next unrelated deploy.

Machines are declared by **name**, and the name is the whole identity. Each
holds an API key of its own, kept in deployment configuration, and presenting
that key is what proves the name. Nothing is asserted by the caller and
nothing has to be discovered at runtime, so every declared machine's principal
can exist before it ever makes a request.

Key material is never stored here or in the database. This file says which
machines exist and what they may do; configuration says what proves them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from identity.apikey import API_KEY_ISSUER, MachineKey
from identity.store import Issuer as IssuerRow
from identity.store import Principal as PrincipalRow
from identity.store import PrincipalRole
from identity.store import Role as RoleRow
from mini_app_polis.environment import is_production
from mini_app_polis.logger import LOG_FAILURE, LOG_WARNING, get_logger, with_log_prefix
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_log = get_logger()

#: Marks role grants this module owns. Reconciliation only removes these.
GRANTED_BY = "identity_registry"

#: Issuer recorded for key-authenticated machines. Humans keep the Clerk
#: issuer; the store is multi-issuer by design so both live in one table.
ISSUER_MACHINES = API_KEY_ISSUER


@dataclass(frozen=True)
class Machine:
    """One declared machine principal, identified by name.

    ``name`` is what the cog calls itself when it registers, and what it is
    called in this file, in logs, and in the audit trail. The Clerk subject is
    discovered at registration and never written here.
    """

    name: str
    roles: tuple[str, ...]
    notes: str = ""
    #: Keyed in development configuration only. In production its missing key
    #: is the intended state, so it is not reported as a missing secret.
    development_only: bool = False
    #: The task sources this machine owns on the board. It may ask for tasks
    #: only under these sources (POST /v1/tasks), and update only tasks whose
    #: external_id starts with one of them and a dot (POST /v1/tasks/updates).
    task_sources: tuple[str, ...] = ()

    @property
    def key_env_var(self) -> str:
        """Environment variable holding this machine's key.

        Derived from the name so there is one convention rather than a second
        thing to declare and keep in step: ``watcher-cog`` -> ``WATCHER_COG_API_KEY``.
        """
        return f"{self.name.upper().replace('-', '_')}_API_KEY"

    @property
    def previous_key_env_var(self) -> str:
        """Environment variable holding the key being rotated out, if any.

        Set only while a rotation overlaps: the new key goes in
        ``key_env_var``, the old one here, and either proves the machine
        until the old one is retired. ``watcher-cog`` ->
        ``WATCHER_COG_API_KEY_PREVIOUS``.
        """
        return f"{self.key_env_var}_PREVIOUS"


# ---------------------------------------------------------------------------
# The fleet. Add a machine by adding an entry.
# ---------------------------------------------------------------------------

MACHINES: tuple[Machine, ...] = (
    # Every fleet machine holds "notifier" (owner-console and claude-session,
    # keys used from the owner's own machine, are the exceptions, and so is
    # reviewer, which reports on the pull request it reviews). Its one scope, notify.messages.send,
    # posts a message to a Discord channel and does nothing else — it reads
    # nothing, writes to no table, and grants no one anything. A cog that
    # cannot say "I failed" is a cog whose failures are found later than they
    # need to be, and making that conditional on remembering to add a role
    # here is the kind of friction that ends with the notification never being
    # added. Least privilege is about what a leaked key can do; this one can
    # embarrass the channel.
    # deejay-cog's two successors (ecosystem-standards ADR-0020), which run
    # its deejay functions now. Each holds only what its side of deejay-cog
    # called; neither holds catalog-ingest, whose catalog.tracks.write no
    # route of theirs needs.
    Machine(
        name="music-history-cog",
        roles=("set-history-writer", "notifier"),
        notes=(
            "POST /v1/ingest, /v1/spotify/playlists, /v1/tidal/playlists, "
            "/v1/sets/{id}/publishing, /v1/swingstation/stats "
            "(catalog.sets.write), "
            "/v1/live-plays (catalog.plays.write), /v1/notify (run reports)."
        ),
    ),
    Machine(
        name="music-catalog-cog",
        roles=("catalog-library", "catalog-lookup", "deejay-trigger", "notifier"),
        notes=(
            "/v1/catalog/library/* and POST /v1/catalog/display, "
            "/v1/catalog/{id}/fill-up (the library registry, reconcile and "
            "fingerprinting); POST /v1/catalog/lookup; POST /v1/deejay/runs "
            "(a new-music run queues its own follow-up); POST /v1/notify."
        ),
    ),
    Machine(
        name="transcription-cog",
        roles=(
            "wcs-writer",
            "pipeline-writer",
            "task-requester",
            "transcription-claim-releaser",
            "notifier",
        ),
        notes=(
            "POST /v1/wcs/sources, /v1/wcs/transcripts, /v1/evaluations, "
            "/v1/tasks (a voice note's task), "
            "/v1/transcription/runs/claims/release (a file it moved out)."
        ),
        task_sources=("voicenote",),
    ),
    Machine(
        name="evaluator-cog",
        roles=("pipeline-writer", "catalog-ingest", "wcs-writer", "notifier"),
        notes="POST /v1/evaluations, /v1/catalog, /v1/wcs/admin/notes.",
    ),
    Machine(
        name="wiki-curator-cog",
        roles=("corpus-reader", "wiki-writer", "pipeline-writer", "notifier"),
        notes=(
            "GET /v1/wcs/wiki/export (full corpus, unfiltered), GET and POST "
            "/v1/wcs/wiki/state/* (its own state), POST /v1/evaluations. "
            "Reads everything, but reading is not admin: no wcs.grants.write."
        ),
    ),
    # The identity for notifications that belong to no cog — a shell script, a
    # local one-off, a GitHub Action. It exists so those do not have to borrow
    # a cog's key, which would attribute the message to the wrong caller and
    # hand a scratch script that cog's write scopes.
    Machine(
        name="ops-notifier",
        roles=("notifier",),
        notes="POST /v1/notify. Ad-hoc Discord messages from scripts and one-offs.",
    ),
    # The identity a repository's CI presents when it asks for an evaluation
    # on release. Its key is an organisation-level GitHub secret, readable by
    # every repository in the fleet — so it holds exactly one scope,
    # evaluations.runs.create, and cannot write a finding. A leaked CI key can
    # cause work to happen; it cannot forge the result of that work, which is
    # the distinction worth keeping.
    #
    # The same scope covers /runs, /fleet and /introspection. A separate
    # one would suggest a
    # boundary that does not exist: every repository holds this key, so a
    # sweep-only scope would be held by every caller that can already ask for
    # its own evaluation. What limits who sweeps is which workflows pass
    # scope: fleet, in mini-app-polis/.github.
    Machine(
        name="ci-validator",
        roles=("evaluation-trigger", "notifier"),
        notes=(
            "POST /v1/evaluations/runs from a repository's release job, and "
            "/v1/evaluations/fleet from ecosystem-standards and evaluator-cog."
        ),
    ),
    # ecosystem-standards publishes the compiled rule catalog when
    # semantic-release cuts a version. It is the one machine whose key is a
    # repository-level GitHub secret rather than an organisation-level one:
    # every repo's CI holds a credential for asking that its own repo be
    # evaluated, and a key that could also rewrite the rubric would erase the
    # difference between those two requests. Declared as its own machine so
    # the audit trail names which principal published a version, rather than
    # recording that some CI job did.
    Machine(
        name="ecosystem-standards",
        roles=("standards-publisher", "notifier"),
        notes="POST /v1/standards/catalog from the release job.",
    ),
    # wiki-curator-cog's CI, after it deploys the worker: a release can change
    # how pages are built without changing the curator's state, so it asks
    # for one rebuild of every page. Its key is a repository-level
    # GitHub secret on wiki-curator-cog, like ecosystem-standards', and its
    # role holds only wcs.wiki.operate: free operations, no model calls, no
    # state writes, no corpus reads.
    Machine(
        name="wiki-curator-deploy",
        roles=("wiki-operator", "notifier"),
        notes="POST /v1/wcs/wiki/admin/jobs (rebuild_every_page) from the deploy job.",
    ),
    # task-manager-cog's sweep-now workflow, run by hand from the Actions
    # tab, asks for a sweep of the board now. Its key is a repository-level
    # GitHub secret on task-manager-cog (TASK_MANAGER_SWEEP_API_KEY), like
    # wiki-curator-deploy's, and it holds sweep-requester and nothing else of
    # the board's: it cannot ask for, comment on, move or read a task. A
    # sweep asked for this way is held to every switch and spending cap the
    # scheduled one is.
    Machine(
        name="task-manager-sweep",
        roles=("sweep-requester", "notifier"),
        notes="POST /v1/tasks/sweeps from task-manager-cog's sweep-now workflow.",
    ),
    # task-manager-cog is the one writer to the task board, which is Asana,
    # reached with its own token. Through this API it writes run reports,
    # keeps its refining records between sweeps, and records the agent runs
    # it dispatches, and reports the id it minted for each task request. It
    # asks for no tasks itself, so it does not hold
    # task-requester.
    Machine(
        name="task-manager-cog",
        roles=(
            "pipeline-writer",
            "notifier",
            "task-refiner",
            "agent-dispatcher",
            "task-minter",
        ),
        notes=(
            "POST /v1/evaluations, /v1/notify (run reports); GET and POST "
            "/v1/tasks/refinings (refining records); POST "
            "/v1/tasks/refinings/jobs (sending a task for refining); GET and "
            "POST /v1/tasks/agent-runs, GET /v1/tasks/agent-runs/spend, POST "
            "/v1/tasks/agent-runs/failures (agent runs); POST "
            "/v1/tasks/requests/minted (the id minted for a task request)."
        ),
    ),
    # task-agent is the agent's GitHub Actions workflow. Its key is an org
    # secret visible only to the repositories the agent may change, and it
    # is used only by the workflow's last step, never by the model. Beyond
    # notifier, which every machine holds, it may post a run's result and
    # nothing else.
    Machine(
        name="task-agent",
        roles=("agent-reporter", "notifier"),
        notes="POST /v1/tasks/agent-runs/results (a run's result).",
    ),
    # reviewer is the pull request reviewer's workflow in .github
    # (ecosystem-standards ADR-0019). Its key is an organization secret,
    # REVIEWER_API_KEY. It records each review and command run and reads the
    # month's spend, which caps it, and a pull request's last reviewed
    # commit. It records its reviews of existing code the same way (ADR-0021
    # there), reads their results back, and files each as one board task, so
    # it owns the codebase-review source and holds task-filer, which can ask
    # for a task and nothing else. Not notifier: a run it skips is reported
    # on the pull request and in its record.
    Machine(
        name="reviewer",
        roles=("code-reviewer", "task-filer"),
        notes=(
            "POST /v1/reviews/runs (a run's record); GET /v1/reviews/spend, "
            "/v1/reviews/last-reviewed-commit, /v1/reviews/codebase and "
            "/v1/reviews/codebase/{scope}; POST /v1/tasks (a codebase review)."
        ),
        task_sources=("codebase-review",),
    ),
    # task-refiner-cog reads a task and the code it names, and proposes what
    # the task should say. It hands the proposal back through this API and
    # never writes to the board. It records each paid run and reads the
    # month's spend, which caps it, and reports a run the cap stopped.
    Machine(
        name="task-refiner-cog",
        roles=("task-refiner", "pipeline-writer", "notifier"),
        notes=(
            "POST /v1/tasks/refinings/proposals, /v1/tasks/refinings/runs, "
            "/v1/tasks/refinings/claims, /v1/tasks/refinings/claims/release and "
            "/v1/tasks/refinings/budget-spent; "
            "GET /v1/tasks/refinings/spend; POST /v1/evaluations, /v1/notify "
            "(run reports)."
        ),
    ),
    # watcher-cog polls Drive and turns a change in a watched folder into a
    # run of the cog that owns it by asking the API, which enqueues onto
    # that cog's queue. One trigger role per downstream cog, so a watcher
    # key can start exactly the work watcher starts and nothing else. Its
    # scheduled jobs ask for the API's quiet sweep of dependency faults,
    # which can close a 502-504 Issue that has gone quiet and nothing more.
    Machine(
        name="watcher-cog",
        roles=(
            "deejay-trigger",
            "transcription-trigger",
            "fault-sweeper",
            "notifier",
        ),
        notes=(
            "Polls Drive. POST /v1/deejay/runs, /v1/transcription/runs, "
            "/v1/signals/api-faults/quiet-sweep, /v1/notify."
        ),
    ),
    # db-ops runs Postgres operations for both production databases as
    # Railway cron services: db-backup's nightly dumps now, the poller and the
    # restore drills next. It reads and writes nothing through this API; the
    # key exists so each run can report itself to the runs channel under its
    # own name rather than borrowing a cog's.
    Machine(
        name="db-ops",
        roles=("notifier",),
        notes="POST /v1/notify. Run reports from db-backup, db-poller and db-drill.",
    ),
    # rotator-cog rotates the fleet's secrets in Doppler, on a schedule and
    # on demand, and records each rotation here: the events are the only
    # record, and its daily sweep reads the latest per secret and config to
    # decide what is due. A secret it cannot rotate itself becomes one task
    # on the board, asked for through /v1/tasks. It writes the record of a
    # rotation, never a secret value, and cannot start a rotation through
    # this API. For an incident the owner declared, it registers the
    # incident's entries and marks their tasks, and reads where it stands.
    Machine(
        name="rotator-cog",
        roles=("secrets-rotator", "task-requester", "notifier"),
        notes=(
            "GET and POST /v1/secrets/rotation-events (the rotation record); "
            "POST /v1/secrets/rotation-incidents/{id}/entries and "
            "/task-requested, GET /v1/secrets/rotation-incidents/{id} (an "
            "incident it is expanding); "
            "POST /v1/tasks (a manual secret that is due) and /v1/tasks/updates "
            "(that task, once the secret is rotated); POST /v1/notify."
        ),
        task_sources=("secret-rotation",),
    ),
    # The key the owner's local scripts use: rotator-cog's rotate.py, run by
    # hand for a rotation the owner does himself, records that rotation here;
    # and a reviewed catalog correction, run by the owner, edits entries as
    # his catalog editor does; and the owner asks for a deejay run now
    # instead of waiting for its schedule; and he sets a feature flag, such
    # as an unlisted page's content, from the command line; and he reports a
    # leaked secret by name, which rotates that one alone (an incident over
    # every secret stays with his sign-in). It holds those five roles and
    # nothing else, not even notifier: a script on the owner's machine has no
    # run report to post, and a key that leaves the fleet's hosts should be
    # able to do as little as its jobs need.
    Machine(
        name="owner-console",
        roles=(
            "secrets-rotator",
            "catalog-editor",
            "deejay-trigger",
            "flag-editor",
            "compromise-reporter",
        ),
        notes=(
            "GET and POST /v1/secrets/rotation-events, from the owner's local "
            "scripts (rotator-cog's rotate.py); PATCH /v1/catalog/{id}, from a "
            "catalog correction the owner runs; POST /v1/deejay/runs, a run "
            "the owner asks for; PATCH /v1/flags/{name}, a flag or page "
            "content the owner sets; POST /v1/secrets/rotation-incidents "
            "naming the secrets that leaked, /{id}/switched-off, and GET "
            "/v1/secrets/compromised."
        ),
    ),
    # The owner's phone and Mac Shortcut that logs a song heard (Shazam's
    # recognition, posted as a sighting). It holds sightings-logger, which
    # records a sighting and does nothing else: a lost phone can add songs
    # to the discovery list, and no more. Like owner-console it holds no
    # notifier; it is used from the owner's own devices.
    Machine(
        name="song-logger",
        roles=("sightings-logger",),
        notes="POST /v1/discovery/sightings, from the owner's song-logging Shortcut.",
    ),
    # A Claude session working with the owner files the board's manual tasks
    # (MINI-) here rather than in Asana, so task-manager-cog mints their ids
    # like any other source's. It owns the manual source and no other, and
    # holds task-filer, which can ask for a task and do nothing else: it
    # cannot comment on, move or read one. It also holds sweep-requester, so
    # the owner can ask for a sweep of the board now (request-sweep); a sweep
    # is held to every switch and spending cap the scheduled one is. Like
    # owner-console it holds no notifier; a session has no run report to
    # post.
    Machine(
        name="claude-session",
        roles=("task-filer", "sweep-requester"),
        notes=(
            "POST /v1/tasks (a manual task, from a Claude session); POST "
            "/v1/tasks/sweeps (a sweep of the board now)."
        ),
        task_sources=("manual",),
    ),
    # The infra apply job files a task when an apply fails or drifts. It owns
    # the infra-apply source and no other, and holds task-filer, which can ask
    # for a task and do nothing else. No notifier: a task is its only report.
    Machine(
        name="infra-apply",
        roles=("task-filer",),
        notes="POST /v1/tasks (a task for a failed or drifted apply).",
        task_sources=("infra-apply",),
    ),
    # The contract suite in common-python-utils (ecosystem-standards ADR-0012, TEST-016) calls the
    # endpoints the fleet calls, as the fleet does, against the development
    # API. Its key is set in development configuration only (CD-033), so in
    # production this machine is declared and cannot authenticate. That is
    # the whole guard, and it is the right one: the declaration is the same
    # everywhere, and the environment decides what proves it.
    #
    # Existing roles rather than a role of its own. Each is what a cog already
    # holds for the same endpoints, so the suite calls them with the scopes
    # the fleet really has, and a scope change there is a change here too.
    # No trigger roles: development has no queues, so the run endpoints are
    # in the suite's not-exercised list and it has no need to call them.
    Machine(
        name="contract-suite",
        roles=(
            "catalog-ingest",
            "wcs-writer",
            "corpus-reader",
            "wiki-writer",
            "pipeline-writer",
            "notifier",
        ),
        notes=(
            "Development only. The catalog in mini_app_polis.api.contract: "
            "POST /v1/ingest, /v1/live-plays, /v1/spotify/playlists, "
            "/v1/wcs/transcripts, /v1/wcs/sources, /v1/evaluations, /v1/notify; "
            "GET /v1/wcs/wiki/export, /v1/evaluations; GET and POST "
            "/v1/wcs/wiki/state/*."
        ),
        development_only=True,
    ),
)


def task_sources_for(name: str) -> frozenset[str]:
    """The task sources the machine named ``name`` owns; empty if none or unknown."""
    for machine in MACHINES:
        if machine.name == name:
            return frozenset(machine.task_sources)
    return frozenset()


def machine_keys(env: Mapping[str, str]) -> list[MachineKey]:
    """Read each declared machine's key from configuration.

    A machine whose variable is absent or blank yields no key, so it simply
    cannot authenticate. That is the safe reading of a missing secret: the
    alternative — treating it as an empty key — would match a caller sending
    nothing at all.

    Machines declared with no roles are still given keys. A principal that can
    do nothing is the right state for a caller that asks for nothing, and it
    means the identity exists the moment that changes.

    A missing key is logged as a warning, except a development-only machine's
    in production: there it is the guard working, and warning on every boot
    would teach the reader to skip the line a real missing secret shows up on.

    The previous key, read from ``previous_key_env_var``, is accepted beside
    the current one while a rotation overlaps. Absent or blank means there is
    none, and the machine is proven by its current key alone. A previous key
    without a current one proves nothing: the current key is added before the
    old one is retired, so its absence is a missing secret, not a rotation.
    """
    keys: list[MachineKey] = []
    production = is_production()
    for machine in MACHINES:
        value = (env.get(machine.key_env_var) or "").strip()
        previous = (env.get(machine.previous_key_env_var) or "").strip()
        if value:
            keys.append(
                MachineKey(name=machine.name, key=value, previous=previous or None)
            )
        elif machine.development_only and production:
            continue
        else:
            _log.warning(
                with_log_prefix(
                    LOG_WARNING,
                    f"[identity] {machine.name} has no {machine.key_env_var}; "
                    "it cannot authenticate",
                )
            )
    return keys


def declared(name: str) -> Machine | None:
    """The declared machine with this name, or None if it is not declared.

    Registration consults this: a caller may only claim a name that already
    appears in the file, so registering can never invent a principal the fleet
    did not intend to have.
    """
    for machine in MACHINES:
        if machine.name == name:
            return machine
    return None


async def reconcile(session: AsyncSession) -> dict[str, int]:
    """Make the store match the declaration. Idempotent, runs on every boot.

    With named keys a machine's identity is knowable from this file alone —
    the name *is* the subject — so principals are created here rather than
    discovered when a cog first calls. Every declared machine exists before it
    makes a request, and there is no first-request special case to get wrong.

    Only machines are touched, and only grants this module made itself. A
    role granted by hand for a one-off survives; a person's access is never
    altered by a deploy.

    Never raises into startup: failing to grant is already fail-closed, since
    an ungranted principal is denied by the ordinary authorization path.
    """
    created = granted = revoked = 0
    by_name = {m.name: m for m in MACHINES}

    known_roles = set((await session.execute(select(RoleRow.name))).scalars().all())

    if MACHINES:
        issuer = (
            (
                await session.execute(
                    select(IssuerRow).where(IssuerRow.issuer == ISSUER_MACHINES)
                )
            )
            .scalars()
            .first()
        )
        if issuer is None:
            _log.error(
                with_log_prefix(
                    LOG_FAILURE,
                    f"[identity] issuer {ISSUER_MACHINES!r} is missing; "
                    "run the migration that adds it",
                )
            )
            return {"created": 0, "granted": 0, "revoked": 0}

    for machine in MACHINES:
        missing = set(machine.roles) - known_roles
        if missing:
            # Refuse rather than create: the role vocabulary comes from a
            # migration, and inventing one here would let a typo mint a role
            # that grants nothing and looks correct in the file.
            _log.error(
                with_log_prefix(
                    LOG_FAILURE,
                    f"[identity] {machine.name} declares unknown role(s) "
                    f"{sorted(missing)}; skipping",
                )
            )
            continue

        row = (
            (
                await session.execute(
                    select(PrincipalRow).where(
                        PrincipalRow.issuer == ISSUER_MACHINES,
                        PrincipalRow.subject == machine.name,
                    )
                )
            )
            .scalars()
            .first()
        )

        if row is None:
            row = PrincipalRow(
                kind="machine",
                issuer=ISSUER_MACHINES,
                subject=machine.name,
                display_name=machine.name,
            )
            session.add(row)
            await session.flush()
            created += 1

        current = {
            name: by
            for name, by in (
                await session.execute(
                    select(PrincipalRole.role_name, PrincipalRole.granted_by).where(
                        PrincipalRole.principal_id == row.id
                    )
                )
            ).all()
        }

        for name in set(machine.roles) - set(current):
            session.add(
                PrincipalRole(
                    principal_id=row.id, role_name=name, granted_by=GRANTED_BY
                )
            )
            granted += 1

        for name, granted_by in current.items():
            if name not in machine.roles and granted_by == GRANTED_BY:
                stale = (
                    (
                        await session.execute(
                            select(PrincipalRole).where(
                                PrincipalRole.principal_id == row.id,
                                PrincipalRole.role_name == name,
                            )
                        )
                    )
                    .scalars()
                    .first()
                )
                if stale is not None:
                    await session.delete(stale)
                    revoked += 1

    # A machine removed from the file loses the roles this module gave it. The
    # principal row is left in place so the audit trail still resolves.
    for row in (
        (
            await session.execute(
                select(PrincipalRow).where(
                    PrincipalRow.kind == "machine",
                    PrincipalRow.issuer == ISSUER_MACHINES,
                )
            )
        )
        .scalars()
        .all()
    ):
        if row.subject in by_name:
            continue
        for stale in (
            (
                await session.execute(
                    select(PrincipalRole).where(
                        PrincipalRole.principal_id == row.id,
                        PrincipalRole.granted_by == GRANTED_BY,
                    )
                )
            )
            .scalars()
            .all()
        ):
            await session.delete(stale)
            revoked += 1

    await session.commit()
    return {"created": created, "granted": granted, "revoked": revoked}
