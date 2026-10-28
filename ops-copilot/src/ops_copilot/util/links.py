import json
from urllib.parse import quote


def grafana_explore(links: dict, promql: str, minutes: int = 30) -> str:
    base = links.get("grafana", "http://localhost:3000")
    left = {"datasource": "prometheus", "queries": [{"refId": "A", "expr": promql}],
            "range": {"from": f"now-{minutes}m", "to": "now"}}
    return f"{base}/explore?left={quote(json.dumps(left))}"


def discover_link(links: dict, kuery: str, minutes: int = 60) -> str:
    """OpenSearch Dashboards Discover on the `logs` index pattern (make logs-setup)."""
    base = links.get("dashboards", "http://localhost:5601")
    q = quote(kuery.replace("'", "\\'"), safe="")
    return (f"{base}/app/data-explorer/discover#?_a=(discover:(columns:!(_source)),"
            "metadata:(indexPattern:logs,view:discover))"
            f"&_g=(time:(from:now-{minutes}m,to:now))"
            f"&_q=(query:(language:kuery,query:'{q}'))")
