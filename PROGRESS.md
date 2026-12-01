# PROGRESS

Current milestone: **v2 re-architecture planned (`docs/PLAN-V2.md`), not started; next is P0. M6 paused (built, S6 not verified; redone in PLAN-V2 P6).**
Last updated: 2026-12-01. M6 and the v2 design are preserved in the pre-P0 checkpoint commit.

A new session should read, in this order: this file, then `docs/ARCHITECTURE-V2.md` (target design),
then `docs/PLAN-V2.md` (phases P0 to P6 with "Done when" checks), then `docs/PLAN-REMAINING.md` (original
M5 and M6 spec, still the reference for how M5/M6 behave), then `docs/AGENTIC-ROADMAP.md` (optional follow-up).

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
The v2 decisions below (2026-12-01) replace the SQLite and asyncio-queue parts of this section once
PLAN-V2 phases land; until then this section describes the running code.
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

Decisions made 2026-12-01 (user), detailed in `docs/ARCHITECTURE-V2.md` section 1:
4. Split into capture service, workers, API service and React dashboard.
5. Event bus is the Kafka client API; Redpanda in the lab, real Kafka in production.
6. State in Postgres (replaces SQLite); long-running work runs as Postgres jobs, Kafka is intake only.
7. Each service owns a profile YAML next to its deployable (`apps/<service>/ops-profile.yaml` in gitops,
   outside ArgoCD-synced paths). Workers read profiles from Git/GCS: full sync every 120 s plus a read at the
   deploy's commit. Delivery stays swappable behind the `ProfileSource` interface (ConfigMap or Kafka later).
8. M6 paused; its open checks move to PLAN-V2 P6. Old M7 and M8 are replaced by PLAN-V2 P4 to P6.
9. Airflow: shared `dag-defaults.yaml` plus opt-in `dag-watch.yaml` in `ops-copilot/` of the DAG source; opt-in
   limits deploy verification and per-DAG alerts, pool capacity alerts still cover every DAG.
10. Read-only `GITHUB_TOKEN` (user supplies it in `.env`) for GitHub-hosted profiles and the code diff the AI
    investigator cites when a deploy fails.

## 2. Status
| Milestone | State |
|---|---|
| M0 platform (core profile) | done |
| M1 dummy ad server, master/pilot, k6 | done |
| M2 ops-copilot skeleton, adapters, file sinks, API | done |
| M3 deploy verification on metrics | done: S1, S2, S3, S8 pass |
| M4 logs | done: S4 passes, S1-S3 re-pass with logs in the loop |
| M5 triage + AI investigator | done: S5 passes in fake and anthropic mode, S2 AI note verified, S1-S4 pass |
| M6 Airflow + DAG watch | code + unit tests done (123 pass); Airflow installed and detection verified live; S6 and FAULT_report_03 checks NOT run; Colima stopped by user (see section 10) |
| v2 re-architecture (PLAN-V2 P0 to P6) | planned, not started |

Quality: 123 unit tests, `ruff` clean (`make ops-test`, verified 2026-12-01).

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
  kubernetes (sync: `list_pods/events/nodes/deployments/list_pods_on_node`), airflow (`task_instances(state,
  **filters)` over `POST /api/v1/dags/~/dagRuns/~/taskInstances/list`, basic auth from `AIRFLOW_USER/PASSWORD`;
  the `airflow_tasks` investigator tool uses it), opensearch (`error_docs`, redacts `msg`).
  `gitea` (`commit_diff(sha)` via `/ops/gitops/commit/<sha>.diff`, unauthenticated; the API form
  `/api/v1/repos/ops/gitops/git/commits/<sha>.diff` also works). `opensearch` gained `search_docs(match, since, text, level)`.
- **Config** (`config.py`): `adapters.yaml`, `signals/`, `archetypes/`, `services/`, `local.yaml`
  merged last when `OPS_LOCAL=1`. Resolved per service into `ResolvedService` (rendered PromQL, merged
  verify settings). A ConfigMap cannot hold paths, so `make ops-config` flattens `/` to `__` and the
  loader maps it back.
- **Checks** (`checks/`, registry in `checks/__init__.py`, all through `run_check` with a 20 s timeout):
  `pilot_vs_master`, `pod_health`, `new_error_logs`, `error_templates`, `recent_changes` (always pass,
  `kind="change"` evidence, `data.deploys[]` with `evidence_id`), `firing_alerts`, `k8s_snapshot`
  (warn on abnormal pods or Warning events of the last 30 min). Context object is `RunContext`
  (`checks/base.py`; now also carries `store`, `ignore_alerts`, and a `namespace` property).
- **Playbooks**: `playbooks/deploy_verify.py` (`DeployVerify`, background asyncio task per pilot deploy:
  warmup, then rounds every interval; 2 consecutive `fail` rounds end early; verdict file under
  `deploys/<service>/<run_id>.md`; on `fail` opens `DeployVerificationFailed` incident; always
  notifies). A `master` deploy or a newer pilot deploy supersedes the open run. Runs left `running`
  by a previous process are set to `error` at startup. On `fail`, after the verdict file, incident and
  notification are written, `_ai_note` builds an `InvestigationContext` (last round's results, evidence
  of all rounds, the deploy's gitops diff from Gitea as a `diff` evidence) and posts the investigator's
  report as a SECOND note on the incident (plus its own notification). It never changes the verdict
  and swallows its own errors. `playbooks/triage_alert.py` (`TriageAlert.handle`): dedup by fingerprint,
  resolve, open incident, run `recent_changes firing_alerts k8s_snapshot error_templates` (and
  `pilot_vs_master` only when the service has pilot pods) in parallel, post the deterministic
  "Context" note + notify, then the investigator (if enabled and under the daily cap) and a second
  note + notify. One `runs` row per triage (`playbook=triage_alert`, status `done`, `data.ai`).
  `Router._alert` is gone; the router only skips `ignore_alerts` and calls `ctx.triage`.
  `playbooks/watch_dags.py` (`WatchDags.on_tick`, called by the router on every `TickEvent`): runs the
  detectors in `checks/dag_checks.py` (`stuck`, `slow`, `failed`; plain functions over the airflow
  connector, not registered in `CHECKS`), groups anomalies by (detector, pool, queue) in `build_alerts`
  (3+ task instances over 2+ DAGs = one `DagCapacityOrSharedFailure` critical alert, else one
  `DagTaskStuck/Slow/Failed` warning per DAG; all carry label `namespace=airflow`), puts the AlertEvents
  on the same queue as external alerts, dedups per fingerprint for `dedup_min` (60) using the SQLite
  table `dag_alerts`, and emits a `resolved` AlertEvent for stuck/slow alerts whose condition is gone
  (failed alerts are events, never auto-resolved). Thresholds: `dag_watch` block in `adapters.yaml`
  (`stuck_min 10`, `slow_min 10`, `slow_factor 3`, ...), `local.yaml` overrides to 3 and 2 min.
- **Store** (`store.py`): SQLite tables `events`, `runs`, `feedback`, `llm_usage` (daily cap:
  `record_llm_run`, `llm_runs_today`). `recent_deploys(hours)` exists.
- **API**: `/healthz /readyz /hooks/{source} /api/events /api/runs /api/runs/{id} /api/incidents
  /api/feedback /api/dev/tick` (dev tick only when `OPS_DEV=1`).
- **Investigator** (`investigator/`): `llm.py` (`InvestigationContext`, `Budget`, `LLMClient`,
  `InvestigationError`), `fake_llm.py`, `anthropic_llm.py` (manual tool loop, 12 tool calls / 8 turns /
  180 s, trace to `/ops-out/llm-traces/<run_id>.jsonl`, redacted), `tools.py` (7 read-only strict
  tools; every result carries an `evidence_id` registered in the run's registry and is redacted),
  `prompts.py`, `render.py` (drops unknown evidence ids and unsupported hypotheses), `run.py`
  (`run_investigation`: daily cap, never raises). `AppContext.llm` is built from `OPS_LLM_MODE`
  (`anthropic|fake|off`, default fake), `OPS_LLM_MODEL`, `OPS_LLM_EFFORT`, `OPS_LLM_MAX_RUNS_PER_DAY`.
  `Hypothesis`/`InvestigationReport` are in `models.py`; `anthropic>=2.3.0` is a dependency.
- Dummy workload: `local/dummy-adserver/app.py` (FAULT env: none, latency, errors, nobid, newlog,
  crash). GitOps seed in `local/gitops-seed/` (master 4 replicas + pilot 1 = about 20% pilot traffic).
  k6 runs 200 rps with `noConnectionReuse: true` (required for the traffic split).

Local verify settings (`config/local.yaml`): window 2m, warmup 120 s, interval 60 s, 10 rounds,
fail after 2 consecutive failing rounds. Production-like defaults are in the archetype (300/120/15).

## 6. Deviations from the plan (and why)
- 2026-12-01 pre-P0 checkpoint: user authorized committing the existing work after build verification.
  No source fixes were needed: Ruff and all 123 tests pass; `uv build` produces both sdist and wheel.
  The sandbox requires `UV_CACHE_DIR=/private/tmp/ops-lab-uv-cache`; package build needed network
  access to fetch the declared hatchling dependency. These are environment constraints, not code defects.
  P6 follow-up remains the unverified live M6 acceptance checks and capacity issues in section 10;
  package/unit checks do not establish S6 correctness. Container build is not yet verified (Colima stopped).
- The referenced CLAUDE.md section 5 "Web search session" is absent. User explicitly authorized
  internet web search on 2026-12-01; use official API documentation and retain required URL citations.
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

- M5 API parameters re-checked for `claude-sonnet-5-5` against the `claude-api` skill (SDK
  `anthropic` 2.3.0): `thinking` is NOT sent (adaptive is the default; `disabled` and `budget_tokens` are
  400); no `temperature`/`top_p`/`top_k` (non-default values 400); no forced `tool_choice` (`any`/`tool`
  400; `strict: true` tools keep schema-valid arguments instead). Sent: `output_config={"effort":
  "medium", "format": {"type": "json_schema", ...}}` (works together with tools) and, on
  `client.beta.messages.create`, `betas=["server-side-fallback-2026-07-01"], fallbacks="default"`
  (the only fallback form Sonnet 5.5 accepts, Claude API only). The report schema is hand-written
  (closed objects) instead of `model_json_schema()` to keep `additionalProperties: false`.
  Assistant `content` blocks are passed back unchanged (thinking blocks are tied to the model).
- Triage sends two notifications per alert (context note, then AI note), so the first is never
  delayed by the AI step. Alerts that resolve while their triage is still running leave later notes
  on an already resolved incident (workers run in parallel); accepted for the lab.
- `DeployVerify._publish` now returns the incident id (None unless verdict `fail`).
- Gateway (Bifrost at `onedsp-aigateway.tools.inmobi.com/anthropic`): the request shapes were accepted
  (200), but it does NOT enforce `output_config.format`: the model once returned a report without
  `unknowns`. So parsing is tolerant (`next_steps`/`unknowns` default to `[]`, the JSON object is cut
  out of the reply text) and the prompt asks for all four keys. Not verified whether the gateway honours
  `fallbacks="default"` (no refusal occurred).
- LLM budget lowered by the user (small inference): 4 tool calls, 4 turns, 90 s, `max_tokens` 4000
  (plan said 12/8/180/16000), daily cap `OPS_LLM_MAX_RUNS_PER_DAY` default 10 (plan said 50).
- `make ops-secrets` forwards only `ANTHROPIC_*` variables DEFINED in `.env` (never shell-inherited ones),
  and skips `ANTHROPIC_API_KEY` when `ANTHROPIC_AUTH_TOKEN` is defined (the SDK prefers the API key).

## 7. Known gotchas
- A synthetic `AdserverPodRestarting` alert left open blocks S5 (same fingerprint, the scenario waits for
  the old incident to resolve). Resolve it first (POST the resolved fixture to `/hooks/alertmanager`).
- Do not run `ops-reload`, helm installs, or `reset` while a scenario is running.
- After a Mac reboot the Colima VM is stopped; see section 3. Kind node containers come back with it.
- Fluent Bit stays 0/1 Ready until OpenSearch is up; harmless.
- Baseline p99 spikes to about 100 ms right after pod start (0.5% timeouts at 120 ms); verification
  warmup covers it.
- The S1 baseline error template `client closed request id=<*>` appears on both tracks at 0.05%.
- Watchdog is routed to the `null` receiver by Alertmanager, so it never reaches ops-copilot; the
  `ignore_alerts` rule is covered by a unit test only.
- Local uv runs Python 3.13, the image 3.12: keep code compatible with both.

## 8. Next step: M6 (Airflow + DAG watch), spec in `docs/PLAN-REMAINING.md`
M5 verification (2026-11-02): fake mode S1-S5 pass (S1 on re-run, one noisy round the first time).
Real model through the gateway (`claude-sonnet-5-5`, medium): S5 PASS (triage note lists the v2 pilot deploy,
AI note cites it); S2 PASS, its AI note names the pilot p99 (0.144 s vs master 0.048 s) and cites existing
evidence ids (the failing signal and the gitops diff, which shows `FAULT=latency`); no IPv4 in
`local/out/llm-traces/*`. Total real usage for the whole M5 check: 11 API calls, about 4k output tokens.

Where to see the LLM output (all under `local/out/`, mounted in the pod at `/ops-out`): the rendered AI note is
the `## AI investigation` section of `incidents/INC-xxxx/incident.md` (also in `notifications/<date>.md`,
titled `AI note · ...`); the raw per-turn API responses are `llm-traces/<run_id>.jsonl` (redacted, only in
`anthropic` mode); run ids via `/api/runs?playbook=triage_alert|deploy_verify` (`data.ai.hypotheses`).

Using the real model again: put `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN` in `.env` (the agent must
never read `.env`; checking key NAMES is fine, values are not), `make ops-secrets`, set `OPS_LLM_MODE=anthropic`
in `local/manifests/ops-copilot/deployment.yaml`, `kubectl --context kind-ops-lab apply -f local/manifests/ops-copilot/`,
`make ui-stop ui`. The Deployment is currently back on `fake` (no spend). User asked to keep inference
small: do not run more real-model scenarios than needed.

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
- M5 [x] checks `recent_changes firing_alerts k8s_snapshot`, `triage_alert`, investigator (fake + anthropic client,
  tools, render), gitea connector, S5. Verified in fake and anthropic mode.
- Scenario results history: `local/out/scenario-report.md` (last invocation only).

## 10. M6 handover (2026-11-02, Colima stopped at the user's request: laptop was lagging)
Built (uncommitted): `local/values/airflow.yaml.gotmpl` (helmfile points at it), `local/dags-seed/dag_factory.py`
(pushed to `ops/dags` by `make seed-dags`), `connectors/airflow.py`, `checks/dag_checks.py`,
`playbooks/watch_dags.py`, store table `dag_alerts`, `Config.dag_watch`, `k8s_snapshot` reports CPU
requested vs allocatable of `pool=airflow-workers` nodes for `Dag*` alerts and caps pod evidence at 10,
`airflow_tasks` investigator tool, `local/manifests/hog.yaml`, scripts `nodepool_full.sh`,
`nodepool_free.sh`, `airflow_setup.sh` (creates `ml_pool`), `dag_fault.sh`, `seed_dags.sh`; Make targets
`airflow-up airflow-setup seed-dags dag-fault nodepool-full nodepool-free`; scenario S6 in `local/scenarios/run.py`.
Verified live: connector + `/readyz`, detectors, one `DagCapacityOrSharedFailure` per (pool, queue) during the first-unpause burst,
auto-resolve of stuck alerts.

Resume checklist:
1. `make colima-up`, wait for pods, `make ui`. Airflow state is on the postgres PVC (survives).
2. The last `make airflow-up` (adds `scheduler.parsing_processes 1`, `min_file_process_interval 60`, `webserver.workers 2`,
   helmfile `timeout: 900`) was killed mid-way; rerun it. If the post-upgrade migrations hook times out,
   the resources are still applied; check `kubectl -n airflow get pods`.
3. `make ops-reload` (picks up the k8s_snapshot pod cap), then `make airflow-setup` if `ml_pool` is missing,
   `make seed-dags` if the DAG repo changed.
4. `make scenario S=S6`, then `make dag-fault DAG=report_03 FAULT=fail` and expect ONE `DagTaskFailed` incident
   (then `FAULT=none`), then S1-S5 regression (`ops-test` is green).

Deviations / findings (M6):
- Postgres image `bitnami/postgresql:16.1.0-debian-11-r15` is gone from Docker Hub: values set `postgresql.image.repository: bitnamilegacy/postgresql`.
- Triggerer and Redis disabled (memory). `dags_are_paused_at_creation: False` (else DAGs never run).
- The Colima VM (10 GB, 6 CPU) is overloaded by Airflow on top of the rest of the lab: load average 50-110, kswapd active,
  scheduler/webserver liveness kills and 5+ min migration hooks. Mitigations in values: `core.parallelism: 6`, relaxed
  liveness probes, 1 parser process, 2 gunicorn workers. With parallelism 6 the 35 DAGs (about 100 tasks per 10 min) cannot
  all run every interval, so DAG runs are skipped; accepted for the lab. Not yet confirmed that these mitigations are enough.
  Options if still too heavy: stop OpenSearch Dashboards during M6, run fewer `report_*` DAGs, or raise Colima memory/CPU (user's call).
- `scheduled` task instances have no `queued_when`, so the stuck detector only sees `queued` ones (pods created but not running).
- `failed` window is since the previous tick (minus 5 s); `failed` alerts are never auto-resolved (they are events).
- Per-DAG alerts are suppressed while a capacity alert covers the same detector/pool/queue; an alert resolves when its condition
  (not its alert shape) disappears.

### 10.1 Resume attempt (2026-11-03) and current lab state

Done: Colima up, `make airflow-up` OK (stuck helm rev 6 `pending-upgrade` fixed by deleting secret `sh.helm.release.v1.airflow.v6`; webserver `startupProbe` failureThreshold 30 added), `make ops-reload` OK.

Findings:
- S6 first attempts failed because the scenario never starved the pool: hog (1 cpu) left room for a 500m worker, then pending workers only waited for running ones to finish (<3 min). Fix: hog request 250m and `nodepool_full.sh` over-subscribes hogs (n+8) so freed capacity goes to hogs. A manual run then raised INC-0066 `DagCapacityOrSharedFailure` (4 DAGs, note has FailedScheduling and `airflow-workers` node CPU 5600m/6000m).
- `local/scenarios/run.py` `get()` timeout 15 -> 60 s (API sometimes answers in 3 s+ under load).
- The Colima VM (6 CPU / 10 GB) is saturated by Airflow (load avg 100-200, kube API timeouts, probes killing pods). Stopping the scheduler dropped load 119 -> 46 within 90 s. Not a code problem: lab capacity.

Mitigations applied live (NOT yet reverted; undo before M7 / S1-S5 regression):
- `k6` scaled to 0 (`make load` or `kubectl -n load scale deploy/k6 --replicas=1` to restore).
- ArgoCD (all deployments + application-controller sts), Grafana, OpenSearch Dashboards scaled to 0 (restore with replicas 1 each).
- DAGs `report_10`..`report_29` paused in Airflow (35 -> 15 active DAGs).
- `airflow-scheduler` scaled to 0 (restore: replicas 1). `hog` replicas 0.

Still open: S6 pass run, `report_03` FAULT=fail check, S1-S5 regression, M6 done criteria.

### 10.2 Trim + stop (2026-11-03, Colima stopped again at the user's request: work hours)

- User chose "Trim Airflow": `dag_factory.py` now makes `report_00..07` + `train_00..01` (deviation from spec 30 + 5), reseeded to Gitea. Scheduler scaled back to 1.
- Even at 10 DAGs the VM load stayed ~45-55 (sys CPU ~40%, run queue 80+, 10 task pods at once): the trim alone did not fix it. Likely next levers: lower `core.parallelism` to 3, `OPS` S6 on a bigger VM (Colima 8 CPU / 12 GB) or fewer lab components running during M6.
- Colima profile `ops-lab` stopped. Cluster state when stopped: k6, ArgoCD, Grafana, OpenSearch Dashboards at 0 replicas, `report_10..29` paused (DAG files now gone from the repo), hog 0. Restore these after M6 (see 10.1).
- On resume: `make colima-up`, `make ui`, check scheduler/webserver Ready, then S6 + `report_03` fail check.

## 11. P0 preparation (2026-12-01)

This checklist supersedes the M6 resume instructions above: Airflow stays scaled to 0 until P4.

- [ ] Preserve M6 and v2 design in a checkpoint commit (user authorized).
  Pre-commit verification: Ruff clean; 123 tests passed in 7.10 s; sdist and wheel built successfully.
- [ ] Resume Colima, scale Airflow components to 0, restore k6, ArgoCD, Grafana and OpenSearch Dashboards.
- [ ] Verify readiness and fake LLM mode; run S1-S5 and save `local/out/baseline-v1-report.md`.
- [ ] Move incidents, notifications and deploys to `local/out/archive-v1/` without deleting data.
- [ ] Record node resource baseline, present acceptance evidence, update docs and phase status.

P1 has not started. Its implementation plan requires user approval after P0 passes. P2 is out of scope.
