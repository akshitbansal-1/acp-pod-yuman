"""Versioned profile documents; invalid latest versions remain visible to deploys."""
import hashlib

from psycopg.types.json import Jsonb


class Profiles:
    def __init__(self, store):
        self.store = store

    async def save(self, doc, document: dict, errors: list[str]) -> dict:
        digest = hashlib.sha256(doc.content.encode()).hexdigest()
        kind = document.get("kind")
        if not isinstance(kind, str):
            kind = "ServiceProfile"
        metadata = document.get("metadata")
        name = metadata.get("name") if isinstance(metadata, dict) else None
        if not isinstance(name, str):
            name = None
        await self.store._exec(
            "UPDATE profiles SET is_latest=false WHERE source=%s AND path=%s",
            (doc.source, doc.path))
        rows = await self.store._exec(
            "INSERT INTO profiles(kind,name,source,path,ref,content_hash,spec,valid,errors) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT(source,path,content_hash) DO UPDATE SET "
            "ref=excluded.ref,is_latest=true,loaded_at=now() RETURNING *",
            (kind, name, doc.source, doc.path, doc.ref,
             digest, Jsonb(document), not errors, Jsonb(errors)))
        return rows[0]

    async def by_hash(self, doc):
        rows = await self.store._exec(
            "SELECT * FROM profiles WHERE source=%s AND path=%s AND content_hash=%s",
            (doc.source, doc.path, hashlib.sha256(doc.content.encode()).hexdigest()))
        return rows[0] if rows else None

    async def remove_missing(self, source: str, paths: list[str]):
        await self.store._exec(
            "UPDATE profiles SET is_latest=false WHERE source=%s AND NOT(path=ANY(%s))",
            (source, paths))

    async def latest(self):
        return await self.store._exec("SELECT * FROM profiles WHERE is_latest ORDER BY id")

    async def latest_valid(self):
        # A present invalid version does not erase the previous valid match block.
        return await self.store._exec(
            "SELECT DISTINCT ON (p.source,p.path) p.* FROM profiles p "
            "WHERE p.valid AND EXISTS(SELECT 1 FROM profiles current "
            "WHERE current.source=p.source AND current.path=p.path AND current.is_latest) "
            "ORDER BY p.source,p.path,p.loaded_at DESC,p.id DESC")
