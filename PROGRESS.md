# PROGRESS

Current milestone: **v2 P0-P2 complete. P3 in progress (plan approved). M6 paused (built, S6 not verified; redone in PLAN-V2 P6).**
Last updated: 2026-12-02. M6 and the v2 design are preserved in the pre-P0 checkpoint commit.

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
The v2 decisions below (2026-12-01) are landing phase by phase. P3 runtime is one capture
service and two workers, with Redpanda intake and Postgres state/jobs; live acceptance is in progress.
Colima (profile `ops-lab`, 8 CPU / 10 GB, Mac has 16 GB) + kind `ops-lab` (3 nodes: control-plane,
worker `pool=apps`, worker `pool=airflow-workers` tainted `dedicated=airflow:NoSchedule`) + Helm via
helmfile. Gitea (sqlite) holds repos `ops/gitops` and `ops/dags`; ArgoCD watches `ops/gitops`;
kube-prometheus-stack; Fluent Bit -> OpenSearch (+ Dashboards); Airflow 2.10.x later (chart 1.16.0).
ops-copilot: Python 3.12 (image; local uv uses 3.13), FastAPI, httpx, pydantic v2, PyYAML,
jsonpath-ng, kubernetes client, psycopg 3 + psycopg-pool, Postgres 16.16, aiokafka 0.15.0 and
Redpanda 26.3.1. Intake uses Kafka; checks/playbooks run as Postgres jobs. Postgres owns incidents and
notifications; file mirrors are under `local/out/` (pod `/ops-out`). SQLite is no longer used by the app.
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
| M6 Airflow + DAG watch | paused; detectors previously verified live, S6 and FAULT_report_03 acceptance still open for P6; Airflow at 0 |
| v2 re-architecture (PLAN-V2 P0 to P6) | P0-P2 complete; P3 in progress |

Quality: P3 source gate 262 tests passed, `ruff` clean; Docker integration 1 passed. P2 live
acceptance passed 2026-12-02; P3 live acceptance is held for resource pressure (section 14).

## 3. Resume the environment (after a reboot or a fresh terminal)
```
make colima-up          # starts Colima profile ops-lab, sysctls (vm.max_map_count, inotify) reapplied
docker context show     # must print colima-ops-lab
kubectl --context kind-ops-lab get nodes   # kind node containers restart with the VM
make ui                 # port-forwards (see below); rerun `make ui-stop ui` after any ops-copilot redeploy
```
First-time image pulls are slow (OpenSearch image about 10 min). Pods can sit in Init/0/1 for a while.
For P0/P1, run `bash local/scripts/prepare_v2.sh` to keep only scenario-required servers active.
Before any scenario: phase-required pods Ready, k6 Running, `kubectl --context kind-ops-lab top nodes`
shows resource headroom, and `curl localhost:8080/readyz` shows prometheus, alertmanager, opensearch,
kubernetes, gitea and database `ok`. The intentionally stopped Airflow connector reports failure (HTTP 503
overall); it is not required for S1-S5. Keep Airflow and unused UIs stopped until their phase needs them.

Port-forwards from `make ui`: ops-copilot 8080, Dashboards 5601, OpenSearch 9200, ArgoCD 8081, Grafana
3000, Gitea 3001, Prometheus 9090, Alertmanager 9093. For stopped services, the corresponding UI
port-forward is unavailable; `make ui` does not start workloads. `.env` (gitignored) holds
`GITEA_ADMIN_PASSWORD` (local only), `ANTHROPIC_*`, `AIRFLOW_USER/PASSWORD`, `OPS_POSTGRES_PASSWORD`.
Never inspect their values. `make test-db-up` starts the separate Docker test DB before unit tests.

## 4. Make targets
`prereqs colima-up cluster-up platform-up[PROFILE=core|full] seed ui ui-stop down nuke all`
`adserver-image seed-gitops k6 deploy-pilot[V=,FAULT=] promote reset load[RATE=]`
`ops-test ops-image ops-config ops-secrets ops-up ops-reload lint-config logs-setup scenario[S=]`
`db-up bus-up test-db-up test-db-check test-int`
- `make deploy-pilot V=v2 FAULT=latency|errors|nobid|newlog|crash|none` pushes to Gitea; ArgoCD takes
  30 to 90 s to pick it up.
- `make ops-reload` rebuilds the image (`DOCKER_BUILDKIT=0`), `kind load`s it, re-applies the flattened
  ConfigMap and restarts capture/workers. Refresh :8080/:8082 port-forwards; Postgres runs/jobs survive.
- `make db-up` applies lab Postgres and waits Ready; `make bus-up` starts Redpanda and creates topics.
  `make ops-up` builds once, loads the apps node, runs the schema Job, applies capture and two workers.
- `make test-int` runs the Docker Redpanda -> test Postgres integration check, skipped by ops-test.
- `make test-db-up` starts/reuses the loopback-only Docker test DB. `make ops-test` first runs
  `test-db-check` and prints a helpful prerequisite message when unavailable.
- `make scenario S=S2` or `python3 local/scenarios/run.py S1 S2 ...`; report in `local/out/scenario-report.md`.
- `make lint-config` runs every resolved signal query against Prometheus (also runs at pod startup).

## 5. How it works today (P3 runtime; `ops-copilot/src/ops_copilot/`)

Capture owns webhook intake; workers retain the temporary read API until P5 live integration.
Checks and read-only connectors retain their behavior; Postgres owns durable work and business state.

- **Intake**: `capture/app.py` parses `POST /hooks/{name}` through capture plugins and publishes
  deterministic CloudEvents to ops.changes/ops.alerts. 202 waits for all Kafka acknowledgements;
  503 after 10 seconds without delivery. Capture owns only cursor/status state and heartbeats.
  Workers consume in per-topic groups, atomically insert events and apply changes/runs/jobs,
  then commit offsets. Replays skip existing ids; cross-source deploy dedup is 1800 seconds.
  Poison messages go to ops.dlq. The old queue/router/source adapters are removed.
- **Database**: `db/pool.py` owns the async psycopg pool; `db/migrate.py` applies numbered SQL once
  from a one-shot Job before deployment. SQL initializes this POC schema; no SQLite data is imported.
  Tables: events, changes, runs, verify_rounds, jobs, incidents, incident_notes, notifications,
  feedback, llm_usage, dag_alerts, profiles, capture_cursors and capture_status.
  `db/store.py` keeps the previous repository method meanings with async calls; recent_deploys reads
  changes. Internal event/run sequences preserve insertion-order API results.
- **Jobs**: `db/jobs.py` claims due work with FOR UPDATE SKIP LOCKED; `worker/runner.py` runs up to 4
  handlers, leases 180 s and renews every 30 s. Expired leases are reclaimable. Result transactions
  check owner, attempt, lease and superseded status before writing. Default max attempts 3, retry
  delays 30/120/300 s as the attempt limit permits. Recurring jobs reuse their unique row. Triage
  claims preserve fingerprint event order, including backoff. Each of two worker replicas runs
  the runner plus changes/alerts consumers; Kafka handles intake only.
- **Deploy verification**: `playbooks/deploy_verify.py` creates pending runs and schedules the first
  verify_round at deploy time + warmup. Each round stores results in verify_rounds and data.rounds,
  persists evidence_seq, and atomically schedules the next round or verify_publish. Resolved service
  settings are snapshotted. New deploys supersede pending/running runs and cancel queued work in a
  transaction. Verdict logic and markdown helpers are unchanged. verify_publish writes the verdict
  file, DB incident/note on fail and notification, mirrors output, then finishes the run. ai_note is
  separate durable work. There are no background per-deploy sleep loops or fail_stale_runs.
- **Triage**: `playbooks/triage_alert.py` queues a triage job. Fingerprint dedup/resolve/open happen
  under a transaction. Context checks remain parallel; the deterministic note and notification
  are delivered before the AI job is enqueued. `worker/jobs.py` renders the second note for both
  triage and failed deploys, reusing the investigator. Evidence counters resume from the run row.
  LLM allowance is reserved under the live lease, with one reservation per run; interrupted AI work
  may be skipped rather than called twice. Checks alone determine verdicts.
- **DAG watch**: WatchDags runs as the recurring dag_watch_tick job; its last successful tick is in
  the job payload. Existing stuck/slow/failed detectors and grouping rules remain. Pending alert
  identities persist before Kafka publishing; retries reuse them without rerunning detectors.
  After acknowledgement, fenced writes update alert state and reschedule. The alert consumer
  schedules triage. /api/dev/tick wakes the row. Airflow stays stopped; live M6 acceptance is P6.
- **Incidents/output**: `db/incidents.py` and `db/notifications.py` are authoritative. File sinks
  only mirror DB records with the same incident.md/incident.json, changes.jsonl and daily notification
  formats. Advisory locks serialize snapshot reads and full renders across workers. Notification
  delivered_at/delivery_error is recorded; failed delivery retries the job. Old SQLite PVC is
  retained without a mount. File outputs and traces remain under local/out (pod /ops-out).
- **Config/checks/connectors**: strict service profiles now come from Git into Postgres; resolution
  merges central archetypes, service profiles and local.yaml. config/services is removed.
  Runs retain an exact-revision profile reference and immutable resolved snapshot; invalid profiles
  produce error runs while alerts retain the latest valid match block. ResolvedService and all
  existing signal thresholds remain unchanged. Checks run through
  run_check with a 20 s timeout. Connectors remain read-only: prometheus, alertmanager, kubernetes,
  opensearch, gitea, github and airflow. Capture plugins are argocd, alertmanager, cdevents and generic.
  Profile sources are gitea_repo and github_repo; profile_sync is a durable 120-second recurring job.
- **API**: worker :8080 retains /healthz /readyz /api/events /api/runs /api/runs/{id}
  /api/incidents /api/feedback /api/dev/tick. Capture :8082 owns /hooks/{name} and health endpoints.
  Readiness includes database/Kafka; Airflow failure is intentional. Scenario fields are preserved.
  P5 API/dashboard code is merged but its deployments and remaining live integration are separate.
- **Investigator**: LLMClient, FakeLLM, AnthropicLLM, tools and evidence-filtering render remain;
  OPS_LLM_MODE=fake. No real-model calls in P0-P3. ToolBox shares RunContext's evidence counter.
- **Workload**: dummy-adserver retains master 4 + pilot 1, k6 200 rps with noConnectionReuse.
  Local verification stays window 2m, warmup 120 s, interval 60 s, 10 rounds, failure threshold 2.

## 6. Deviations from the plan (and why)
- User authorized publishing the whole project checkpoint to
  https://github.com/akshitbansal-1/acp-pod-yuman on main using that account's Keychain credential.
  This is a publication checkpoint, not P3 acceptance completion. The application GITHUB_TOKEN
  remains read-only and is not used for publishing. Credentials, generated runtime files and
  local output remain excluded. Published checkpoint fbfd2b9 (first commit) preserves earlier
  project history. Gitleaks v8.30.1 checked the staged files and all history; its only finding
  was the Makefile's environment-variable reference, verified to contain no credential literal.
  Existing Python gate: Ruff clean, 262 tests; Docker integration: 1 passed. The optional
  no-mistakes gate is not initialized here; manual publication checks were used.
- P3 outage acceptance safety stop after S1-S5 passed: VM sampled 82-100 runnable processes,
  0-1% idle and unavailable Metrics API. Capture POST timed out at 25 s instead of returning
  a proved 503. Interrupted the probe; broker desired replicas restored to 1, capture/worker/k6
  scaled to 0, default fake allowance restored and kind paused. Preserve logs and all data.
  The outage/replay checks remain open; do not call P3 done. No extra VM memory was justified
  by guest memory evidence. Keep k6 off for the next synthetic outage/replay checks.
- P3 first S5 attempt opened INC-0018, but fake AI was intentionally skipped: llm_runs_today=10,
  cap=10 from earlier retained fake runs. User approved a temporary fake-only cap of 30, restored
  to the default 10 after acceptance. fake_budget.sh guards OPS_LLM_MODE=fake; change it only
  between scenarios. No real-model calls or history deletion. Evidence p3-budget-limit-evidence.json;
  retain the failed S5 attempt and retry after the running regression batch finishes.
- P3 retry: user requested retry after host pressure eased (swap ~15.2 GiB). Kind recovered with
  73-95% idle samples, node CPU 9%/11%/2%, ~6.1 GiB available. Corrected rollout started exactly
  one capture/two workers, all Ready/0 restarts. Helm sender sync initially conflicted with the
  kubectl-owned node-exporter pause selector. Added that identical selector to Helm lab values;
  retry succeeded, preserving stopped exporters and UIs. ArgoCD and monitoring now target capture.
  Logs: p3-cutover-retry.log, p3-webhook-sync.log and p3-webhook-sync-retry.log.
- P3 first live cutover safety stop: after kind recovery (48-49% idle, ~5.7 GiB available), the
  capture/worker startup reached 104-114 runnable processes and 0-1% idle. Held acceptance and
  scaled capture/worker/k6 to 0 using p3_safety_stop.sh; no data removed. The first-start recipe
  redundantly restarted new Deployments, briefly producing 2 capture + 3 worker pods; removed
  that restart for first creation/resume from 0. Logs: p3-cutover.log and p3-safety-stop.log.
  Requested the user close memory-heavy apps before a retry; host swap was already ~20 GiB, while
  guest available RAM was several GiB, so adding guest RAM is not supported by this evidence.
- P3 worker gate safety stop: after Redpanda startup had headroom, concurrent full tests and the
  lab again caused Metrics API unavailability and VM samples of 38-99 runnable processes,
  98-99% CPU busy. Host swap was 20.4 GiB while VM available memory remained ~4.5 GiB.
  Paused kind via the already approved kind_build_window.sh; keep test Postgres running and
  restore kind before acceptance. No scenario was running; no thresholds or retained data changed.
- P3 preserves the reduced server set during Helm sync: ArgoCD server/ApplicationSet replicas 0,
  Dex disabled, Grafana replicas 0 in lab values. This implements the user's requirement to start
  only needed servers; the pinned chart values were checked before editing. prepare_v2 tolerates
  disabled Dex. Airflow stays at 0. No dashboard/API deployment or real-model run is included.
- P3 ArgoCD retry review: webhook transport retries network failures and 5xx (defaults: 3 retries,
  waits 1-5 s), so prolonged broker downtime can still exhaust retries. No retry policy changed;
  P4's cursor-based rollout watch remains the planned recovery for that gap. Source:
  https://argo-cd.readthedocs.io/en/latest/operator-manual/notifications/services/webhook/ .
- User merged parallel P5 work into main as b7ba2a7 while P3 foundation was in progress. Preserve
  its API/dashboard/eggs changes and tests. P3 retains the documented temporary worker API on 8080;
  capture uses 8082. P5 live integration remains as listed in section 15; no real-model approval
  has been given. Re-establish the full Python gate after the merge before further P3 edits.
- P3 clarifications approved with the plan on 2026-12-02: generic webhook identity uses the plugin
  instance name plus canonical raw-item JSON (not generated timestamps). Keep the documented
  service|track|version dedup/window and give scenario deployments fresh version labels; adapt
  assertions to the deployed version while preserving baseline verdicts. Architecture/plan updated.
- Host resource evidence after the repeated P2 safety stop: vm.swapusage reports 23848.81 MiB used
  out of 24576 MiB, only 727.19 MiB free; host free pages ~59 MiB. This makes host memory pressure
  a likely contributor, not a proven application defect. The user closed applications; host swap
  fell to 12405.94 MiB, headroom returned and all P2 checks then passed. VM available memory was
  over 5 GiB, so the user's authorization to increase VM memory was not needed.
- 2026-12-02 P2 acceptance safety stop despite the approved operator/exporter pause: S2 passed,
  but during S3 the VM reached load 77.49, 71-86 runnable processes and 0% idle CPU. App and
  Postgres readiness failed and node metrics became partly unavailable. Interrupted the batch;
  retained local/out/p2-scenarios.log and p2-scenarios-attempt1-report.md. The interrupted batch
  did not establish S3 acceptance; the subsequent unchanged retry passed S1/S3/S4/S5, and S10,
  invalid-profile and outage checks also passed after host memory pressure was relieved.
  k6 had grown to ~1.3 GiB and ~89% of one core, so restarted it between checks without changing
  RATE=200. This did not restore headroom (load 78.84); scaled k6 to 0 using pause_load.sh while
  checks were held. Cleanup restored master/pilot v1/none, confirmed live before the retry.
  App has 0 restarts, Postgres
  has 1 from the previously approved kind restart. No acceptance threshold/code was changed.
- First P2 S1 attempt (565bce6e5483) ended fail: rounds 1-6 pass, 7-8 fail on p99 only.
  Round 7 pilot/master 0.09587/0.06254 s (+53%); round 8 0.09434/0.07367 s (+28%).
  Logs and pod health passed; node CPU after verdict 8%/24%/2%. Raw run retained in
  local/out/p2-s1-attempt1.json. Thresholds and preserved verdict/check code were unchanged;
  unchanged retry 901d613d6dde passed all ten rounds. Both attempts remain retained (as for P0/P1).
- P2 safety stop: concurrent ops image build and make seed-gitops preparation caused infrastructure
  probe timeouts and Metrics API unavailability. VM uptime 4:15 reported load 20.75/10.38/5.75;
  Metrics Server and Fluent Bit had new liveness failures, with operator, ArgoCD, Postgres and app
  readiness timeouts. Stopped the task's ops-reload process and temporary build container before
  deployment. No P2 acceptance scenario was running. User approved pausing kind for tests/build,
  then restoring it. Sequential isolated build succeeded; Airflow remained at 0 throughout.
- P2 S10 clarification (user approved): temporarily remove only local.yaml verify_override.warmup_s
  before S10 and restore it afterward, outside the scenario runner. This lets the profile's own
  initialDelaySeconds control its scheduled first round while preserving normal lab overrides.
- P2 required Git seed/scenario scripts previously embedded the Gitea password in clone URLs.
  Changed the necessary clone paths to credential-free URLs with GIT_ASKPASS; no GitHub writes.
- P1 POC clarification (user): no v1 data is migrated. Postgres starts empty; numbered SQL initializes
  its schema only. SQLite PVC/data remains untouched, and four v1 files produced after P0 (including
  the old changes timeline) were preserved in `archive-v1/p1-cutover/` with verified hashes.
- P1 implementation details for restart safety: notification delivery errors are committed then
  propagated for job retry; file mirrors render from DB under advisory locks. DAG ticks atomically
  persist triage work before their P1 in-process queue handoff, deduped by event id. AI allowance is
  reserved under the live job lease and a budget lock, once per run; an interrupted AI attempt can
  be skipped rather than invoked twice. AI never changes the deterministic verdict.
- P1 preserves SQLite's event/run insertion ordering using internal sequence columns (not API fields).
  Alert intake is ordered per fingerprint, and later triage jobs wait for earlier events, including
  retries. This fixes a reproduced race where a resolved alert was followed by an older duplicate
  firing job, producing an unwanted second incident. Concurrent incident ids may have sequence gaps.
- First P1 S1 attempt (`2b44a3392698`) ended fail after six pass rounds and two p99 breaches:
  pilot 0.05913/0.06091 s vs master 0.04838/0.04692 s (+22%/+30%). Other checks passed; node CPU
  3%/11%/1%. Deploy check source is byte-identical to checkpoint 7d8d2e5. Evidence retained in
  `local/out/p1-s1-attempt1.json` and p1-scenarios.log. Unchanged retry ad23b3288a69 passed ten rounds;
  thresholds were not changed. P0 also had a noisy first S1 attempt.
- A delegated P1 test edit accidentally removed 12 triage tests. Automatic review blocked restoration
  because uncommitted work might be overwritten. User explicitly approved restoration; root restored
  all 13 original test names and ported their bodies. No test coverage remains missing from that error.
- 2026-12-01 pre-P0 checkpoint: user authorized committing the existing work after build verification.
  No source fixes were needed: Ruff and all 123 tests pass; `uv build` produces both sdist and wheel.
  The sandbox requires `UV_CACHE_DIR=/private/tmp/ops-lab-uv-cache`; package build needed network
  access to fetch the declared hatchling dependency. These are environment constraints, not code defects.
  P6 follow-up remains the unverified live M6 acceptance checks and capacity issues in section 10;
  package/unit checks do not establish S6 correctness. Checkpoint verification covered package build,
  not the container image; P1 must build and verify its new image.
- The referenced CLAUDE.md section 5 "Web search session" is absent. User explicitly authorized
  internet web search on 2026-12-01; use official API documentation and retain required URL citations.
- P0 required Metrics API was absent. User authorized adding Metrics Server; installed v0.9.1
  via `bash local/scripts/metrics_server_up.sh`, with the documented test-only
  `--kubelet-insecure-tls` flag for kind. Upstream compatibility: Kubernetes 1.34+ (lab is 1.37.0).
  Source: https://github.com/kubernetes-sigs/metrics-server/tree/v0.9.1 . Rollout completed and
  APIService Available; the immediate `top nodes` needed a warmup before succeeding.
- P0 safety stop after restoring workloads: with Airflow scheduler/webserver/statsd at 0, the
  6 CPU / 10 GB VM reported `load average: 70.23, 42.67, 17.80` at VM uptime 5 min.
  ArgoCD repo-server/server and kube-state-metrics restarted; Warning events show widespread
  liveness/readiness timeouts (also operator, exporters, Grafana and Metrics Server).
  Node pressure flags were False, but that did not establish CPU capacity. Scenarios were held
  until the user approved the reduced server set and the 8-CPU VM described below.
  Subsequent `kubectl --context kind-ops-lab top nodes --request-timeout=15s` succeeded:
  ```text
  NAME                    CPU(cores)   CPU(%)   MEMORY(bytes)   MEMORY(%)
  ops-lab-control-plane   1188m        19%      1675Mi          16%
  ops-lab-worker          3730m        62%      3317Mi          33%
  ops-lab-worker2         488m         8%       403Mi           4%
  ```
  These are kind node-container measurements sharing the same VM, not three independent machines.
- User instruction 2026-12-01: run only the servers needed by each phase, overriding P0's instruction
  to restore Grafana and OpenSearch Dashboards. `prepare_v2.sh` now also keeps those UIs,
  ArgoCD server/Dex/ApplicationSet controller, and Airflow Postgres at 0. Keep ArgoCD application
  controller, repo-server, Redis and notifications for GitOps; Gitea, k6, dummy-adserver,
  Prometheus/Alertmanager, kube-state-metrics, OpenSearch/Fluent Bit and ops-copilot for S1-S5.
  Metrics Server and cluster system services stay running. No application behavior changed.
  After this task: Ruff clean and 123 tests passed in 6.49 s.
  `/readyz` now reports all five scenario connectors healthy (prometheus, alertmanager, opensearch,
  kubernetes, gitea); Airflow is expected to report connection failure while stopped. `/healthz` is OK.
  Before the resize, still overloaded after trimming: VM uptime 9 min, load `49.40, 46.85, 25.52`, vmstat sampled
  95-99% CPU busy and 59-105 runnable processes. ArgoCD repo-server reached 5 restarts.
  Scenarios stayed paused under the user's overload safety rule until the approved resize.
- User approved increasing Colima to 8 CPU, keeping 10 GB RAM (2026-12-01). Restarted only profile
  `ops-lab`; Makefile `COLIMA_CPU` default is now 8 so later resumes preserve the approved size.
  Reduced server set remains in effect. Ruff clean, 123 tests passed in 2.53 s after this task.
  After warmup, `/readyz` shows prometheus/alertmanager/opensearch/kubernetes/gitea healthy;
  Airflow is intentionally unavailable. VM vmstat samples: 85-86% CPU idle, no swap, 0 runnable.
  P0 resource baseline (2026-12-01, before S1-S5, 8 CPU / 10 GB):
  ```text
  NAME                    CPU(cores)   CPU(%)   MEMORY(bytes)   MEMORY(%)
  ops-lab-control-plane   451m         5%       1660Mi          16%
  ops-lab-worker          950m         11%      3228Mi          32%
  ops-lab-worker2         95m          1%       379Mi           3%
  ```
- P0 first S1 attempt (`3b4917293dfd`) ended `warn`: nine pass rounds and one isolated p99 breach
  (pilot 0.057975 s vs master 0.048598 s, +19%). This is a failed acceptance attempt, retained in
  `local/out/p0-s1-attempt1.json` and the batch log. S1 was rerun after the batch without changing
  code or thresholds; both attempts retained. S2 passed (`5ed4dee7b40f`, fail on p99_latency);
  S3 passed (`e966393bb9da`, fail on bid_rate); S4 passed (`7981b8d3bc57`, metrics pass both rounds,
  new_error_logs fail both rounds); S5 passed (`INC-0076`, recent_changes_lists_v2=True,
  ai_cites_deploy=True). Original batch report: `local/out/p0-scenarios-attempt1-report.md`.
  S1 rerun passed (`b01a10b90ac5`, ten pass rounds), log `local/out/p0-s1-retry.log`, report
  `local/out/p0-s1-retry-report.md`. The combined `scenario-report.md` and byte-identical
  `baseline-v1-report.md` explicitly record that provenance. P6 should review the intermittent
  clean-deploy latency noise before considering threshold changes.
- Airflow chart pinned to 1.16.0 (Airflow 2.10.5); newer charts ship Airflow 3.x.
- Helm is v4.3.0; `helm-diff` installed with `--verify=false`.
- Colima uses a dedicated profile `ops-lab` at 8 CPU / 10 GB (Mac has 16 GB); the user's `default`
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

## 8. M5 verification history and investigator artifacts
M5 verification (2026-11-02): fake mode S1-S5 pass (S1 on re-run, one noisy round the first time).
Real model through the gateway (`claude-sonnet-5-5`, medium): S5 PASS (triage note lists the v2 pilot deploy,
AI note cites it); S2 PASS, its AI note names the pilot p99 (0.144 s vs master 0.048 s) and cites existing
evidence ids (the failing signal and the gitops diff, which shows `FAULT=latency`); no IPv4 in
`local/out/llm-traces/*`. Total real usage for the whole M5 check: 11 API calls, about 4k output tokens.

Where to see the LLM output (all under `local/out/`, mounted in the pod at `/ops-out`): the rendered AI note is
the `## AI investigation` section of `incidents/INC-xxxx/incident.md` (also in `notifications/<date>.md`,
titled `AI note · ...`); the raw per-turn API responses are `llm-traces/<run_id>.jsonl` (redacted, only in
`anthropic` mode); run ids via `/api/runs?playbook=triage_alert|deploy_verify` (`data.ai.hypotheses`).

The Deployment stays on `OPS_LLM_MODE=fake`. P5 specifies the only real-model scenario in PLAN-V2;
it still requires user confirmation. Do not repeat the historical M5 real-model workflow during P0/P1.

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

Remaining M6 acceptance checks move to P6: S6 and the `report_03` fail check. Airflow state is
preserved on its PVC; keep its servers stopped during P0/P1. Current resume instructions are in section 11.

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

### 10.1 Historical resume attempt (2026-11-03)

Done: Colima up, `make airflow-up` OK (stuck helm rev 6 `pending-upgrade` fixed by deleting secret `sh.helm.release.v1.airflow.v6`; webserver `startupProbe` failureThreshold 30 added), `make ops-reload` OK.

Findings:
- S6 first attempts failed because the scenario never starved the pool: hog (1 cpu) left room for a 500m worker, then pending workers only waited for running ones to finish (<3 min). Fix: hog request 250m and `nodepool_full.sh` over-subscribes hogs (n+8) so freed capacity goes to hogs. A manual run then raised INC-0066 `DagCapacityOrSharedFailure` (4 DAGs, note has FailedScheduling and `airflow-workers` node CPU 5600m/6000m).
- `local/scenarios/run.py` `get()` timeout 15 -> 60 s (API sometimes answers in 3 s+ under load).
- The Colima VM (6 CPU / 10 GB) is saturated by Airflow (load avg 100-200, kube API timeouts, probes killing pods). Stopping the scheduler dropped load 119 -> 46 within 90 s. Not a code problem: lab capacity.

Mitigations applied during that attempt (current server list is in section 6):
- `k6` scaled to 0 (`make load` or `kubectl -n load scale deploy/k6 --replicas=1` to restore).
- ArgoCD (all deployments + application-controller sts), Grafana, OpenSearch Dashboards scaled to 0 (restore with replicas 1 each).
- DAGs `report_10`..`report_29` paused in Airflow (35 -> 15 active DAGs).
- `airflow-scheduler` scaled to 0 (restore: replicas 1). `hog` replicas 0.

Still open for P6: S6 pass run and `report_03` FAULT=fail check. S1-S5 passed in P0 on the reduced stack.

### 10.2 Trim + stop (2026-11-03, Colima stopped again at the user's request: work hours)

- User chose "Trim Airflow": `dag_factory.py` now makes `report_00..07` + `train_00..01` (deviation from spec 30 + 5), reseeded to Gitea. Scheduler scaled back to 1.
- Even at 10 DAGs the VM load stayed ~45-55 (sys CPU ~40%, run queue 80+, 10 task pods at once): the trim alone did not fix it. Likely next levers: lower `core.parallelism` to 3, `OPS` S6 on a bigger VM (Colima 8 CPU / 12 GB) or fewer lab components running during M6.
- At that stop, k6, ArgoCD, Grafana, OpenSearch Dashboards and hog were at 0 replicas; `report_10..29`
  were paused (DAG files removed from the repo). P0 replaced this server state; see sections 6 and 11.

## 11. P0 complete (2026-12-01) and resume

This checklist supersedes the M6 resume instructions above: Airflow stays scaled to 0 until P4.

- [x] Preserve M6 and v2 design in checkpoint commit `7d8d2e5` (user authorized); tree was clean.
  Pre-commit verification: Ruff clean; 123 tests passed in 7.10 s; sdist and wheel built successfully.
- [x] Resume Colima and run only phase-required servers, keeping Airflow and unused UIs off (user instruction).
  See section 6 for the running server list. Executed
  `bash local/scripts/prepare_v2.sh`; all Airflow servers and its Postgres are at 0, unused UIs off.
  Airflow uses KubernetesExecutor (no persistent worker Deployment); old completed/Unknown task pods
  are retained. Required scenario connectors and GitOps servers healthy after the approved VM resize.
- [x] Verify readiness and fake LLM mode; run S1-S5 and save `local/out/baseline-v1-report.md`.
  All five PASS; S1 rerun provenance in section 6 and the report. Logs: `p0-scenarios.log`,
  `p0-s1-retry.log`. After this task: Ruff clean, 123 tests passed in 3.88 s.
- [x] Move incidents, notifications and deploys to `local/out/archive-v1/` without deleting data.
  154 incident files + 8 notification files + 33 deploy files = 195 files; every SHA-256 verified.
  Manifest: `local/out/p0-archive-manifest.json`. After this task: Ruff clean, 123 tests passed in 3.76 s.
- [x] Record node resource baseline, present acceptance evidence, update docs and phase status.
  Baseline in section 6. Post-scenario snapshot: control-plane 262m / 1631Mi, worker 923m / 3652Mi,
  worker2 112m / 382Mi. No new env vars or Make targets in P0; `COLIMA_CPU` default changed to 8.
  New local scripts: `prepare_v2.sh`, `metrics_server_up.sh`; commands documented in CLAUDE.md.

P0/P1 code and docs are committed in `a926e47`; checkpoint commit is `7d8d2e5`.
For a fresh shell: `make colima-up` (8 CPU / 10 GB), `bash local/scripts/prepare_v2.sh`, `make ui`;
check required readiness and node resources. Port-forwards from this session are bounded and may
expire; restart them when needed. Preserve `baseline-v1-report.md` and `archive-v1/` through P1.
Keep OPS_LLM_MODE=fake. P1 acceptance follows; P2 task status is in section 13.

## 12. P1 Postgres and durable jobs (complete, 2026-12-01)

Approved forward path: build/test Postgres and jobs while v1 stays deployed, then cut over the one
pod and run regression/restart acceptance. Rollback: existing v1 code in checkpoint `7d8d2e5`,
SQLite PVC/data retained, and P0 output archive preserved. No SQLite data migration.

- [x] 1. Lab Postgres manifest, db-up, secret/database URL setup; check resources after workload addition.
  Postgres Ready, 0 restarts. Node CPU 12% / 16% / 10%, memory 15% / 37% / 3% after addition.
  Ruff clean and 123 tests passed in 3.43 s. User authorized generating a lab password locally;
  appended a random value to gitignored .env without displaying it (overrides plan's user-fill step).
- [x] 2. Docker test DB, dependencies, per-test schema fixtures, ops-test prerequisite check.
  Test DB is loopback-only :55432; schema per DB test, migrations applied and schema removed on teardown.
  make ops-test checks DB availability first and explains make test-db-up when unavailable.
  Foundation gate: Ruff clean, 125 tests passed in 10.71 s.
- [x] 3. Numbered migrations and idempotent migrate entrypoint/initContainer.
  Schema included in wheel; deployed initContainer exited 0. Postgres began with 0 events/runs/incidents.
- [x] 4. Postgres repositories and caller ports; remove SQLite source after cutover.
  Async APIs throughout; store.py removed, old PVC retained (Bound, 1Gi).
- [x] 5. Incident/notification DB source of truth, file mirrors, delivery recording.
  Concurrency, rollback, idempotent mirrors and delivery-error retry tests pass.
- [x] 6. Durable runner: claims, leases, renewal, retries/backoff, stale-write guards, unique keys.
  Real Postgres tests cover two runners, expiry, renewal, cancellation, supersede and ordered triage.
- [x] 7. Deploy jobs; preserve round_status, breached_signals, _verdict, _markdown unchanged.
  Exact source comparison confirms all four unchanged. Fake-job tests cover pass/fail/warn and unique evidence.
- [x] 8. Triage/AI and recurring DAG watch jobs; remove scheduler.
  scheduler.py removed; recurring unique job persists last tick; crash-delivery tests pass.
- [x] 9. Settings and 1-replica deployment/lifecycle integration; retain old SQLite PVC/data.
  One pod, RollingUpdate, fake mode, no SQLite mount; Postgres PVC 2Gi. Readiness includes database.
  Source gate: Ruff clean, 140 tests passed in 18.13 s. Ordering fix reloaded successfully; pod Ready,
  0 restarts, init exit 0. Pre-acceptance node CPU 3% / 10% / 1%, memory 14% / 36% / 3%.
- [x] 10. New unit tests, S1-S5 baseline comparison, S9 restart recovery, docs and evidence.
  Acceptance output and all Done when checks: `local/out/p1-acceptance.md`.
  S9 PASS: run a2d145917d22, rounds [1,2], errors=0; old pod 24v7p replaced by 9ltsq.
  Round evidence ev1/ev2 unique; evidence_seq=3. Raw run: `local/out/p1-s9-run.json`.
  Both app and Postgres Ready/0 restarts; schema init exit 0. Final top nodes:
  control-plane 229m/1509Mi (2%/15%), worker 677m/3781Mi (8%/38%), worker2 78m/347Mi (0%/3%).
  All phase-required readiness checks ok; Airflow intentionally off (overall readyz 503 expected).

P1 new lab/test Postgres image pinned to `postgres:16.16` (official supported tag), see
https://hub.docker.com/_/postgres . User authorized a generated password; agent never reads or displays
its value. Lab DB Ready. Async psycopg driver 3.3.9, psycopg-pool 3.3.3 installed.
S1-S5 acceptance PASS and matches immutable P0 baseline: S1 pass (10/10 rounds), S2 fail/p99,
S3 fail/bid_rate, S4 fail/logs with metrics pass, S5 both notes cite the deploy. Combined evidence:
`local/out/p1-scenarios-report.md`. S1 uses the unchanged rerun; its first failure is retained in
`p1-scenarios-attempt1-report.md`, `p1-scenarios.log`, `p1-s1-attempt1.json`; rerun evidence in
`p1-s1-retry-report.md` and `p1-s1-retry.log`. S3 also flagged p99, while its required bid_rate breach
and fail verdict match P0. Final gate: Ruff clean, 140 tests passed in 15.36 s; all 199 archived files
passed SHA-256 checks, and the four deploy helpers plus three deploy checks match checkpoint source exactly.
S9 recovery acceptance PASS; log `local/out/p1-s9.log`, report `p1-s9-report.md`.
No scenario is running. Airflow and unused UIs remain stopped; pilot reset to v1/none by the runner.
P1 committed as `a926e47` at the user's request. P2 plan approved; see section 13.
To resume after reboot: `make colima-up`, `bash local/scripts/prepare_v2.sh`, `make db-up`, `make ui`;
check required readiness and node resources. For local tests, run `make test-db-up` then `make ops-test`.
No v1 data import or production migration is needed for this POC.

New P1 settings:
- OPS_POSTGRES_PASSWORD: generated locally with user authorization; stored only in gitignored .env.
- OPS_DATABASE_URL: generated into ops-copilot-secrets; async app pool and schema initialization.
- OPS_TEST_DATABASE_URL: optional test DB override; default helper uses loopback :55432/ops_test.
- OPS_WORKER_ID: pod name via downward API (hostname outside the deployment).
- OPS_LEASE_S: 180; OPS_RUNNER_CONCURRENCY: 4. OPS_DB_PATH removed.

New targets: db-up, test-db-up, test-db-check. ops-up now includes Postgres. P1 starts empty and
does not import v1 data; old SQLite PVC/data and both v1 output archives are retained.

## 13. P2 service-owned profiles (complete, 2026-12-02)

All Done when evidence: local/out/p2-acceptance.md. User requested the P2 checkpoint;
committed as 805a0d3 (`feat: load service-owned profiles from Git`). P3 work was excluded.

- [x] Strict models, archetype conversion and resolution; existing resolved data identical to P1.
- [x] Read-only Gitea/GitHub sources, official API citations and credential-safety tests.
- [x] Profiles schema/repository, durable 120-second sync, validation and version handling.
- [x] Deploy revision reads/fallback, immutable snapshots, invalid-profile error runs.
- [x] Service-owned Gitops profile and ops.service labels; central config/services removed.
- [x] Ruff clean and 187 tests pass; Python 3.12 image imports models and packages migration 002.
- [x] S1-S5 baseline verdicts match in fake mode; retries/provenance retained.
- [x] S10 exact-commit/delay check; only the approved lab delay override was temporarily removed.
- [x] Invalid-profile error path and restoration; five-minute Gitea outage/recovery.
- [x] Evidence, status, deviations, command and architecture documentation updated.

Regression: S1 901d613d6dde pass (10/10 rounds), S2 b70017b62d91 fail/p99_latency,
S3 969ee175fc46 fail/bid_rate, S4 86dc7cb8a3c5 fail/logs with metrics passing both rounds,
S5 INC-0012 both notes cite the v2 deploy. Comparison: local/out/p2-baseline-comparison.md.
S1 is the unchanged retry; S2 is the accepted first-batch result on the same image. First S1
failure and interrupted batch retained; baseline-v1-report.md remains untouched.

S10 PASS 8e064ce3fd43, ref 56bfe5906171d7168c2bf0d1c1dbab3ec81e66b2, delay exactly 30 s,
first round 02:17:03Z after due 02:17:02Z. Cached profile still had be02e83c... at run creation,
proving read-at-revision. Normal local.yaml was restored byte-for-byte and reapplied afterward.
Invalid profile stored valid=false in 49.21 s; next deploy 59ea9bb8e8ac ended error naming
spec.unexpectedP2Field, with no rounds. Restored profile synced valid=true. Intentional error
run/history retained. Gitea outage 02:24:30-02:29:30Z: errors/retries logged, cached profile
resolution stayed usable, first post-readiness sync succeeded at 02:31:38.717Z with errors=[]
and the same single recurring job. Raw reports/logs/JSON referenced in p2-acceptance.md.
The first read-only outage probe omitted required started_at; fixed the probe only, no app change.

Current lab: app ops-copilot-6fd4d4cfd5-trgkx Ready/0 restarts, image
bc15df7eb016249b4ed07a9381071e4d7a16b094cb67b073ba869a8e50e2f6ec. Postgres Ready, 1 restart
from approved kind pause/resume. Master v1 4/4, pilot v1 1/1, valid profile restored. Required
readyz connectors ok; Airflow intentionally off (overall 503 expected). No scenario running.
Final node CPU 3%/9%/0%, memory 12%/28%/1%; VM available RAM 5256 MiB. User closed host apps;
no Colima RAM increase was needed. Airflow/UIs remain off. Operator/exporters remain paused
with approval; restore operator before P3 Helm/config changes.

No new P2 Make targets or application env names. Existing GITHUB_TOKEN placeholder is now
forwarded to the app secret for header-only read-only GitHub sources; no live GitHub calls or
real-model runs. Operational scripts: set_profile.sh, profile_outage.sh, kind_build_window.sh
pause/resume (preserves node containers/data), load_ops_image.sh (apps node only),
monitoring_window.sh pause/resume, restart_load.sh and pause_load.sh (between scenarios only).
prepare_v2.sh restores k6 to 1. Git seed/clone helpers use askpass instead of credential URLs.

Resume: make colima-up; bash local/scripts/prepare_v2.sh; make db-up; make ui. Keep fake mode,
Airflow/UIs off and the approved monitoring reduction until P3 needs its operator. Check host
memory pressure and node resources first. Tests: make test-db-up then make ops-test; use the
approved kind pause/build window if needed. No retained lab data was deleted.

## 14. P3 event bus and capture split (in progress; outage/replay acceptance held)

S1-S5 regression passed on the P3 image in fake mode; see p3-baseline-comparison.md.
S1 e1a24df8220d: ten pass rounds. S2 adea5c61aeb9: fail/p99_latency, two rounds;
both workers claimed verify_round jobs. S3 e6264f233074: fail/bid_rate. S4 1cdb6f8e135c:
metrics pass/logs fail both rounds. S5 retry INC-0021: both notes cite the actual deployment.
Reports: p3-s2-report.md, p3-interrupted-report.md (accepted S3/S4 plus retained budget-limited
S5 attempt), p3-s5-s1-report.md. Raw runs/incident and worker logs retained under local/out.

Outage attempt was stopped for overload: 82-100 runnable processes, 0-1% idle, Metrics API
unavailable. Direct capture request timed out at 25 s, so the required live 503 is NOT proved.
No outage/replay pass is claimed. Log p3-bus-outage.log. Synthetic marker is
p3-outage-bb5ec160dcc4; probe submitted its resolved update during cleanup, but worker intake
was stopped before resolution could be confirmed. On resume verify this marker resolves.

Current safety state: capture/worker/k6 replicas 0; Redpanda desired replicas 1; kind node
containers paused (p3-outage-kind-pause.log). Postgres/Redpanda PVC/data preserved. The approved
temporary fake cap 30 was removed, restoring default 10 (p3-fake-budget-restore.log). P5 API and
dashboard remain offline; Airflow/UIs/exporters remain off. No scenario is running.
The project publication checkpoint is recorded below; P3 acceptance remains incomplete.
Image 8082a7fead6ec1d6dd9e05695bd78fe7f7cdf2430ee9a1e5931b9ddd1c7ade71 is already built/loaded.

Resume only after resource pressure is relieved: kind_build_window.sh resume, inspect headroom,
then make -o ops-image ops-up (no new build). Refresh make ui-stop ui. For outage/replay leave
k6 at 0; these checks use a synthetic fixture and do not need request load. Verify the previous
outage marker resolves, then python3 local/scripts/check_bus_outage.py and check_replay.py.
Do not repeat the accepted S1-S5 unless new source changes or a failure justify it. Default fake
allowance is exhausted; another AI-dependent scenario needs explicit approval for a temporary
fake-only override. Outage/replay only require delivery/idempotency, not a new AI note.

- [x] Redpanda manifest/topics, aiokafka dependency, Envelope and bus modules; unit/integration gates.
- [x] Capture app/plugins/config/heartbeat, migration 003 and read-only RBAC; existing adapters moved.
- [x] Transactional worker consumers/dedup/DLQ, DAG alert publishing; queue/router/source adapters removed.
  Pending DAG alerts persist before publish and retry the same ids after failure or a crash.
  Full worker gate: Ruff clean, 262 passed/1 integration deselected in 116.31 s;
  make test-int: 1 passed/262 deselected in 6.99 s, including fresh Admin metadata health.
  Logs: local/out/p3-worker-gate.log and p3-worker-int.log. These are source gates, not live acceptance.
- [x] Capture + two workers + migrate Job, temporary worker read API, webhook/Make/scenario cutover.
- [x] Unit and Docker integration source gates; S1-S5 baseline comparison; both-worker claim logs.
- [ ] Bus outage 503/retry/one incident; first attempt stopped for overload (not accepted).
- [ ] Replay to start yields no new runs/incidents; helper prepared, not run.
- [ ] Final usable-VM/no-probe-kill resource gate; held after outage overload.
- [ ] Present every acceptance evidence; update docs/status/deviations/resume and suggest commit.

User approved this plan and both proposed specification choices; see section 6. P4 is not in scope.
P2 checkpoint 805a0d3 and P3 implementation checkpoint fbfd2b9 are committed. The latter was
published to akshitbansal-1/acp-pod-yuman/main at the user's request; it does not mark P3 complete.
Redpanda pin: redpandadata/redpanda:v26.3.1 (official Docker example/release notes, ARM64 image).
Sources: https://docs.redpanda.com/labs/docker-compose/single-broker/ and
https://docs.redpanda.com/streaming/current/reference/releases/redpanda/ . aiokafka 0.15.0 locked.
P3 baseline: Ruff clean, 187 tests passed in 22.22 s. Foundation gate: Ruff clean, 201 tests
passed/1 integration deselected in 22.96 s. make test-int: 1 passed/201 deselected in 38.67 s;
Docker temporary broker cleaned up. Log local/out/p3-foundation-int.log. User then merged P5 as b7ba2a7; combined baseline gate passed (235 tests), followed by
capture gate (251 tests). Consumer tests passed 9/9; capture/worker API plus consumer gate
passed 15/15. Ruff clean at each gate. Redpanda is now running with 3/3/1 partitions;
local/out/p3-bus-up.log records startup and resource check (CPU 6%/23%/1%, memory 11%/35%/1%).
Image built as
8082a7fead6ec1d6dd9e05695bd78fe7f7cdf2430ee9a1e5931b9ddd1c7ade71 with kind paused;
Python 3.12.15 imports capture, worker consumers and P5 API, migration 003 packaged. Build log:
local/out/p3-image-build.log. Kind restored and image loaded on apps node only. Initial restart
pressure held deployment; node metrics recovered to CPU 16%/47%/4%, memory 10%/22%/1%.
Postgres/Redpanda restarts arose from approved kind windows; accepted scenario evidence is above.
Initial resources: node CPU 5%/7%/1%, memory 12%/29%/1%; VM available RAM 5266 MiB,
load 2.43/1.22/1.16; host swap 9436 MiB. Keep Airflow/UIs off and fake mode. Restore the
operator only when Helm/config changes require it. No scenario is running.

Latest source check after the outage safety stop: make ops-test, Ruff clean, 262 passed/
1 integration deselected in 39.67 s (p3-final-ops-test.log). Integration source gate remains
1 passed/262 deselected in 6.99 s (p3-worker-int.log). Additional acceptance helper Ruff and
shell syntax checks pass. All Done when statuses: local/out/p3-acceptance.md; P3 is incomplete.

New P3 env: OPS_KAFKA_BOOTSTRAP, default redpanda.ops:9092, shared by capture/workers.
New Make targets: bus-up and test-int. ops-up builds one image, migrates, starts capture + two
workers; ops-reload restarts both roles. Worker API8080 and capture8082 remain temporary P3
ports; P5 API8083/dashboard8090 are offline targets. All cluster scripts pin kind-ops-lab.

## 15. P5 API service and dashboard (built in parallel with P3, live checks pending)

Built on branch `feat/p5-api-dashboard` (worktree `../ops-lab-p5`, based on the P2 commit `805a0d3`)
while P3 was in progress on `main`. The user chose this order on 2026-12-02 (P5 before P3/P4 merge).

Built and verified offline:
- `ops_copilot/api/` (`app.py`, `queries.py`, `schemas.py`, `openapi.py`): every endpoint of
  ARCHITECTURE-V2 section 5 except `/api/dags`; cursor pagination via `before=<id of last item>`;
  `/api/runs` and `/api/incidents` keep the v1 fields `local/scenarios/run.py` reads;
  `/api/runs/{id}` adds `rounds` (from `verify_rounds`, falling back to `data.rounds`), `notes`,
  `feedback`, `pass_streak`. Run: `uvicorn ops_copilot.api.app:create_app --factory`.
- Easter eggs (`util/eggs.py`, `ops-dashboard/src/eggs/`): pass/low-traffic verdict footer,
  quick-resolve line, startup logs, `/api/teapot`, `X-Ops-Copilot-Mood`, dashboard empty states,
  loading text, 404, Konami captain mode, streak badge. `OPS_EASTER_EGGS=0` turns all off.
- `ops-dashboard/`: Vite + React 19 + TypeScript, TanStack Query (10 s polling), React Router,
  Recharts, react-markdown + rehype-sanitize. Pages: Overview, Changes, Run detail (signal charts,
  rounds, notes with evidence links, evidence, feedback), Incidents, Services, System, 404.
- Infra: `ops-dashboard/Dockerfile` + `nginx.conf` (proxies `/api` to `ops-api.ops`),
  `local/manifests/ops-api/`, `local/manifests/ops-dashboard/`, Make targets `api-up`,
  `dash-image`, `dash-up`; `make ui` forwards ops-api :8083 and ops-dashboard :8090.
- Checks: `make ops-test` 221 passed, ruff clean; dashboard `npm run lint`, `npx tsc --noEmit`,
  `npm test` (10 passed), `npm run build` clean. Local smoke test: API on a throwaway schema of
  the test Postgres plus `vite dev`, every page checked in the browser (charts, evidence links,
  feedback POST, 404 egg, captain mode); schema dropped afterwards. No cluster or image work was
  done (P3 owned the lab).

Deviations:
- TypeScript pinned to 5.x: typescript-eslint 8 and openapi-typescript 7 do not accept TS 6/7 yet.
- Bundle is about 930 kB (Recharts); Vite warns about chunk size. Accepted for an internal tool.
- To avoid conflicts with P3, the old `/api/*` routes stay in `main.py`, the API has its own
  manifest dir and Make targets (not folded into `ops-up`/`ops-reload`), and `.PHONY` was not edited.
- The API reads `OPS_LLM_MODE` from its own env for the System page; keep it equal to the worker's.

After P3 merges (remaining P5 work):
1. Remove `/api/*` (except dev tick if still needed) from the worker; point the scenario runner's
   `OPS` URL at the API; fold `api-up`/`dash-up` into `ops-up`/`ops-reload`; add `.PHONY` entries.
2. `/api/system`: fill `capture` from `capture_status` and `consumer_lag` from Kafka (15 s cache);
   the dashboard already renders both when present (heartbeat egg included).
3. Live "Done when" checks: S2 watched in the dashboard (screenshot `local/out/p5-dashboard.png`),
   S1 pass footer, System page job queue drains, one S2 with `OPS_LLM_MODE=anthropic`.
4. `/api/dags` and the DAG views arrive with P4.
