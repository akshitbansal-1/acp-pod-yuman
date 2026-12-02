"""Full, level-triggered profile sync and exact-revision deploy selection."""
import logging

import yaml

from ops_copilot.db.jobs import Jobs
from ops_copilot.db.profiles import Profiles
from ops_copilot.db.store import Store
from ops_copilot.lint_config import check_service
from ops_copilot.profiles.models import ServiceProfile, parse_document
from ops_copilot.profiles.resolve import resolve

log = logging.getLogger(__name__)


class ProfileSync:
    def __init__(self, ctx, sources):
        self.ctx = ctx
        self.sources = sources
        self.index = {}

    async def validate(self, doc):
        document = {}
        try:
            raw = yaml.safe_load(doc.content)
            if isinstance(raw, dict):
                document = raw
            profile = parse_document(doc.content)
            if isinstance(profile, ServiceProfile):
                svc = resolve(profile, self.ctx.config.archetypes,
                              self.ctx.config.signals, self.ctx.config.local)
                prom = self.ctx.connectors.get("prometheus")
                if prom:
                    errors, warnings = await check_service(svc, prom)
                    for warning in warnings:
                        log.warning("profile: %s", warning)
                    return document, errors
            return document, []
        except (ValueError, TypeError, KeyError, yaml.YAMLError) as exc:
            return document, [str(exc)]

    async def prepare(self):
        prepared = []
        errors = []
        for name, source in self.sources.items():
            try:
                docs = await source.list_all()
                versions = []
                for doc in docs:
                    previous = await Profiles(self.ctx.store).by_hash(doc)
                    if previous:
                        versions.append((doc, previous["spec"], previous["errors"]))
                    else:
                        document, validation_errors = await self.validate(doc)
                        versions.append((doc, document, validation_errors))
                prepared.append((name, versions))
            except Exception as exc:
                # Connectors sanitize errors; never log headers or response bodies here.
                message = f"{name}: {type(exc).__name__}"
                log.error("profile_sync failed: %s; retry on next sync", message)
                errors.append(message)
        return prepared, errors

    async def persist(self, store, prepared):
        profiles = Profiles(store)
        for name, versions in prepared:
            for doc, document, errors in versions:
                await profiles.save(doc, document, errors)
            await profiles.remove_missing(name, [doc.path for doc, _, _ in versions])

    async def refresh(self):
        profiles = Profiles(self.ctx.store)
        latest = await profiles.latest()
        valid = await profiles.latest_valid()
        known_names = {(p["source"], p["path"]): p["name"] for p in valid
                       if p["kind"] == "ServiceProfile"}
        self.index = {}
        for row in latest:
            name = row["name"] if row["kind"] == "ServiceProfile" else None
            name = name or known_names.get((row["source"], row["path"]))
            if name:
                self.index[name] = row
        resolved, documents = {}, {}
        for row in valid:
            if row["kind"] == "ServiceProfile":
                svc = self.ctx.config._resolve(row["spec"])
                resolved[svc.name] = svc
                documents[svc.name] = row["spec"]
        self.ctx.config.profiles = documents
        self.ctx.config.resolved = resolved
        self.ctx.config.services = {n: {"name": n, "match": svc.match}
                                    for n, svc in resolved.items()}

    async def sync_once(self):
        prepared, errors = await self.prepare()
        async with self.ctx.store.pool.connection() as conn:
            store = Store(self.ctx.store.pool, conn)
            await store._exec("SELECT pg_advisory_xact_lock(hashtextextended('profile_sync',0))")
            await self.persist(store, prepared)
        await self.refresh()
        return errors

    async def run(self, job, owner):
        prepared, errors = await self.prepare()
        async with self.ctx.jobs.transaction(job, owner, complete=False) as store:
            if store is None:
                return
            await store._exec("SELECT pg_advisory_xact_lock(hashtextextended('profile_sync',0))")
            await self.persist(store, prepared)
            await Jobs(store).reschedule(job, 120, {"errors": errors})
        await self.refresh()
        if not errors:
            log.info("profile_sync succeeded: %s sources", len(prepared))

    async def for_deploy(self, event):
        # Refresh persisted state so another worker's sync is visible at intake too.
        await self.refresh()
        row = self.index.get(event.service)
        if row is None:
            return None, None, []
        ref = {"source": row["source"], "path": row["path"], "ref": row["ref"]}
        document, errors = row["spec"], row["errors"]
        if event.revision:
            try:
                doc = await self.sources[row["source"]].read_at(row["path"], event.revision)
                if doc is None:
                    raise ValueError("profile absent at revision")
                document, errors = await self.validate(doc)
                ref["ref"] = doc.ref
            except Exception:
                ref["note"] = "Profile at deploy revision unavailable; using latest synced profile"
        metadata = document.get("metadata")
        if (document.get("kind") != "ServiceProfile" or not isinstance(metadata, dict)
                or metadata.get("name") != event.service):
            errors = [*errors, "Profile kind/name does not match deployed service"]
        if errors:
            return None, ref, errors
        return resolve(document, self.ctx.config.archetypes, self.ctx.config.signals,
                       self.ctx.config.local), ref, []
