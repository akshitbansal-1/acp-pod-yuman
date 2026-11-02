# PROGRESS

Current milestone: **M4 done. Next: M5 (triage + AI investigator).**
Last updated: 2026-11-02. Commit `63ab4b0` is M3+M4; everything below describes that state.

A new session should read, in this order: this file, then `docs/PLAN-REMAINING.md` (exact spec for
M5 to M8, copied from the original plan), then `docs/AGENTIC-ROADMAP.md` (optional follow-up after M5).

## 0. Rules for the implementing agent (from the original plan)
- One milestone at a time, in order. Do not start the next until every "Done when" passes.
- Decisions are final (stack below). If one blocks you, stop and ask the user.
- Everything runs on the local kind cluster `ops-lab`. NEVER point anything at production.
  The user's shell can have a production GKE kube context active; every `kubectl`/`helmfile` call in
  the Makefile and scripts is pinned to `--context kind-ops-lab`. Keep it that way, and in your own
  ad-hoc commands use `kubectl --context kind-ops-lab`.
- All connectors read-only. Only `local/scripts/` change the cluster, and only when the user or the
  scenario runner calls them.
- Never commit secrets (`.env` is gitignored). Simplest code that passes. Log deviations here.

## 1. Locked stack
Colima (profile `ops-lab`, 6 CPU / 10 GB, Mac has 16 GB) + kind `ops-lab` (3 nodes: control-plane,
worker `pool=apps`, worker `pool=airflow-workers` tainted `dedicated=airflow:NoSchedule`) + Helm via
helmfile. Gitea (sqlite) holds repos `ops/gitops` and `ops/dags`; ArgoCD watches `ops/gitops`;
kube-prometheus-stack; Fluent Bit -> OpenSearch (+ Dashboards); Airflow 2.10.x later (chart 1.16.0).
ops-copilot: Python 3.12 (image; local uv uses 3.13), FastAPI, httpx, pydantic v2, PyYAML,
jsonpath-ng, kubernetes client, SQLite (stdlib, WAL), asyncio queue (no Celery/Redis/Kafka).
Notifications and incidents are files under `local/out/` (mounted in the pod at `/ops-out`).
LLM (M5): Claude API, model `claude-sonnet-5-5` at `medium` effort (user decision 2026-11-02; the
original plan said `claude-opus-5-5`), fake mode for tests.

Decisions made after the original plan (2026-11-02, user):
1. Investigator model is `claude-sonnet-5-5`, effort `medium` (configurable by env).
2. Future human approval of agent actions goes through a Teams message with an approval link, built
   behind an extensible approval-channel interface so other channels (Slack, email, a file channel for
   the lab) can be added. Design is in `docs/AGENTIC-ROADMAP.md`; nothing of it is built.
3. The agent has NO actions for now: read-only tools, output is notes only. This also parks the
   roadmap's "agent advises on verification" and "approved actions" phases as shadow/design only.

## 2. Status
| Milestone | State |
|---|---|
| M0 platform (core profile) | done |
| M1 dummy ad server, master/pilot, k6 | done |
| M2 ops-copilot skeleton, adapters, file sinks, API | done |
| M3 deploy verification on metrics | done: S1, S2, S3, S8 pass |
| M4 logs | done: S4 passes, S1-S3 re-pass with logs in the loop |
| M5 triage + AI investigator | not started |
| M6 Airflow + DAG watch | not started (airflow release not installed) |
| M7 pluggability proof | not started |
| M8 hardening and handover | not started |

Quality: 77 unit tests, `ruff` clean (`make ops-test`).

## 3. Resume the environment (after a reboot or a fresh terminal)
```
make colima-up          # starts Colima profile ops-lab, sysctls (vm.max_map_count, inotify) reapplied
docker context show     # must print colima-ops-lab
kubectl --context kind-ops-lab get nodes   # kind node containers restart with the VM
make ui                 # port-forwards (see below); rerun `make ui-stop ui` after any ops-copilot redeploy
```
First-time image pulls are slow (OpenSearch image about 10 min). Pods can sit in Init/0/1 for a while.
Before any scenario: `kubectl --context kind-ops-lab get pods -A` all Running, k6 pod Running, and
`curl localhost:8080/readyz` shows prometheus, alertmanager, opensearch, kubernetes `ok`.

Port-forwards from `make ui`: ops-copilot 8080, Dashboards 5601, OpenSearch 9200, ArgoCD 8081, Grafana
3000, Gitea 3001, Prometheus 9090, Alertmanager 9093. `.env` (gitignored) holds
`GITEA_ADMIN_PASSWORD` (local only), `ANTHROPIC_API_KEY` (EMPTY: ask the user to fill it before the
real-model M5 checks), `AIRFLOW_USER/PASSWORD`.

## 4. Make targets
`prereqs colima-up cluster-up platform-up[PROFILE=core|full] seed ui ui-stop down nuke all`
`adserver-image seed-gitops k6 deploy-pilot[V=,FAULT=] promote reset load[RATE=]`
`ops-test ops-image ops-config ops-secrets ops-up ops-reload lint-config logs-setup scenario[S=]`
- `make deploy-pilot V=v2 FAULT=latency|errors|nobid|newlog|crash|none` pushes to Gitea; ArgoCD takes
  30 to 90 s to pick it up.
- `make ops-reload` rebuilds the image (`DOCKER_BUILDKIT=0`), `kind load`s it, re-applies the flattened
  ConfigMap and restarts the pod. It kills the :8080 port-forward and any running verify run.
- `make scenario S=S2` or `python3 local/scenarios/run.py S1 S2 ...`; report in `local/out/scenario-report.md`.
- `make lint-config` runs every resolved signal query against Prometheus (also runs at pod startup).

## 5. How it works today (code map, `ops-copilot/src/ops_copilot/`)
Flow: `POST /hooks/{source}` (`main.py`) -> source adapter `parse()` -> `Event` -> `store.save_event` ->
`EventQueue` (4 workers) -> `Router.handle` (`router.py`).
- **Sources** (`adapters/sources/`): `argocd` (version from the Deployment's `version` label via the
  kubernetes connector, falls back to image tag; ignores track `base`), `alertmanager`, `cdevents`,
  `generic` (JSONPath-driven, 422 naming missing fields). Registered in `registry.py`; configured in
  `config/adapters.yaml`.
- **Sinks** (`adapters/sinks/`): `file_incidents` (INC-0001 folders under `incidents/`; also
  `record_change` -> `changes/changes.jsonl`; extra methods `find_open`, `list_incidents`),
  `file_notifier` (`notifications/YYYY-MM-DD.md` + `.jsonl`).
- **Connectors** (`connectors/`): prometheus (`query`, `query_range`), alertmanager (`active_alerts`),
  kubernetes (sync: `list_pods/events/nodes/deployments`), opensearch (`error_docs`, redacts `msg`).
  Missing (still "not implemented yet" warnings at startup): `airflow` (M6), `gitea` (M5).
- **Config** (`config.py`): `adapters.yaml`, `signals/`, `archetypes/`, `services/`, `local.yaml`
  merged last when `OPS_LOCAL=1`. Resolved per service into `ResolvedService` (rendered PromQL, merged
  verify settings). A ConfigMap cannot hold paths, so `make ops-config` flattens `/` to `__` and the
  loader maps it back.
- **Checks** (`checks/`, registry in `checks/__init__.py`, all through `run_check` with a 20 s timeout):
  `pilot_vs_master`, `pod_health`, `new_error_logs`, `error_templates`. Context object is `RunContext`
  (`checks/base.py`). Missing for M5: `recent_changes`, `firing_alerts`, `k8s_snapshot`.
- **Playbooks**: `playbooks/deploy_verify.py` (`DeployVerify`, background asyncio task per pilot deploy:
  warmup, then rounds every interval; 2 consecutive `fail` rounds end early; verdict file under
  `deploys/<service>/<run_id>.md`; on `fail` opens `DeployVerificationFailed` incident; always
  notifies). A `master` deploy or a newer pilot deploy supersedes the open run. Runs left `running`
  by a previous process are set to `error` at startup. `triage_alert` / `watch_dags` do not exist yet:
  `Router._alert` still posts a placeholder note (M5 replaces it).
- **Store** (`store.py`): SQLite tables `events`, `runs`, `feedback`. `recent_deploys(hours)` exists.
- **API**: `/healthz /readyz /hooks/{source} /api/events /api/runs /api/runs/{id} /api/incidents
  /api/feedback /api/dev/tick` (dev tick only when `OPS_DEV=1`).
- `investigator/` is an empty package; `models.py` has no Hypothesis/InvestigationReport yet; the
  `anthropic` package is not a dependency yet; `settings.py` has no `OPS_LLM_*` settings yet (the
  Deployment already sets `OPS_LLM_MODE=fake`).
- Dummy workload: `local/dummy-adserver/app.py` (FAULT env: none, latency, errors, nobid, newlog,
  crash). GitOps seed in `local/gitops-seed/` (master 4 replicas + pilot 1 = about 20% pilot traffic).
  k6 runs 200 rps with `noConnectionReuse: true` (required for the traffic split).

Local verify settings (`config/local.yaml`): window 2m, warmup 120 s, interval 60 s, 10 rounds,
fail after 2 consecutive failing rounds. Production-like defaults are in the archetype (300/120/15).

## 6. Deviations from the plan (and why)
- Airflow chart pinned to 1.16.0 (Airflow 2.10.5); newer charts ship Airflow 3.x.
- Helm is v4.3.0; `helm-diff` installed with `--verify=false`.
- Colima uses a dedicated profile `ops-lab` at 6 CPU / 10 GB (Mac has 16 GB); the user's `default`
  VM was stopped (restart with `colima start` if wanted).
- `buildx` exits 255 silently in the agent shell; Makefile builds with `DOCKER_BUILDKIT=0`.
- ArgoCD Applications got a retry policy (first-sync namespace-creation race).
- Alertmanager chart default routes need a `null` receiver; added next to `ops-copilot`.
- ArgoCD notification trigger uses `oncePer: operationState.finishedAt` (not `sync.revision`), else it
  also fires for the master app on every commit and would wrongly supersede pilot verification.
- `error_rate` signal query adds `or ... * 0` so the track does not vanish when there are no 5xx.
- Verdict rule: `fail` = 2 consecutive failing rounds; `warn` = any warn/fail round or no round could
  compare (insufficient traffic); else `pass`.
- Lab tuning in `config/services/dummy-adserver.yaml`: `bid_rate max_rel_change 0.06`, `timeout_rate
  max_rel_change 1.0 / min_abs 0.004` (pilot sees only about 40 rps, so archetype thresholds flapped;
  a real nobid fault moves bid_rate by about -15%).
- `new_error_logs` flags a known template only if >= 3x master's rate per request AND about 3
  Poisson sigma above master's expected count (otherwise small-count noise fails clean deploys).
- `IncidentPlatform` gained `find_open()` and `list_incidents()`. `adapters.yaml` gained `out_dir`.
- `make platform-up PROFILE=full` excludes airflow (`name!=airflow`) until M6.
- ops-copilot Deployment uses strategy `Recreate` (SQLite on an RWO PVC).

## 7. Known gotchas
- Do not run `ops-reload`, helm installs, or `reset` while a scenario is running.
- After a Mac reboot the Colima VM is stopped; see section 3. Kind node containers come back with it.
- Fluent Bit stays 0/1 Ready until OpenSearch is up; harmless.
- Baseline p99 spikes to about 100 ms right after pod start (0.5% timeouts at 120 ms); verification
  warmup covers it.
- The S1 baseline error template `client closed request id=<*>` appears on both tracks at 0.05%.
- Watchdog is routed to the `null` receiver by Alertmanager, so it never reaches ops-copilot; the
  `ignore_alerts` rule is covered by a unit test only.
- Local uv runs Python 3.13, the image 3.12: keep code compatible with both.

## 8. Next step: M5
Spec is in `docs/PLAN-REMAINING.md` (section M5). Order that worked well so far: write code and unit
tests first (fake LLM, fake connectors), then `make ops-reload`, then run the scenario. For the
real-model checks ask the user to set `ANTHROPIC_API_KEY` in `.env`, then `make ops-secrets` and set
`OPS_LLM_MODE=anthropic` in the Deployment env (model `claude-sonnet-5-5`, effort `medium`; M5 gives
the agent read-only tools only, no actions). After M5, the optional agent roadmap is in
`docs/AGENTIC-ROADMAP.md`.

## 9. Milestone history (checklists)
- M0 [x] skeleton, Colima + kind + taint, helmfile (7 releases, tiers, pinned), `make seed`.
- M1 [x] dummy-adserver + tests, GitOps seed + Applications, PodMonitor/PrometheusRule/k6, deploy/promote/reset
  scripts. Verified: pilot share about 20%; v2 latency made pilot p99 133 ms vs master 44 ms; reset returns v1.
- M2 [x] project setup, models, 4 source adapters + fixtures, sinks, API, 3 connectors + /readyz, k8s manifests,
  router. Verified: pilot v2 deploy event + changes.jsonl line; crash fault opened INC-0001; Watchdog no incident.
- M3 [x] signals/archetype/service config, lint-config, pilot_vs_master, pod_health, deploy_verify, verdict files,
  scenario runner. S1, S2, S3, S8 pass (S8: v2:warn v3-v6:pass, none fail).
- M4 [x] OpenSearch + Dashboards + Fluent Bit (`logs-*` has `kubernetes.labels.track`), opensearch connector,
  redact + logtemplate, new_error_logs + error_templates, S4. S4 passes; S1-S3 re-pass.
- Scenario results history: `local/out/scenario-report.md` (last invocation only).
