import httpx
import pytest
import respx

from ops_copilot.connectors.alertmanager import AlertmanagerConnector
from ops_copilot.connectors.prometheus import PrometheusConnector

PROM = "http://prom:9090"


@respx.mock
async def test_prometheus_query_and_health():
    respx.get(f"{PROM}/api/v1/query").mock(return_value=httpx.Response(200, json={
        "status": "success",
        "data": {"result": [{"metric": {"track": "pilot"}, "value": [1, "2"]}]}}))
    respx.get(f"{PROM}/-/ready").mock(return_value=httpx.Response(200))
    c = PrometheusConnector({"url": PROM})
    assert (await c.query("up"))[0]["metric"]["track"] == "pilot"
    assert await c.healthcheck() == (True, "HTTP 200")


@respx.mock
async def test_prometheus_error_status_raises_and_health_fails():
    respx.get(f"{PROM}/api/v1/query").mock(
        return_value=httpx.Response(200, json={"status": "error"}))
    respx.get(f"{PROM}/-/ready").mock(side_effect=httpx.ConnectError("down"))
    c = PrometheusConnector({"url": PROM})
    with pytest.raises(RuntimeError):
        await c.query("up")
    ok, detail = await c.healthcheck()
    assert not ok and "down" in detail


@respx.mock
async def test_alertmanager_active_alerts():
    respx.get("http://am:9093/api/v2/alerts").mock(
        return_value=httpx.Response(200, json=[{"labels": {"alertname": "X"}}]))
    c = AlertmanagerConnector({"url": "http://am:9093"})
    assert (await c.active_alerts())[0]["labels"]["alertname"] == "X"
