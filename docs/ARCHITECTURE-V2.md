# ops-copilot v2 architecture

Target design for the re-architecture decided on 2026-12-01.
`docs/PLAN-V2.md` says how to get there, phase by phase.
This file says what the end state is and why.
When the two disagree, fix the plan to match this file, or ask the user.

## 1. Decisions (user, 2026-12-01)

These replace the "locked stack" lines in `PROGRESS.md` section 1 that name the asyncio queue and SQLite.
Everything else in that section still holds.

1. Split ops-copilot into a capture service, workers, an API service and a dashboard.
2. Event bus: code uses the Kafka client API only.
   The lab runs Redpanda (Kafka API compatible, single binary).
   Production runs a real Kafka cluster.
3. State lives in Postgres (replaces SQLite).
4. Each service owns a profile YAML (metrics, thresholds, initial delay, failure threshold) that lives next to the deployable, not in ops-copilot's repo.
   Workers read profiles from their source of truth (Git or GCS) with a periodic full sync plus a read at the deploy's own commit (section 3.4).
   Other delivery methods (K8s ConfigMap, Kafka) must stay possible behind the same `ProfileSource` interface.
5. Dashboard is a React SPA (Vite + React + TypeScript) that talks only to the API service.
6. M6 is paused; its open checks (S6, `report_03` fault) are redone on the new stack in the last phase.
7. Airflow is configured with two shared files, not one file per DAG: `dag-defaults.yaml` (basic rules) and `dag-watch.yaml` (opt-in list), in an `ops-copilot/` folder in the DAG source (section 3.3).
   The opt-in list limits deploy verification and per-DAG alerts; pool capacity alerts still look at every DAG.
8. A read-only GitHub token (env `GITHUB_TOKEN`) lets workers read repos: profiles in GitHub-hosted gitops repos, and the application code diff between the previous and the new version for the AI investigator (section 4.4).

Rules that do not change:
- All connectors are read-only. ops-copilot never changes a cluster, a DAG or a deploy.
- Checks decide pass/fail. The AI never gates; it explains and cites evidence ids.
- Everything in the lab runs on the kind cluster `ops-lab` with `--context kind-ops-lab`.
- Real-model LLM usage stays small; `fake` mode is the default.

## 2. Components

```
 ArgoCD   Alertmanager   K8s API   Gitea push   GCS->Pub/Sub   FireHydrant   CDEvents
    \          |            |          |              |             |          /
     +---------+------------+----------+--------------+-------------+---------+
                                       |
                              [ capture service ]   plugins: webhook | watch | subscribe
                                       |  CloudEvents envelope
                                       v
                      Kafka (Redpanda in lab): ops.changes, ops.alerts, ops.dlq
                                       |
                              [ worker ] x N   consumers -> Postgres jobs -> runner
                               |        |               |
                  read-only connectors  Postgres        sinks (files today; Teams, FireHydrant later)
                  (Prometheus, OpenSearch,  ^
                   K8s, Gitea, Airflow, GCS) |
                                       [ API service ] <---- [ dashboard (React SPA) ]
```

| Component | Process | Owns | Talks to |
|---|---|---|---|
| capture | `ops_copilot.capture` (FastAPI) | plugin configs, `capture_cursors`, `capture_status` | sources, Kafka (produce), Postgres (its two tables only), K8s API (read) |
| worker | `ops_copilot.worker` | all run, job, incident, change and profile state | Kafka (consume and produce), Postgres, connectors, profile sources (Git, GCS), GitHub, sinks, LLM |
| API | `ops_copilot.api` (FastAPI) | nothing; reads Postgres, writes only `feedback` | Postgres |
| dashboard | static files behind nginx | nothing | API (same origin, nginx proxies `/api`) |
| migrate | `ops_copilot.db.migrate` (one-shot) | schema | Postgres |

All Python components ship in one image (`ops-copilot:dev`) with different commands.
The dashboard is a second image (`ops-dashboard:dev`).

### 2.1 Capture service

Only job: notice that something happened, normalize it, publish it.
It does not run checks, resolve services to profiles, or write incidents.

Plugin interface (one class per plugin, registered by `type` in `capture/registry.py`, configured in `capture.yaml`):

```python
class CapturePlugin(Protocol):
    name: str                       # instance name from config; webhook path is /hooks/{name}
    mode: Literal["webhook", "watch", "subscribe"]
    def parse(self, headers: dict[str, str], body: bytes) -> list[Envelope]: ...   # webhook only
    async def run(self, emit: Callable[[Envelope], Awaitable[None]]) -> None: ...   # watch/subscribe only
    async def healthcheck(self) -> tuple[bool, str]: ...
```

Plugins in the end state:

| type | mode | emits | lab | notes |
|---|---|---|---|---|
| `argocd_webhook` | webhook | `ops.deploy.v1` | yes | today's `ArgoCDSource`; version looked up from the Deployment label `version` |
| `alertmanager_webhook` | webhook | `ops.alert.v1` | yes | today's `AlertmanagerSource` |
| `cdevents_webhook` | webhook | `ops.deploy.v1` | yes | today's `CDEventsSource` |
| `generic_webhook` | webhook | any, by JSONPath mapping | yes | today's `GenericSource` |
| `k8s_rollout_watch` | watch | `ops.deploy.v1` | yes | emits when a Deployment with label `ops.service` finishes a rollout of a new generation |
| `gitea_push_webhook` | webhook | `ops.dag_deploy.v1` | yes | lab stand-in for "DAG file deployed" (lab Airflow syncs DAGs from Gitea `ops/dags`) |
| `gcs_pubsub` | subscribe | `ops.dag_deploy.v1` | no (emulator tests only) | GCS object notifications arrive through a Pub/Sub subscription |
| `firehydrant_webhook` | webhook | `ops.change.v1`, `ops.alert.v1` | no (fixtures only) | no live account; built from documented payloads |

Delivery rules:
- A webhook answers 202 only after Kafka acknowledged every envelope (`acks=all`, idempotent producer).
  If Kafka is down it answers 503, so the sender retries.
- Watch and subscribe plugins ack upstream (Pub/Sub ack, cursor write) only after Kafka acknowledged.
- A plugin that cannot parse a payload answers 422 (webhook) or sends the raw payload to `ops.dlq` (watch/subscribe).
- Each plugin writes a heartbeat row to `capture_status` every 30 s (last event time, last error), so the API can show capture health.

### 2.2 Event envelope

CloudEvents 1.0, JSON structured mode, one envelope per Kafka message.
ops-copilot uses its own `type` names (no dependency on a CDEvents spec version).

```json
{
  "specversion": "1.0",
  "id": "9f2c...",
  "source": "capture/argocd",
  "type": "ops.deploy.v1",
  "subject": "dummy-adserver",
  "time": "2026-12-01T10:00:00Z",
  "datacontenttype": "application/json",
  "data": { "...": "DeployEvent | DagDeployEvent | ChangeEvent | AlertEvent as JSON" }
}
```

| type | data model | Kafka topic | Kafka key |
|---|---|---|---|
| `ops.deploy.v1` | `DeployEvent` (exists) | `ops.changes` | service |
| `ops.dag_deploy.v1` | `DagDeployEvent` (new) | `ops.changes` | dag id (first one if several) |
| `ops.change.v1` | `ChangeEvent` (new, informational only) | `ops.changes` | service or `-` |
| `ops.alert.v1` | `AlertEvent` (exists) | `ops.alerts` | fingerprint |

`id` is deterministic, so a resent payload gets the same id and is processed once:
`sha256` (hex, first 32 chars) of a per-plugin natural key:

| plugin | natural key |
|---|---|
| argocd | `app|revision|finishedAt` |
| alertmanager | `fingerprint|status|startsAt` |
| cdevents | the CDEvent's own `context.id` |
| generic_webhook | plugin instance name plus canonical JSON of the raw item (sorted object keys, compact separators; excludes ingestion-generated timestamps) |
| k8s_rollout_watch | `deployment uid|generation` |
| gitea_push | `repo|after sha|path` |
| gcs_pubsub | `bucket|object|generation` |
| firehydrant | the payload's event id |

Keys keep per-service (and per-alert) order, so "a newer deploy supersedes the open verification" and "firing before resolved" stay correct.

### 2.3 Workers

Kafka is the intake. Postgres is where work is scheduled and executed.
A deploy verification runs for 10 to 30 minutes; holding a Kafka message that long would trigger consumer rebalances.
So consumers stay short and all real work runs as Postgres jobs.

Worker process = three loops:
1. **Consumers** (consumer groups `ops-worker-changes`, `ops-worker-alerts`):
   in one Postgres transaction, insert the envelope into `events` (`ON CONFLICT (id) DO NOTHING`; if nothing was inserted it is a duplicate, skip), apply the event (record change, dedup, supersede, create run, enqueue jobs), commit.
   Then commit the Kafka offset.
   A crash between the two commits replays the message, which the `events` insert drops.
   An exception that is not transient sends the envelope to `ops.dlq` with the error and commits the offset.
2. **Runner**: claims due jobs with `FOR UPDATE SKIP LOCKED`, runs them with a lease, renews the lease while running.
   N workers share the load with no coordinator.
3. **Health HTTP** on :8080 (`/healthz`, `/readyz` with connector, DB and Kafka status).

Job kinds:

| kind | created by | does |
|---|---|---|
| `verify_round` | deploy consumer, previous round | one round of the profile's checks; enqueues the next round or finishes the run |
| `verify_publish` | last `verify_round` | verdict markdown, incident on `fail`, notification, sink delivery |
| `ai_note` | `verify_publish` (fail), `triage` | investigator report as a second incident note |
| `triage` | alert consumer | dedup by fingerprint, incident, context checks, context note |
| `dag_verify_round` | dag deploy consumer | DAG deploy verification round (section 4.2) |
| `dag_watch_tick` | itself (recurring, unique key) | today's `WatchDags.on_tick`; publishes DAG alerts to `ops.alerts` |
| `profile_sync` | itself (recurring, unique key), DAG deploy consumer | reads every profile source in full, stores new profile versions (section 3.4) |

Job rules:
- A job is `queued`, `leased`, `done`, `failed` or `cancelled`.
- Lease 180 s, renewed every 30 s while the handler runs; an expired lease makes the job claimable again.
- `max_attempts` 3 with backoff 30 s, 2 min, 5 min; after that `failed` and the run becomes `error`.
- A job writes its result only with a conditional update (`WHERE status='leased' AND lease_owner=$me`), so a job that lost its lease or whose run was superseded cannot overwrite newer state.
- Recurring jobs use a `unique_key` (for example `dag_watch_tick`), so only one is ever queued.

Supersede (same as today): any new deploy of a service marks its open `deploy_verify` run `superseded` and cancels its queued jobs, in the consumer transaction.

Cross-source dedup of deploys: ArgoCD and the K8s watch can both report one rollout.
The consumer computes `dedup_key = service|track|version`; if a deploy change with that key exists within `dedup_window_s` (default 1800), the new one is stored with `duplicate_of` and starts no run and supersedes nothing.
Lab acceptance scenarios use a fresh version label for each scenario deployment, so repeated
tests remain distinct rollouts within this window. Assertions cite that version; baseline verdicts
and signal/check behavior stay unchanged (user-approved P3 clarification, 2026-12-02).

Evidence ids stay unique across rounds and jobs: the run row keeps `evidence_seq`; a job restores `RunContext._n` from it and writes it back with its result.

### 2.4 Postgres schema (end state)

All timestamps `timestamptz`, all JSON `jsonb`.
Migrations are plain numbered SQL files applied by `ops_copilot.db.migrate` (table `schema_migrations`).

| table | key columns | purpose |
|---|---|---|
| `events` | `id` pk (envelope id), `type`, `source`, `subject`, `service`, `time`, `received_at`, `envelope` | every consumed envelope, idempotency |
| `changes` | `id`, `event_id`, `kind` (deploy, dag_deploy, change), `service`, `track`, `version`, `revision`, `dag_ids`, `at`, `dedup_key`, `duplicate_of` | change timeline; feeds `recent_changes` |
| `runs` | `id`, `playbook`, `service`, `status`, `verdict`, `trigger_event_id`, `profile_ref`, `profile_snapshot`, `evidence_seq`, `created_at`, `started_at`, `finished_at`, `data` | one row per playbook run |
| `verify_rounds` | (`run_id`, `n`) pk, `at`, `status`, `results` | round results (check results with evidence and signal values) |
| `jobs` | `id`, `kind`, `run_id`, `payload`, `due_at`, `status`, `attempts`, `max_attempts`, `lease_owner`, `lease_until`, `last_error`, `unique_key` (unique where not null) | durable work queue |
| `incidents` | `id` (`INC-0001` from a sequence), `name`, `fingerprint`, `severity`, `service`, `status`, `opened_at`, `resolved_at`, `alert` | source of truth for incidents; unique open fingerprint (partial unique index) |
| `incident_notes` | `id`, `incident_id`, `kind` (context, ai, verdict, resolve), `run_id`, `markdown`, `created_at` | notes |
| `notifications` | `id`, `title`, `severity`, `markdown`, `created_at`, `delivered_at`, `delivery_error` | everything sent to notifier sinks |
| `profiles` | `id`, `kind` (ServiceProfile, DagDefaults, DagWatchList), `name`, `source`, `path`, `ref`, `content_hash`, `spec`, `valid`, `errors`, `loaded_at`, `is_latest`; unique (`source`, `path`, `content_hash`) | every profile version seen; runs point at one |
| `feedback`, `llm_usage`, `dag_alerts` | as today | unchanged meaning |
| `capture_cursors` | (`plugin`, `key`) pk, `value`, `updated_at` | watch plugin progress |
| `capture_status` | `plugin` pk, `mode`, `last_event_at`, `last_error`, `heartbeat_at` | capture health for the API |

Sinks: Postgres is the source of truth for incidents and notifications.
The `IncidentPlatform` and `Notifier` adapters become output mirrors: `file_incidents` and `file_notifier` keep writing the same files under `local/out/` so nothing a human reads today disappears.

## 3. Service profiles and Airflow config

Owned by the service (or data) team, stored next to the deployable, versioned with it.
Archetypes and signal libraries stay central in ops-copilot (`config/archetypes/`, `config/signals/`) as shared defaults.

### 3.1 Three layers: signal library, archetype, service profile

| layer | where | owner | holds |
|---|---|---|---|
| signal library | `config/signals/<name>.yaml` (ops-copilot) | ops team | PromQL templates with `${var}` placeholders; every query returns a vector with a `track` label |
| archetype | `config/archetypes/<name>.yaml` (ops-copilot) | ops team | template for one kind of service: which signals, default thresholds, which checks, default timing |
| service profile | `ops-profile.yaml` in the service's gitops folder | service team | `extends: <archetype>`, the values for the placeholders (metric names, selector), overrides, extra signals, the code repo |

An archetype is to a profile what a base class is to a subclass, or chart defaults to `values.yaml`: ten services of one kind share one archetype and only write what differs.
A profile without `extends` must define all its signals and checks itself.

### 3.2 Kubernetes service (`ServiceProfile`)

A plain YAML file at the root of the service's gitops folder, outside the directories ArgoCD syncs, so ArgoCD never tries to apply it (no ConfigMap wrapper, no CRD).
Lab layout (`ops/gitops` in Gitea; the ArgoCD apps sync only `base/`, `master/`, `pilot/`):

```
apps/dummy-adserver/
  ops-profile.yaml          <- profile, read by ops-copilot only
  base/   master/   pilot/  <- synced by ArgoCD
```

In production, if a gitops layout syncs the whole service folder, exclude the file in the ArgoCD Application (`spec.source.directory.exclude: ops-profile.yaml`).

```yaml
apiVersion: ops-copilot.io/v1
kind: ServiceProfile
metadata:
  name: dummy-adserver
  owner: serving
spec:
  extends: rtb_serving                 # optional archetype
  match: {namespace: adserver, app: dummy-adserver}
  source:                              # optional; enables the code diff (section 4.4)
    repo: github.com/<org>/<repo>
    ref: "v{version}"                  # git ref of a deployed version; {version} = DeployEvent.version
  vars:
    selector: 'namespace="adserver",app="dummy-adserver"'
    requests_metric: adserver_requests_total
    window: 5m
  verification:
    initialDelaySeconds: 300
    periodSeconds: 120
    rounds: 15
    failureThreshold: 2
    minCanaryRps: 5
    checks: [pilot_vs_master, new_error_logs, pod_health]
  signals:                              # override archetype signals or add new ones
    bid_rate: {maxRelChange: 0.06}
    timeout_rate: {maxRelChange: 1.0, minAbsChange: 0.004}
```

Field mapping to today's names: `initialDelaySeconds` = `warmup_s`, `periodSeconds` = `interval_s`, `failureThreshold` = `fail_after_consecutive`, `minCanaryRps` = `min_pilot_rps`, `maxRelChange` = `max_rel_change`, `minAbsChange` = `min_abs_change`.
Archetype files move to the same schema (`kind: Archetype`, same `spec` fields).
Track names stay `master` (baseline) and `pilot` (canary) as today; `minCanaryRps` is the only renamed track field.

Resolution order (later wins): archetype `spec` -> profile `spec` -> lab override (`config/local.yaml` when `OPS_LOCAL=1`, so the lab keeps its short timings).
Result is today's `ResolvedService` (rendered PromQL, merged thresholds, verify settings).

### 3.3 Airflow: shared defaults plus an opt-in list

Two files in an `ops-copilot/` folder of the DAG source (Gitea `ops/dags` in the lab; the DAG bucket or repo in production), owned by the data team.
No per-DAG file.

```yaml
# ops-copilot/dag-defaults.yaml: basic rules for every monitored DAG
apiVersion: ops-copilot.io/v1
kind: DagDefaults
spec:
  verification:                        # after a DAG file deploy
    initialDelaySeconds: 60
    periodSeconds: 120
    rounds: 10
    failureThreshold: 1
    checks: [dag_import_errors, dag_run_status, dag_duration]
  thresholds: {durationFactor: 2.0}    # run duration vs median of the last 10 successful runs before the deploy
  runtime: {stuckMinutes: 10, slowMinutes: 10, slowFactor: 3}   # replaces the dag_watch block in adapters.yaml
```

```yaml
# ops-copilot/dag-watch.yaml: opt-in, which DAGs ops-copilot monitors
apiVersion: ops-copilot.io/v1
kind: DagWatchList
spec:
  dags:
    - id: report_03
    - id: "train_*"                     # glob on dag_id
      owner: ml
      thresholds: {durationFactor: 3.0} # optional per-DAG override of dag-defaults
```

Scope of the opt-in list:
- Listed DAG: deploy verification (section 4.2) and per-DAG alerts (`DagTaskStuck`, `DagTaskSlow`, `DagTaskFailed`).
- Unlisted DAG: its deploy is recorded as a change (visible in the timeline and to `recent_changes`), no verification, no per-DAG alert.
- Pool capacity alerts (`DagCapacityOrSharedFailure`) keep looking at every DAG, because a shared pool problem shows up across listed and unlisted DAGs.
- The grouping rules of today's `build_alerts` are unchanged.

`config/local.yaml` keeps overriding `runtime` for the lab (today: 3 and 2 minutes).

### 3.4 How profiles reach the workers

Git (or GCS) is the source of truth; workers read it, nothing pushes profiles.
Reading the full state on a schedule means a missed run or a worker restart loses nothing: the next sync reads everything again.

1. **Profile sources**, configured in `config/adapters.yaml` and built through `registry.py` like connectors:
   ```yaml
   profile_sources:
     - {name: gitops, type: gitea_repo, repo: ops/gitops, paths: ["apps/*/ops-profile.yaml"]}
     - {name: dags, type: gitea_repo, repo: ops/dags, paths: ["ops-copilot/dag-defaults.yaml", "ops-copilot/dag-watch.yaml"]}
     # production examples
     # - {name: gitops, type: github_repo, repo: <org>/<gitops-repo>, branch: main, paths: ["**/ops-profile.yaml"]}
     # - {name: dags, type: gcs_prefix, bucket: <dag-bucket>, prefix: ops-copilot/}
   ```
   Interface (one class per type, read-only):
   ```python
   class ProfileSource(Protocol):
       name: str
       async def list_all(self) -> list[ProfileDoc]                       # full current state (level-triggered)
       async def read_at(self, path: str, ref: str) -> ProfileDoc | None  # one file at an exact version
       async def healthcheck(self) -> tuple[bool, str]: ...
   # ProfileDoc: source, path, ref (commit sha or GCS generation), content (raw YAML)
   ```
   Types: `gitea_repo` (lab), `github_repo` (uses `GITHUB_TOKEN`), `gcs_prefix` (production DAG bucket).
   Later types fit the same interface without touching callers: `k8s_configmap` (list ConfigMaps by label), `kafka_compacted` (read a compacted topic). Switching delivery = changing config.
2. **`profile_sync` job** (recurring, every 120 s, `unique_key`): for each source, `list_all()`, parse and validate every document, insert new versions into `profiles` (skip when `content_hash` is unchanged), move `is_latest`, keep an index `service -> (source, path)`.
   A file that disappears marks its profile not latest (the service shows as "no profile" in the dashboard).
3. **At deploy time** (consumer of `ops.deploy.v1`): if the event carries a `revision` and the service's profile lives in a Git source, `read_at(path, revision)` gives the profile exactly as it was in that deploy's commit.
   If the read fails (a revision from another repo, or the file did not exist yet), the latest synced profile is used and the run records `profile_ref` with a note saying so.
   A DAG deploy event triggers an immediate `profile_sync` of the DAG source before it is evaluated.
4. **Snapshot**: a run stores `profile_ref` and `profile_snapshot` at creation; later profile changes never alter a running verification.
5. **Validation**: pydantic models with `extra="forbid"`; the rendered PromQL of every signal is checked against Prometheus (today's `lint_config`) when a new version is stored.
   An invalid profile is stored with `valid=false` and its errors; a deploy of that service starts a run that ends `error` with those errors (visible in the dashboard), and nothing crashes.
6. **Service resolution for alerts** (today `Config.resolve_service(labels)`) uses the latest valid profiles' `match` blocks.

Alternatives considered (2026-12-01) and why not now:
- Worker pulls ConfigMaps from each cluster's API: needs read access to every production cluster.
- Capture pushes profile changes to Kafka: a change made while capture is down is missed until a full re-publish; two mechanisms instead of one.
- Profile attached to each deploy event: a profile-only change stays invisible until the next deploy, and alert triage has no profile.

## 4. Playbooks

### 4.1 deploy_verify (k8s services)

Same behaviour as today (`playbooks/deploy_verify.py`), split into jobs:
- consumer: dedup, supersede, get the profile at the deploy's revision (section 3.4), create the run (`status=pending`) and the first `verify_round` job due at `deploy time + initialDelaySeconds`.
- `verify_round` n: run the profile's checks, write `verify_rounds` row n, then either enqueue round n+1 at `now + periodSeconds`, or (after `failureThreshold` consecutive failing rounds or after `rounds` rounds) compute the verdict and enqueue `verify_publish`.
- verdict rule unchanged: `fail` = `failureThreshold` consecutive failing rounds; `warn` = any warn or fail round, or no round could compare; else `pass`.

### 4.2 dag_verify (new)

On `ops.dag_deploy.v1`: one run per deployed DAG that matches `dag-watch.yaml`, with `dag-defaults.yaml` merged with that entry's overrides (unlisted DAG: change recorded, no run).
Checks (new, read-only, over the Airflow connector):
- `dag_import_errors`: the DAG file has an import error in Airflow -> `fail`.
- `dag_run_status`: a run of the DAG that started after the deploy failed -> `fail`.
- `dag_duration`: a run after the deploy took longer than `durationFactor` x the median of the last 10 successful runs before the deploy -> `warn`.
Same round, verdict, incident and AI note flow as deploy_verify.

### 4.3 triage_alert, watch_dags

Unchanged logic except the DAG opt-in (section 3.3).
`triage` is a job; `watch_dags` is the recurring `dag_watch_tick` job and publishes its alerts to `ops.alerts` instead of the in-process queue.
`watch_dags` reads its thresholds from `dag-defaults.yaml` `runtime` and drops per-DAG alerts for DAGs not in `dag-watch.yaml`; capacity alerts are not filtered.
Alert to service resolution (today in `main.py`) moves to the alert consumer and uses the latest valid profiles.

### 4.4 Code context for the AI investigator

The AI note on a failed verification (and on triage of a service alert) should say what changed in the code and why.
Today it only sees the gitops diff (`gitea` connector, `_deploy_diff`), which shows config such as `FAULT=latency` but not application code.

- New read-only connector `github` (token from env `GITHUB_TOKEN`, sent only in the `Authorization` header, never in a URL or log).
- Base and head: head = the deployed `version`, base = the version currently on the baseline track (`master`) from `changes`; both mapped to git refs with the profile's `source.ref` template.
- Call: GitHub compare API (`GET /repos/{owner}/{repo}/compare/{base}...{head}`): commit list (sha, message, author) and changed files (name, status, additions, deletions, patch).
- Limits: at most 30 commits, 30 files and 300 patch lines, redacted (`util/redact.py`, extended with GitHub token patterns), registered as `diff` evidence with an id the AI must cite.
- Used in two places: `_ai_note` of deploy_verify adds it next to the gitops diff in `InvestigationContext`; a new investigator tool `code_diff(service, base?, head?)` lets triage ask for it.
- Missing `source` in the profile, no token, or an API error: the note says "code diff unavailable" and the run is not affected (the AI never gates).

## 5. API service

FastAPI, read-only on Postgres except `POST /api/feedback`.
Cursor pagination (`?before=<id>&limit=`).
OpenAPI schema is the contract; the dashboard generates TypeScript types from it (`openapi-typescript`).

| endpoint | returns |
|---|---|
| `GET /api/services` | every service with a profile: owner, valid flag, last deploy, last verdict, open incidents |
| `GET /api/services/{service}` | raw profile, resolved profile, `ref`, validation errors, recent runs |
| `GET /api/changes` | change timeline (`service`, `kind`, `since`) |
| `GET /api/runs`, `GET /api/runs/{id}` | runs; detail includes rounds, check results, signal values, evidence, AI hypotheses, feedback |
| `GET /api/incidents`, `GET /api/incidents/{id}` | incidents; detail includes notes |
| `GET /api/notifications` | notifications |
| `GET /api/dags` | `dag-defaults.yaml`, the opt-in list with each DAG's merged settings, recent `dag_verify` runs, active DAG alerts |
| `GET /api/system` | capture plugin status, job queue depth by kind and status, Kafka consumer lag, LLM runs today vs cap |
| `POST /api/feedback` | as today |
| `GET /healthz`, `GET /readyz` | liveness, DB reachable |

`/api/runs` and `/api/incidents` keep the fields `local/scenarios/run.py` reads today (`playbook`, `service`, `status`, `data.verdict`, `data.failing_signals`; incident `name`, `status`, `opened_at`), so the scenario runner keeps working.

## 6. Dashboard

`ops-dashboard/` at the repo root: Vite + React + TypeScript, TanStack Query (polling every 10 s, no websockets), React Router, a small chart library, markdown rendered with sanitizing.
Served by nginx, which also proxies `/api` to the API service (same origin, no CORS).

Pages:
1. **Overview**: services table (last deploy, verdict, open incidents), verifications in progress (round n of N), open incidents, active DAG alerts.
2. **Changes**: timeline of deploys, DAG deploys and other changes, filter by service and kind.
3. **Run detail**: profile ref, rounds table, per-signal canary vs baseline values per round as a chart, check summaries, evidence (links and commands), verdict, AI note with cited evidence ids linked, thumbs up/down feedback.
4. **Incidents**: list, detail with notes in order.
5. **Services**: raw and resolved profile, source path and ref, validation errors, profile history; DAG defaults and the opt-in list.
6. **System**: capture plugin heartbeats, job queue, consumer lag, LLM usage.

No auth in the lab. Production needs SSO in front of nginx; out of scope.

## 7. Lab deployment

| workload | namespace | image | notes |
|---|---|---|---|
| `postgres` StatefulSet + PVC | `ops` | official `postgres:16` | plain manifest, no operator |
| `redpanda` StatefulSet + PVC | `ops` | `redpandadata/redpanda` | `--mode dev-container --smp 1 --memory 1G`; topics created by a Job (`rpk topic create`) |
| `ops-migrate` Job | `ops` | `ops-copilot:dev` | runs before the others |
| `ops-capture` Deployment + Service | `ops` | `ops-copilot:dev` | 1 replica; webhooks on :8080 |
| `ops-worker` Deployment | `ops` | `ops-copilot:dev` | 2 replicas (proves job sharing); worker id from pod name |
| `ops-api` Deployment + Service | `ops` | `ops-copilot:dev` | 1 replica |
| `ops-dashboard` Deployment + Service | `ops` | `ops-dashboard:dev` | nginx |

Pin image tags; record the chosen versions in `PROGRESS.md`.
`local/out` stays mounted at `/ops-out` in the worker (file sinks, LLM traces).
Port-forwards from `make ui` (new): API :8080 (same port the scenario runner uses), capture :8082, dashboard :8090; the rest unchanged.

The Colima VM (6 CPU / 10 GB) is already saturated when Airflow runs.
Keep Airflow scaled to 0 except in the phases that need it, and check `kubectl --context kind-ops-lab top nodes` after adding each new workload.

## 8. Easter eggs

Small jokes in reports, notifications, the API and the dashboard, requested by the user (2026-12-01).
They exist to make good news a bit more fun, never to make bad news lighter.

Rules (all of them are tested):
1. **Only on calm paths.** Allowed on: `pass` verdicts, the "insufficient traffic" `warn`, resolved incidents, empty states, the 404 page, loading text, startup logs.
   Never on: `fail` or `error` verdicts, open incidents, triage context notes, AI notes, anything with severity `critical`, or any text sent to the LLM.
2. **Never change meaning.** An egg is one extra line (a footer, a subtitle, a header). It never replaces or reorders verdicts, evidence, numbers or links, and never touches `data` in runs.
3. **Switch.** Env `OPS_EASTER_EGGS` (`1` default in the lab, `0` turns every egg off, including the dashboard's, which reads the setting from `GET /api/system`).
4. **Deterministic.** The line is picked by `hash(run_id or incident_id) % len(pool)`, so tests and re-renders are stable.
5. **Original text only.** No quotes from films, songs, memes or brands. No jokes about people, teams or anyone's job.
6. **One place.** Backend eggs live in `ops_copilot/util/eggs.py` (pools plus predicate functions); dashboard eggs in `ops-dashboard/src/eggs/`. Nothing else contains egg strings.

Catalogue (the starting set; the implementer may tune wording within the rules):

| where | trigger | line |
|---|---|---|
| verdict file and notification | `pass` | random footer from a pool, e.g. "Pilot and master agree. Rare, like a meeting that really needed to be a meeting." / "Zero breached signals. The graphs are boring, which is the point." / "Verified. The pilot may now be called a captain." |
| verdict file and notification | `pass`, 10th (25th, 50th, 100th) pass in a row for the service | "10 clean deploys in a row. Someone check the pilot is actually getting traffic." |
| verdict file and notification | `pass`, deploy on Friday after 16:00 UTC | "Deployed on a Friday afternoon and it passed. Bold. Respected." |
| verdict file and notification | `pass`, deploy between 00:00 and 05:00 UTC | "Deployed at 03:12. ops-copilot was awake too. Not by choice." (real time filled in) |
| verdict file | `warn` because no round had enough pilot traffic | "The pilot got less traffic than a team wiki page." |
| resolve note and notification | incident resolved within 5 minutes of opening | "Resolved in 4 min. Faster than the coffee machine." |
| worker and capture startup log | always | "ops-copilot worker online. Read-only, as promised." |
| API | `GET /api/teapot` | HTTP 418, `{"detail": "I'm a teapot. I verify tea, not deploys."}` (hidden from the OpenAPI schema) |
| API | every response | header `X-Ops-Copilot-Mood`: `calm` (0 open incidents), `busy` (1 to 2), `concerned` (3 or more) |
| dashboard | no open incidents | "No open incidents. Suspiciously quiet." |
| dashboard | no runs yet | "Nothing deployed yet. The calm before the rollout." |
| dashboard | loading text (rotates) | "Asking Prometheus nicely", "Comparing pilot with master", "Counting 5xx so you don't have to" |
| dashboard | 404 page | "This page failed verification: 0 of 1 rounds passed." |
| dashboard | System page, every capture heartbeat fresh | "All capture plugins alive. Listening. Always listening." |
| dashboard | Konami code (up up down down left right left right b a) | for the session, `pilot` track labels get a small pilot-cap icon and the header says "Captain mode" |
| dashboard | Run detail, 10+ pass streak | a "streak" badge with the count |
