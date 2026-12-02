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

P2 is complete (PROGRESS.md section 13). P3 source/image and S1-S5 regression checks pass.
Outage/replay acceptance is held after overload: capture/worker/k6 are at 0 and kind is paused.
Data is preserved and the temporary fake allowance is restored to default 10. Read section 14
before resuming; Airflow and unused UIs stay off. P5 API/dashboard work was merged separately; its live checks remain open.

## Hard rules

- NEVER point anything at production.
  The user's shell may have a production GKE kube context active.
  Always use `kubectl --context kind-ops-lab` / `helmfile --kube-context kind-ops-lab`; the Makefile and `local/scripts/` are pinned this way, keep them so.
- All connectors are read-only.
  Only `local/scripts/` mutate the cluster, and only when the user or the scenario runner calls them.
- Never read `.env` values (checking key names is fine).
  It holds `GITEA_ADMIN_PASSWORD`, `ANTHROPIC_*`, `AIRFLOW_USER/PASSWORD`, and `OPS_POSTGRES_PASSWORD`.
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

ops-copilot (Python, managed with `uv`):
```bash
make test-db-up                                 # from repo root: start local test Postgres
make ops-test                                   # from repo root: ruff + pytest
cd ops-copilot && uv run pytest tests/unit/test_triage.py -q  # one file
```
Dashboard (`ops-dashboard/`, Node 20+; TypeScript is pinned to 5.x for typescript-eslint):
```bash
cd ops-dashboard && npm ci && npm run lint && npm test && npm run build
npm run gen:api                                 # regenerate src/api/types.ts after API changes
OPS_API_URL=http://localhost:8083 npm run dev   # dev server proxying /api to the API service
```
Unit tests need no kind cluster, but need Docker and the test Postgres started by `make test-db-up`.
`OPS_TEST_DATABASE_URL` can point to another test database; the default is the helper's
`127.0.0.1:55432/ops_test`. Tests create isolated schemas. `tests/unit/conftest.py` copies the real
`config/` into a tmp dir, redirects sinks there, clears `connectors` and registers a fake Git
profile source backed by the real service-owned seed profile. HTTP is mocked with `respx`;
fixtures are in `tests/fixtures/payloads/`.

Lab lifecycle (repo root):
```bash
make colima-up && make ui            # resume after reboot; `make ui-stop ui` after any ops-copilot redeploy
bash local/scripts/prepare_v2.sh     # P0/P1: run scenario servers only; Airflow and unused UIs stay off
bash local/scripts/monitoring_window.sh pause # P2: pause unused operator/node exporters
bash local/scripts/metrics_server_up.sh # install pinned lab Metrics Server; verify top nodes
make db-up                           # create secrets and start lab Postgres
make bus-up                          # Redpanda and topics (P3)
make test-int                        # Docker Kafka -> Postgres integration test
make ops-reload                      # rebuild image, load apps node, config, restart capture/workers
make ops-up                          # Postgres, Redpanda, image, schema Job, capture + two workers
make lint-config                     # run every resolved signal query against Prometheus (needs make ui)
make scenario S=S2                   # acceptance scenario; report in local/out/scenario-report.md
make deploy-pilot V=v2 FAULT=latency # FAULT: latency|errors|nobid|newlog|crash|none
make reset                           # back to v1 on master and pilot
```
Full target list and Airflow targets (`airflow-up`, `seed-dags`, `dag-fault`, `nodepool-full/free`) are in `Makefile` and `PROGRESS.md` section 4.
Health check: `curl localhost:8080/readyz` must show the phase's required connectors `ok` before a
scenario. During P0/P1 Airflow is intentionally stopped, so its connector fails and the overall
response is 503; S1-S5 require prometheus, alertmanager, opensearch, kubernetes and gitea healthy.
Unused UIs stay stopped; `make ui` forwards ports but does not start workloads.
For tests/image builds on the small VM, the user approved temporarily stopping the kind nodes:
`bash local/scripts/kind_build_window.sh pause`, run tests/build, then use its `resume` action.
This preserves node containers and data. Build and load sequentially; an already-built ops image
can be loaded only onto the apps node with `bash local/scripts/load_ops_image.sh`.
Do not pause nodes or reload during scenarios. Restore the operator before configuration changes
with `bash local/scripts/monitoring_window.sh resume`. Prometheus, Alertmanager and kube-state-metrics
stay active during this operator/exporter pause.

## Architecture (big picture)

P3 intake: capture `POST /hooks/{name}` -> plugin -> CloudEvents envelope -> Kafka
(`ops.changes`, `ops.alerts`) -> worker consumer -> transactional event/change/run/job writes.
Offsets commit after database handling; duplicates are skipped, poison events go to `ops.dlq`.
Postgres owns events, runs, jobs, incidents, notes, notifications and alert state. The in-process
queue, router and old source adapters are removed. Live P3 acceptance is still pending.
`db/store.py` is the async repository; `db/incidents.py` and `db/notifications.py` persist records
and render idempotent file mirrors. The schema initializes an empty POC database; it does not migrate
v1 SQLite data. The old SQLite PVC is retained but no longer mounted.

`worker/app.py` configures the runner and Kafka consumers in each worker. Jobs use Postgres `SKIP LOCKED` claims,
180-second leases renewed every 30 seconds, and three attempts by default. Retry delays are
30, 120, then 300 seconds when the configured attempt limit permits. A recurring `dag_watch_tick`
job replaces the scheduler and persists its last tick time;
`/api/dev/tick` with `OPS_DEV=1` can wake it. P3 runs one capture and two workers; until P5 live integration, workers retain the read API on
8080 and capture is forwarded on 8082. P5 API/dashboard remain separate, offline targets.
Service-owned profiles are implemented in P2.

Pluggability: connectors, profile sources and sinks use `config/adapters.yaml` and `registry.py`;
capture plugins use `config/capture.yaml` and `capture/registry.py`.
Adding a tool = one class + one line in `registry.py` + config.
- Capture plugins (`capture/plugins/`): argocd, alertmanager, cdevents and JSONPath-driven generic;
  acknowledge webhooks only after Kafka acknowledges every event (503 after 10 s without delivery).
  Capture writes only its cursor/status tables; migration 003 is applied by the one-shot schema Job.
- Sinks (`adapters/sinks/`): file mirrors for the Postgres incident and notification repositories, under `local/out/` (mounted at `/ops-out` in the pod).
- Connectors (`connectors/`): read-only clients (prometheus, alertmanager, kubernetes, opensearch, gitea, airflow).

Playbooks (`playbooks/`) are plain Python:
- `deploy_verify` - durable round, publish and AI jobs; evidence counters persist across rounds and restarts. It writes a verdict and opens an incident on `fail`.
- `triage_alert` - dedup, open incident, run context checks in parallel, deliver the deterministic note, then enqueue the AI note.
- `watch_dags` - on each tick, Airflow detectors produce synthetic alerts published to `ops.alerts`.
  Pending envelope identities persist in the recurring job before publishing; retries reuse them.
  The alert consumer schedules triage just as it does for external alerts.

Checks (`checks/`, registered in `checks/__init__.py`) run via `run_check` with a timeout against a `RunContext` (`checks/base.py`) and return results with evidence ids.

The lab secret supplies `OPS_DATABASE_URL`, generated from local `OPS_POSTGRES_PASSWORD`.
The deployment sets `OPS_WORKER_ID` from the pod name, `OPS_LEASE_S=180`, and
`OPS_RUNNER_CONCURRENCY=4`, and `OPS_KAFKA_BOOTSTRAP=redpanda.ops:9092`. `OPS_DB_PATH` is no longer used.

P2 source config layering: `signals/<file>.yaml` holds PromQL templates with `${var}` (each query
must return a vector with a `track` label); strict Archetype documents supply defaults. ServiceProfile
documents now live beside deployables in Git (`apps/<service>/ops-profile.yaml`); `profiles/resolve.py`
merges archetype, profile and lab overrides into the existing `ResolvedService`. `config/services/`
has been removed from source and the deployed P2 image.
`profiles/sync.py` reads configured Gitea/GitHub sources every 120 seconds into Postgres, validates
new content, and selects exact deploy revisions with a recorded latest-profile fallback. Runs snapshot
their resolved profile and source ref. GitHub credentials use only the Authorization header.
`make ops-config` flattens the config tree into one ConfigMap (`/` becomes `__`); the loader maps it back.

Investigator (`investigator/`): `LLMClient` protocol with `fake_llm` and `anthropic_llm` (manual tool loop with a small budget, redacted traces in `local/out/llm-traces/`).
Mode and model come from env: `OPS_LLM_MODE` (`anthropic|fake|off`), `OPS_LLM_MODEL`, `OPS_LLM_EFFORT`, `OPS_LLM_MAX_RUNS_PER_DAY` (`settings.py`).
API parameter constraints for the model (no `thinking`, no sampling params, no forced `tool_choice`) are recorded in `PROGRESS.md` section 6; re-check with the `claude-api` skill before changing the request shape.

Lab side (`local/`): `helmfile.yaml` + `values/` (platform), `dummy-adserver/` (FAULT env drives failure modes), `gitops-seed/` (master/pilot Deployments + ArgoCD apps pushed to Gitea), `dags-seed/` (Airflow DAG factory), `scenarios/run.py` (stdlib-only acceptance runner, needs `make ui` port-forwards).
