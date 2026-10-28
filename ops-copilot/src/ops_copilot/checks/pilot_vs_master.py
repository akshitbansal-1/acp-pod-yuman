import math

from ..models import CheckResult
from ..util.links import grafana_explore
from .base import RunContext


def by_track(vector: list[dict]) -> dict[str, float]:
    out = {}
    for s in vector:
        t, v = s["metric"].get("track"), float(s["value"][1])
        if t and not math.isnan(v):
            out[t] = v
    return out


def breached(bad: str, p: float, m: float, max_rel: float, min_abs: float) -> tuple[bool, float]:
    diff = p - m
    rel = diff / max(abs(m), 1e-9)
    direction = bad == "either" or (bad == "up" and diff > 0) or (bad == "down" and diff < 0)
    return direction and abs(rel) > max_rel and abs(diff) > min_abs, rel


class PilotVsMaster:
    """One round: compare each signal of the pilot track against the master track."""
    name = "pilot_vs_master"

    async def run(self, ctx: RunContext) -> CheckResult:
        svc, prom = ctx.service, ctx.connectors["prometheus"]
        rps = by_track(await prom.query(svc.traffic_query)).get("pilot")
        if rps is None or rps < svc.min_pilot_rps:
            return CheckResult(check=self.name, status="skip",
                               summary="insufficient pilot traffic",
                               data={"pilot_rps": rps, "signals": {}})
        data: dict = {"pilot_rps": rps, "signals": {}}
        evidence, worst = [], "pass"
        for name, sig in svc.signals.items():
            tracks = by_track(await prom.query(sig["query"]))
            p, m = tracks.get("pilot"), tracks.get("master")
            if p is None or m is None:
                data["signals"][name] = {"skipped": "missing pilot or master series"}
                continue
            hit, rel = breached(sig.get("bad", "either"), p, m,
                                sig["max_rel_change"], sig["min_abs_change"])
            data["signals"][name] = {"pilot": p, "master": m, "rel": rel, "breached": hit,
                                     "severity": sig.get("severity", "warning")}
            if hit:
                cmd = ("curl -s localhost:9090/api/v1/query "
                       f"--data-urlencode 'query={sig['query']}'")
                evidence.append(ctx.evidence(
                    "promql", f"{name}: pilot {p:.4g} vs master {m:.4g} ({rel:+.0%})",
                    link=grafana_explore(ctx.links, sig["query"]), command=cmd))
                if sig.get("severity") == "critical":
                    worst = "fail"
                elif worst != "fail":
                    worst = "warn"
        if all("skipped" in s for s in data["signals"].values()):
            return CheckResult(check=self.name, status="skip", summary="no comparable signals",
                               data=data)
        bad = [e.summary for e in evidence]
        summary = "; ".join(bad) if bad else "pilot within thresholds of master"
        return CheckResult(check=self.name, status=worst, summary=summary,
                           evidence=evidence, data=data)
