from datetime import datetime

import httpx

from ..util.redact import redact


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class OpenSearchConnector:
    """Read-only log search (also works against Elasticsearch). Only depends on the index
    pattern and the field names Fluent Bit produces; `msg` is redacted before returning."""

    def __init__(self, cfg: dict):
        self.url = cfg["url"].rstrip("/")
        self.index = cfg.get("index", "logs-*")

    async def _post(self, path: str, body: dict) -> dict:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(f"{self.url}{path}", json=body)
            r.raise_for_status()
            return r.json()

    async def error_docs(self, match: dict, since: datetime, until: datetime | None = None,
                         track: str | None = None, size: int = 500) -> tuple[list[dict], int]:
        """ERROR docs of one service, newest first. Returns (docs, total hits)."""
        flt = [
            {"match_phrase": {"level": "ERROR"}},
            {"match_phrase": {"kubernetes.namespace_name": match["namespace"]}},
            {"match_phrase": {"kubernetes.labels.app": match["app"]}},
            {"range": {"@timestamp": {"gte": _iso(since),
                                      **({"lte": _iso(until)} if until else {})}}},
        ]
        if track:
            flt.append({"match_phrase": {"kubernetes.labels.track": track}})
        body = {"size": size, "track_total_hits": True, "sort": [{"@timestamp": "desc"}],
                "_source": ["msg", "@timestamp", "kubernetes.pod_name", "kubernetes.labels.track"],
                "query": {"bool": {"filter": flt}}}
        res = await self._post(f"/{self.index}/_search", body)
        docs = []
        for h in res["hits"]["hits"]:
            s = h["_source"]
            docs.append({"ts": s.get("@timestamp"), "msg": redact(str(s.get("msg", ""))),
                         "track": s.get("kubernetes", {}).get("labels", {}).get("track")})
        return docs, res["hits"]["total"]["value"]

    async def search_docs(self, match: dict, since: datetime, text: str = "", level: str = "",
                          size: int = 200) -> tuple[list[dict], int]:
        """Docs of one service, newest first, optionally filtered by level and a phrase in
        `msg`. Returns (docs, total hits); `msg` is redacted."""
        flt = [
            {"match_phrase": {"kubernetes.namespace_name": match["namespace"]}},
            {"match_phrase": {"kubernetes.labels.app": match["app"]}},
            {"range": {"@timestamp": {"gte": _iso(since)}}},
        ]
        if level:
            flt.append({"match_phrase": {"level": level.upper()}})
        if text:
            flt.append({"match_phrase": {"msg": text}})
        body = {"size": size, "track_total_hits": True, "sort": [{"@timestamp": "desc"}],
                "_source": ["msg", "@timestamp", "kubernetes.labels.track"],
                "query": {"bool": {"filter": flt}}}
        res = await self._post(f"/{self.index}/_search", body)
        docs = []
        for h in res["hits"]["hits"]:
            s = h["_source"]
            docs.append({"ts": s.get("@timestamp"), "msg": redact(str(s.get("msg", ""))),
                         "track": s.get("kubernetes", {}).get("labels", {}).get("track")})
        return docs, res["hits"]["total"]["value"]

    async def healthcheck(self) -> tuple[bool, str]:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(f"{self.url}/_cluster/health")
            status = r.json().get("status")
            return r.status_code == 200 and status != "red", f"status={status}"
        except Exception as e:
            return False, str(e)
