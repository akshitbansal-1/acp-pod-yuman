# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A local lab for `ops-copilot`, a service that ingests deploy and alert webhooks, runs deterministic checks, writes incidents and notifications as files, and adds read-only AI investigation notes.
Everything runs on a local kind cluster (`ops-lab`) inside a Colima VM, with a dummy ad server, ArgoCD + Gitea (GitOps), kube-prometheus-stack, Fluent Bit -> OpenSearch, and Airflow.

Read before working:
1. `PROGRESS.md` - current milestone, live lab state, detailed code map, deviations, gotchas.
   It is the source of truth for status; update it when you finish work or deviate from the plan.
2. `docs/ARCHITECTURE-V2.md` - target design (capture service, Kafka/Redpanda, workers on Postgres jobs, API, React dashboard, service profiles).
3. `docs/PLAN-V2.md` - phases P0 to P6 that move the code below to that design, each with "Done when" checks.
4. `docs/PLAN-REMAINING.md` - original M5 and M6 spec (reference for current behaviour); M7 and M8 are replaced by PLAN-V2.
5. `docs/AGENTIC-ROADMAP.md` - optional follow-up design (approval channels); nothing of it is built.

The architecture and commands below describe the code as it runs today (v1).
Update them as PLAN-V2 phases land.

## Hard rules

- NEVER point anything at production.
  The user's shell may have a production GKE kube context active.
  Always use `kubectl --context kind-ops-lab` / `helmfile --kube-context kind-ops-lab`; the Makefile and `local/scripts/` are pinned this way, keep them so.
- All connectors are read-only.
  Only `local/scripts/` mutate the cluster, and only when the user or the scenario runner calls them.
- Never read `.env` values (checking key names is fine).
  It holds `GITEA_ADMIN_PASSWORD`, `ANTHROPIC_*`, `AIRFLOW_USER/PASSWORD`.
- One milestone or phase at a time, in order; do every "Done when" check.
  Stack decisions (`PROGRESS.md` section 1, `docs/ARCHITECTURE-V2.md` section 1) are final: if one blocks you, ask the user.
  Log deviations in `PROGRESS.md`.
- Checks decide pass/fail; the AI never gates a verdict.
  Every claim in an AI note must cite an evidence id produced by a check or tool call (`investigator/render.py` drops the rest).
  The agent has no actions: read-only tools, notes only.
- Keep real-model (Anthropic) usage small: the Deployment runs `OPS_LLM_MODE=fake` by default; do not run more real-model scenarios than needed.
- Code must run on Python 3.12 (image) and 3.13 (local uv).
- Do not run `make ops-reload`, helm installs, or `make reset` while a scenario is running.

## Commands

ops-copilot (Python, managed with `uv`, run from `ops-copilot/`):
```bash
make ops-test                                   # ruff check + pytest -q (from repo root)
uv run pytest tests/unit/test_triage.py -q      # one file
uv run pytest tests/unit/test_triage.py::test_name -q   # one test
uv run ruff check .
```
Unit tests need no cluster: `tests/unit/conftest.py` copies the real `config/` into a tmp dir, redirects sinks there, and clears `connectors`; HTTP is mocked with `respx`; fixtures in `tests/fixtures/payloads/`.

Lab lifecycle (repo root):
```bash
make colima-up && make ui            # resume after reboot; `make ui-stop ui` after any ops-copilot redeploy
make ops-reload                      # rebuild image (DOCKER_BUILDKIT=0), kind load, reapply ConfigMap, restart pod
make ops-up                          # first deploy: image + config + secrets + manifests
make lint-config                     # run every resolved signal query against Prometheus (needs make ui)
make scenario S=S2                   # acceptance scenario; report in local/out/scenario-report.md
make deploy-pilot V=v2 FAULT=latency # FAULT: latency|errors|nobid|newlog|crash|none
make reset                           # back to v1 on master and pilot
```
Full target list and Airflow targets (`airflow-up`, `seed-dags`, `dag-fault`, `nodepool-full/free`) are in `Makefile` and `PROGRESS.md` section 4.
Health check: `curl localhost:8080/readyz` must show every connector `ok` before a scenario.

## Architecture (big picture)

Request flow: `POST /hooks/{source}` (`main.py`) -> source adapter `parse()` -> `Event` -> `store.save_event` (SQLite) -> `EventQueue` (asyncio, 4 workers) -> `Router.handle` (`router.py`) -> playbook.
A periodic `TickEvent` (`OPS_TICK_S`, or `/api/dev/tick` with `OPS_DEV=1`) drives polling playbooks.

Pluggability: every external tool is a class chosen by a `type` string in `config/adapters.yaml`, mapped in `registry.py`.
Adding a tool = one class + one line in `registry.py` + config.
- Sources (`adapters/sources/`): turn webhook payloads into events (argocd, alertmanager, cdevents, JSONPath-driven `generic`).
- Sinks (`adapters/sinks/`): incident platform and notifier; both write files under `local/out/` (mounted at `/ops-out` in the pod).
- Connectors (`connectors/`): read-only clients (prometheus, alertmanager, kubernetes, opensearch, gitea, airflow).

Playbooks (`playbooks/`) are plain Python:
- `deploy_verify` - background task per pilot deploy; rounds of checks comparing pilot vs master tracks; verdict file, incident on `fail`, then an AI note.
- `triage_alert` - dedup, open incident, run context checks in parallel, deterministic note, then AI note.
- `watch_dags` - on each tick, Airflow detectors in `checks/dag_checks.py` produce synthetic `AlertEvent`s that go through the same queue and triage path as external alerts.

Checks (`checks/`, registered in `checks/__init__.py`) run via `run_check` with a timeout against a `RunContext` (`checks/base.py`) and return results with evidence ids.

Config layering (`config.py`): `signals/<file>.yaml` holds PromQL templates with `${var}` (each query must return a vector with a `track` label) -> `archetypes/` picks signals, deploy checks, verify settings -> `services/<name>.yaml` sets vars, overrides, match labels -> `local.yaml` merged last when `OPS_LOCAL=1`.
Resolved per service into `ResolvedService`.
`make ops-config` flattens the config tree into one ConfigMap (`/` becomes `__`); the loader maps it back.

Investigator (`investigator/`): `LLMClient` protocol with `fake_llm` and `anthropic_llm` (manual tool loop with a small budget, redacted traces in `local/out/llm-traces/`).
Mode and model come from env: `OPS_LLM_MODE` (`anthropic|fake|off`), `OPS_LLM_MODEL`, `OPS_LLM_EFFORT`, `OPS_LLM_MAX_RUNS_PER_DAY` (`settings.py`).
API parameter constraints for the model (no `thinking`, no sampling params, no forced `tool_choice`) are recorded in `PROGRESS.md` section 6; re-check with the `claude-api` skill before changing the request shape.

Lab side (`local/`): `helmfile.yaml` + `values/` (platform), `dummy-adserver/` (FAULT env drives failure modes), `gitops-seed/` (master/pilot Deployments + ArgoCD apps pushed to Gitea), `dags-seed/` (Airflow DAG factory), `scenarios/run.py` (stdlib-only acceptance runner, needs `make ui` port-forwards).
