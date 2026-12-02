import base64
import logging

import httpx
import pytest
import respx

from ops_copilot.connectors.github import GitHubConnector
from ops_copilot.profiles.sources.base import ProfileDoc, matches_path
from ops_copilot.profiles.sources.gitea_repo import GiteaRepoSource
from ops_copilot.profiles.sources.github_repo import GitHubRepoSource

PATH = "apps/test/ops-profile.yaml"
CONTENT = "kind: ServiceProfile\n"
SHA = "a" * 40


def file_response(content=CONTENT):
    return httpx.Response(200, json={
        "encoding": "base64", "content": base64.b64encode(content.encode()).decode()})


@pytest.mark.parametrize("path,pattern,expected", [
    (PATH, "apps/*/ops-profile.yaml", True),
    ("apps/nested/test/ops-profile.yaml", "apps/*/ops-profile.yaml", False),
    (PATH, "**/ops-profile.yaml", True),
    ("ops-profile.yaml", "**/ops-profile.yaml", True),
    ("apps/nested/test/ops-profile.yaml", "**/ops-profile.yaml", True),
    ("some/apps/test/ops-profile.yaml", "apps/*/ops-profile.yaml", False),
])
def test_profile_globs_are_anchored_and_recursive(path, pattern, expected):
    assert matches_path(path, [pattern]) is expected


@pytest.mark.parametrize("host", ["gitea", "github"])
@respx.mock
async def test_sources_pin_listing_and_files_to_commit(host, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    url = "http://gitea" if host == "gitea" else "https://api.github.com"
    base = url + ("/api/v1" if host == "gitea" else "") + "/repos/ops/gitops"
    commit_path = "/git/commits/" if host == "gitea" else "/commits/"
    respx.get(base + commit_path + "main").respond(200, json={"sha": SHA})
    respx.get(base + "/git/trees/" + SHA).respond(200, json={"tree": [
        {"path": PATH, "type": "blob"},
        {"path": "apps/test/pilot/deployment.yaml", "type": "blob"},
        {"path": "apps/test", "type": "tree"}], "truncated": False})
    route = respx.get(base + "/contents/" + PATH, params={"ref": SHA}).mock(
        return_value=file_response())
    cls = GiteaRepoSource if host == "gitea" else GitHubRepoSource
    source = cls({"name": "gitops", "repo": "ops/gitops", "url": url,
                  "paths": ["apps/*/ops-profile.yaml"]})
    assert await source.list_all() == [ProfileDoc("gitops", PATH, SHA, CONTENT)]
    assert route.call_count == 1
    if host == "github":
        assert route.calls[0].request.headers["Authorization"] == "Bearer test-token"
        assert all("test-token" not in str(call.request.url) for call in respx.calls)


@pytest.mark.parametrize("host", ["gitea", "github"])
@respx.mock
async def test_read_at_hit_missing_file_and_unknown_ref(host):
    url = "http://gitea" if host == "gitea" else "https://api.github.com"
    base = url + ("/api/v1" if host == "gitea" else "") + "/repos/ops/gitops"
    commit_path = "/git/commits/" if host == "gitea" else "/commits/"
    respx.get(base + commit_path + SHA).respond(200, json={"sha": SHA})
    route = respx.get(base + "/contents/" + PATH, params={"ref": SHA}).mock(
        return_value=file_response())
    cls = GiteaRepoSource if host == "gitea" else GitHubRepoSource
    source = cls({"name": "gitops", "repo": "ops/gitops", "url": url,
                  "paths": ["apps/*/ops-profile.yaml"]})
    assert await source.read_at(PATH, SHA) == ProfileDoc("gitops", PATH, SHA, CONTENT)
    route.respond(404)
    assert await source.read_at(PATH, SHA) is None
    respx.get(base + commit_path + "unknown").respond(404)
    assert await source.read_at(PATH, "unknown") is None


@respx.mock
async def test_gitea_full_tree_pagination():
    base = "http://gitea/api/v1/repos/ops/gitops"
    respx.get(base + "/git/commits/main").respond(200, json={"sha": SHA})
    respx.get(base + "/git/trees/" + SHA,
              params={"recursive": "true", "page": 1, "per_page": 1000}).respond(
        200, json={"tree": [{"path": "readme", "type": "blob"}], "truncated": True})
    respx.get(base + "/git/trees/" + SHA,
              params={"recursive": "true", "page": 2, "per_page": 1000}).respond(
        200, json={"tree": [{"path": PATH, "type": "blob"}], "truncated": False})
    respx.get(base + "/contents/" + PATH, params={"ref": SHA}).mock(
        return_value=file_response())
    source = GiteaRepoSource({"name": "gitops", "repo": "ops/gitops", "url": "http://gitea",
                             "paths": ["**/ops-profile.yaml"]})
    assert len(await source.list_all()) == 1


@respx.mock
async def test_github_truncated_tree_walks_subtrees():
    base = "https://api.github.com/repos/ops/gitops/git/trees/"
    respx.get(base + SHA, params={"recursive": "1"}).respond(
        200, json={"tree": [], "truncated": True})
    respx.get(base + SHA, params={}).respond(200, json={"tree": [
        {"path": "apps", "type": "tree", "sha": "subtree"}], "truncated": False})
    respx.get(base + "subtree").respond(200, json={"tree": [
        {"path": "ops-profile.yaml", "type": "blob"}], "truncated": False})
    assert await GitHubConnector({}).list_tree("ops/gitops", SHA) == ["apps/ops-profile.yaml"]


@pytest.mark.parametrize("failure", ["http", "transport", "json"])
@respx.mock
async def test_github_token_is_never_exposed_by_errors_or_logs(failure, monkeypatch, caplog):
    token = "github_pat_testing-secret"
    monkeypatch.setenv("GITHUB_TOKEN", token)
    caplog.set_level(logging.INFO)
    route = respx.get("https://api.github.com/repos/ops/gitops/commits/main")
    if failure == "http":
        route.respond(401, text=token)
    elif failure == "transport":
        route.mock(side_effect=httpx.ConnectError(token))
    else:
        route.respond(200, text=token)
    with pytest.raises(RuntimeError) as exc:
        await GitHubConnector({}).resolve_ref("ops/gitops", "main")
    assert token not in str(exc.value)
    assert token not in caplog.text
    assert all(token not in str(call.request.url) for call in respx.calls)


@respx.mock
async def test_github_health_and_numeric_rate_limit_log(monkeypatch, caplog):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    caplog.set_level(logging.INFO)
    route = respx.get("https://api.github.com/rate_limit").respond(
        200, json={}, headers={"x-ratelimit-remaining": "4999"})
    assert await GitHubConnector({}).healthcheck() == (True, "GitHub API reachable")
    assert "4999" in caplog.text
    assert "Authorization" not in route.calls[0].request.headers


def test_github_rejects_credentials_in_url():
    with pytest.raises(ValueError, match="must not contain"):
        GitHubConnector({"url": "https://user:secret@api.github.com"})
