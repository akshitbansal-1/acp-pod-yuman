# ops-copilot v2: implementation plan

Phased plan to move from today's single pod (asyncio queue, SQLite) to the design in `docs/ARCHITECTURE-V2.md`.
Read that file first; this one only says the order, the tasks and how to prove each phase.
`PROGRESS.md` stays the live status file: update it at the end of every phase.

## 0. Rules for the implementing agent

- One phase at a time, in order. Do not start the next until every "Done when" item passes.
- Every phase ends with the lab working end to end. No phase leaves the old path half removed.
- Keep `make ops-test` green after every task, not only at phase end.
- Scenario regression after every phase: S1 to S5 (`make scenario S=...`), unless the phase says otherwise.
  Real-model (`OPS_LLM_MODE=anthropic`) runs only where a phase says so; the user wants inference kept small.
- All cluster commands use `--context kind-ops-lab`. Never point anything at production.
- Connectors stay read-only. Only `local/scripts/` and Make targets change the cluster.
- Never read `.env` values. New secrets (Postgres password, `GITHUB_TOKEN`) go in `.env` as names the user fills; add them to `.env.example` with placeholder values.
  `GITHUB_TOKEN` is read-only; never write to GitHub (no issues, comments, pushes, workflow runs), never print or log it, never put it in a URL.
- Code must run on Python 3.12 (image) and 3.13 (local uv).
- When a library choice below turns out wrong (a bug, missing feature), stop and ask the user before swapping it. Log every deviation in `PROGRESS.md` section 6.
- Remove code your phase made dead (for example `store.py` SQLite after P1). Do not leave it "for reference".
- Commit only when the user asks. Suggest a commit at the end of each phase.

Libraries (new dependencies, add to `ops-copilot/pyproject.toml`):

| need | library | why |
|---|---|---|
| Postgres | `psycopg[binary]>=3.2`, `psycopg-pool` | async, server-side params, `FOR UPDATE SKIP LOCKED` works as written |
| Kafka | `aiokafka` | asyncio native, idempotent producer, manual offset commit |
| Pub/Sub (P4 only) | `google-cloud-pubsub` | official client; works with the emulator via `PUBSUB_EMULATOR_HOST` |

No ORM. SQL lives in `db/` repository modules.

## 1. Target code layout

Existing modules stay where they are unless a task moves them.

```
ops-copilot/src/ops_copilot/
  models.py            + DagDeployEvent, ChangeEvent, Envelope (P3, P4)
  settings.py          + database_url, kafka_bootstrap, worker_id, lease_s, runner_concurrency
  config.py            central config only: adapters, archetypes, signals, local overrides
  profiles/            NEW (P2) models.py, resolve.py, sync.py, sources/{base,gitea_repo,github_repo,gcs_prefix}.py
  db/                  NEW (P1) pool.py, migrate.py, migrations/NNN_*.sql, repo modules (events, runs, jobs, incidents, ...)
  bus/                 NEW (P3) base.py (Bus protocol), kafka.py, memory.py (tests)
  capture/             NEW (P3) app.py, registry.py, plugins/*.py
  worker/              NEW (P1) app.py (entry), runner.py, jobs.py (kind -> handler), consumers.py (P3)
  api/                 NEW (P5) app.py, routes/*.py
  playbooks/ checks/ connectors/ investigator/ adapters/sinks/ util/   existing
ops-dashboard/         NEW (P5) Vite + React + TS
local/manifests/       + postgres.yaml (P1), redpanda.yaml (P3), ops-copilot/{capture,worker,api,dashboard,migrate}.yaml
```

Removed by the end: `store.py` (P1), `queue.py`, `scheduler.py`, `router.py` (P1/P3), `adapters/sources/` (moved to `capture/plugins/` in P3), `config/services/` (P2), the monolith `main.py` (split in P3/P5).

## P0. Prepare (small)

Tasks:
1. Ask the user to commit or stash the uncommitted M6 work so P1 starts from a clean tree. Do not commit it yourself unless asked.
2. Resume the lab (`PROGRESS.md` section 3). Keep Airflow scaled to 0 (scheduler, webserver, workers, statsd) until P4; restore the M6 mitigations listed in `PROGRESS.md` 10.1 except Airflow (k6 to 1, ArgoCD, Grafana, OpenSearch Dashboards to 1).
3. Run S1 to S5 on the current code and save `local/out/scenario-report.md` as `local/out/baseline-v1-report.md`. This is the behaviour P1 to P3 must keep.
4. Move `local/out/{incidents,notifications,deploys}` into `local/out/archive-v1/`. No data migration from SQLite; v2 starts with empty state.

Done when:
- S1 to S5 pass on current code; baseline report saved.
- `kubectl --context kind-ops-lab top nodes` recorded in `PROGRESS.md` as the resource baseline.

## P1. Postgres + durable jobs (still one pod, still in-process intake)

Goal: replace SQLite and in-memory asyncio tasks with Postgres tables and a job runner, so a verification survives a pod restart and several workers could share work.
Intake (`POST /hooks/...` -> in-process queue -> router) stays for now.

Tasks:
1. Lab Postgres: `local/manifests/postgres.yaml` (StatefulSet, 1 replica, PVC 2Gi, `nodeSelector: {pool: apps}`, Service `postgres.ops:5432`, password from Secret `ops-postgres` built from `.env` `OPS_POSTGRES_PASSWORD`).
   Make targets `db-up` (apply + wait Ready) and extend `ops-secrets` to add `OPS_DATABASE_URL`.
2. Test Postgres: `make test-db-up` runs `postgres:16` in Docker on `localhost:55432`; tests read `OPS_TEST_DATABASE_URL` (default that URL).
   A pytest fixture creates a fresh schema per test and runs migrations into it. `make ops-test` depends on the test DB being up and says so if it is not.
3. `db/migrate.py` + `db/migrations/001_init.sql` with every table from architecture section 2.4 except `capture_*` and `profiles` (those come in P2/P3).
   `python -m ops_copilot.db.migrate` is idempotent; the Deployment runs it as an initContainer for now.
4. Repositories in `db/` that replace every `Store` method (same names where the meaning is the same: `save_event`, `list_events`, `recent_deploys`, `create_run`, `update_run`, `get_run`, `list_runs`, `add_feedback`, `record_llm_run`, `llm_runs_today`, `dag_alert_*`).
   Change `recent_deploys` to read `changes`. Delete `store.py` and the SQLite PVC.
5. Incidents and notifications in Postgres: new `IncidentStore` with the `IncidentPlatform` methods (`find_open`, `open_or_get`, `post_note`, `resolve`, `list_incidents`, `record_change`) on the `incidents`, `incident_notes`, `changes` tables.
   `file_incidents` and `file_notifier` become mirrors called after the DB commit; they keep writing the same files. Record delivery result in `notifications.delivered_at` / `delivery_error`.
6. Job runner (`worker/runner.py`, `worker/jobs.py`) per architecture section 2.3: claim with `FOR UPDATE SKIP LOCKED`, lease 180 s, renew every 30 s, conditional result writes, retries with backoff, `unique_key` for recurring jobs.
   Claim query shape:
   ```sql
   UPDATE jobs SET status='leased', lease_owner=$1, lease_until=now()+interval '180 seconds', attempts=attempts+1
   WHERE id IN (SELECT id FROM jobs
                WHERE (status='queued' AND due_at<=now()) OR (status='leased' AND lease_until<now())
                ORDER BY due_at FOR UPDATE SKIP LOCKED LIMIT $2)
   RETURNING *;
   ```
7. Rewrite `DeployVerify` as jobs: `on_deploy` creates the run and the first `verify_round` job; `verify_round`, `verify_publish`, `ai_note` handlers per architecture section 4.1.
   Keep `round_status`, `breached_signals`, `_verdict`, `_markdown` as they are (move, do not rewrite).
   Supersede = mark the run `superseded` and set its queued jobs `cancelled` in one transaction.
   Persist `evidence_seq` on the run; restore `RunContext._n` from it in every job (the investigator `ToolBox` uses the same counter).
   Delete `fail_stale_runs` (leases replace it) and `DeployVerify.shutdown`.
8. `TriageAlert` becomes the `triage` job (enqueued by the router); its AI step becomes an `ai_note` job.
   `WatchDags.on_tick` becomes the recurring `dag_watch_tick` job (unique key, due every `OPS_TICK_S`); it still puts its alerts on the in-process queue in P1. Delete `scheduler.py`.
9. Settings: `OPS_DATABASE_URL`, `OPS_WORKER_ID` (default pod name from the downward API), `OPS_LEASE_S` (180), `OPS_RUNNER_CONCURRENCY` (4). Remove `OPS_DB_PATH`.
10. Deployment: drop `strategy: Recreate` and the SQLite PVC (Postgres removes the single-writer constraint) but keep 1 replica until P3.

Tests (new):
- runner: two runners never run the same job; an expired lease is reclaimed; a job that lost its lease cannot write; retry and backoff; `unique_key`.
- deploy_verify: full run with fake checks through jobs (pass, fail after `failureThreshold`, warn on no comparison), supersede cancels queued rounds, evidence ids stay unique across rounds.
- incidents: one open incident per fingerprint under concurrent `open_or_get`.

Done when:
- `make ops-test` green (all old tests ported to Postgres plus the new ones).
- S1 to S5 pass with `OPS_LLM_MODE=fake`; verdicts match `baseline-v1-report.md`.
- Resume check (new scenario S9 in `local/scenarios/run.py`): `deploy-pilot V=v2 FAULT=latency`, delete the ops-copilot pod after round 1 finished, the run continues after the pod is back and ends `fail` with rounds numbered without gaps or repeats and no run in `error`.
- `PROGRESS.md` updated (status, deviations, new env vars, new Make targets).

## P2. Service profiles next to the deployable

Goal: thresholds, metrics and verification timing come from a profile owned by the service, read from Git (architecture section 3).

Tasks:
1. `profiles/models.py`: pydantic models for `ServiceProfile`, `Archetype`, `DagDefaults`, `DagWatchList` per architecture sections 3.2 and 3.3, `extra="forbid"`, camelCase fields as in the examples.
2. Convert `config/archetypes/rtb_serving.yaml` to `kind: Archetype` (same values, new field names). Signal library files stay as they are; signal override keys map camelCase to the existing snake_case keys in one place (`profiles/resolve.py`).
3. `profiles/resolve.py`: archetype -> profile -> lab override, producing today's `ResolvedService` (callers do not change). Replace `Config._resolve` with it.
   Move `verify` into `ResolvedService` from the profile (`initialDelaySeconds` etc.), fixing today's gap where a service could not set its own timing.
4. `profiles/sources/`: the `ProfileSource` protocol and `ProfileDoc` (architecture section 3.4), registered in `registry.py` (`PROFILE_SOURCES`), configured under `profile_sources` in `config/adapters.yaml`.
   Implement `gitea_repo` (lab; extend the existing `gitea` connector with tree listing and file-at-ref reads) and `github_repo` (new read-only `github` connector, token from `GITHUB_TOKEN`, `Authorization` header only).
   Glob matching on paths happens in Python over the repo tree, so both hosts behave the same.
   Check the tree and file endpoints against each host's API docs before coding (ask the `Web search` session per CLAUDE.md; cite the URLs in the module docstrings).
   `gcs_prefix` comes in P4.
5. `profiles/sync.py` and migration `002_profiles.sql` (`profiles` table): the recurring `profile_sync` job (every 120 s, `unique_key`), `content_hash` dedup, `is_latest`, the `service -> (source, path)` index, PromQL lint of new versions (reuse `lint_config.check_config` logic per service), `read_at(path, revision)` for deploys with fallback to latest.
   `Config.resolve_service(labels)` uses the latest valid profiles.
6. Gitops seed: add `local/gitops-seed/apps/dummy-adserver/ops-profile.yaml` (today's `config/services/dummy-adserver.yaml` in the new schema, no `source` block yet) at the service root, outside `base/`, `master/`, `pilot/`.
   Confirm the ArgoCD Applications only sync those three paths, so ArgoCD ignores the profile.
   Add label `ops.service: dummy-adserver` to both Deployments (needed by P3 and P4). Push with `make seed-gitops`.
   Delete `config/services/`. Keep `config/local.yaml` overrides (lab timings).
7. ArgoCD notification template: keep `revision` (already sent) so the worker can read the profile at the deploy's commit.
8. Runs store `profile_ref` (source, path, ref) and `profile_snapshot`; `deploy_verify` reads only the snapshot after creation.
9. Invalid profile path: deploy of a service whose profile is invalid -> run `error` with the validation errors in `data.error`; no exception escapes.

Tests (new): resolution precedence, camelCase mapping, unknown field rejected, missing archetype, invalid PromQL flagged (respx-mocked Prometheus), snapshot isolation (profile changes mid-run do not change the run), sync with respx-mocked Gitea and GitHub (new file, changed file, unchanged file skipped by hash, deleted file), `read_at` hit and fallback, token never appears in logged URLs or exceptions.

Done when:
- `make ops-test` green; S1 to S4 pass with the profile read from Gitea.
- Profile change check (scenario S10): change `initialDelaySeconds` in `apps/dummy-adserver/ops-profile.yaml` and the pilot version in one commit (`local/scripts/set_profile.sh`); the new run's first round is due at the new delay, and its `profile_ref.ref` is that commit's sha (read at the deploy's revision, not the last sync).
- Invalid profile check: push a profile with an unknown field; within 2 sync intervals it is stored `valid=false`; the next pilot deploy's run ends `error` naming the field; restore the profile.
- Sync resilience check: scale Gitea to 0 for 5 min, the sync job logs errors and retries, profiles in Postgres stay usable, after Gitea is back the next sync succeeds.

## P3. Event bus and capture service split

Goal: capture becomes its own Deployment publishing to Redpanda; workers consume.
After this phase the in-process queue and the router are gone.

Tasks:
1. Lab Redpanda: `local/manifests/redpanda.yaml` (StatefulSet, 1 replica, PVC 5Gi, `--mode dev-container --smp 1 --memory 1G --overprovisioned`, Service `redpanda.ops:9092`), Job creating topics `ops.changes` (3 partitions), `ops.alerts` (3), `ops.dlq` (1), retention 7 days. Make target `bus-up`.
2. `models.py`: `Envelope` (architecture section 2.2) with `to_kafka()` / `from_kafka()`, deterministic `id` helper.
3. `bus/`: `Bus` protocol (`publish(topic, key, envelope)`, `consume(topics, group, handler)`), `KafkaBus` (aiokafka; producer `acks="all"`, `enable_idempotence=True`; consumer `enable_auto_commit=False`, commit after the handler's DB commit), `MemoryBus` for tests.
4. `capture/`: FastAPI app (`/hooks/{name}`, `/healthz`, `/readyz`), plugin registry, `capture.yaml` config (new file under `ops-copilot/config/`, flattened into the ConfigMap like the others), `capture_cursors` and `capture_status` tables (migration `003_capture.sql`), heartbeat loop.
   Port the four existing sources into plugins (`argocd_webhook`, `alertmanager_webhook`, `cdevents_webhook`, `generic_webhook`); they now return envelopes. ArgoCD version lookup uses the Deployment selected by `ops.service=<service>,track=<track>` (no profile needed).
   Webhook answers 503 when Kafka does not ack within 10 s.
5. `worker/consumers.py`: one consumer group per topic; handler = idempotent `events` insert + change apply (dedup by `dedup_key`, supersede, run + first job) or alert apply (service resolution via the latest valid profiles, `triage` job), all in one transaction; DLQ on non-transient errors.
   `dag_watch_tick` publishes alerts to `ops.alerts` with source `dag_watch`.
   Delete `queue.py`, `router.py`.
6. Entry points and manifests: `ops-capture` (uvicorn `ops_copilot.capture.app:create_app`), `ops-worker` (`python -m ops_copilot.worker`, 2 replicas, health on :8080), `ops-migrate` Job. Until P5 the worker also serves today's read API (`/api/*`) so the scenario runner works; P5 moves it.
   Separate ServiceAccounts: capture needs K8s read (deployments, replicasets) only; worker keeps the full read-only role.
7. Repoint webhooks: ArgoCD notifications `service.webhook.ops-copilot` URL -> `http://ops-capture.ops:8080` (`local/values/argocd.yaml`), Alertmanager receiver URL -> `http://ops-capture.ops:8080/hooks/alertmanager` (`local/values/kube-prometheus-stack.yaml`); `helmfile --kube-context kind-ops-lab sync` for those two releases.
8. Make: `ops-up` builds the image once and applies migrate, capture, worker; `ops-reload` restarts capture and worker; `ui` forwards capture :8082 and keeps :8080 on the worker until P5.
   Update `local/scenarios/run.py` to post webhook fixtures to :8082.
   Use fresh version labels for scenario deployments (user-approved P3 clarification); retain the
   architecture's 1800-second dedup rule and compare baseline verdicts/checks rather than literal v2 labels.

Tests (new): envelope id determinism per plugin (fixtures in `tests/fixtures/payloads/`), webhook 503 when the bus fails, consumer idempotency (same envelope twice -> one run), cross-source dedup window, supersede ordering with `MemoryBus`, DLQ on a poison message.
Integration test (`make test-int`, needs `docker`): one Redpanda container, publish -> consume -> DB row; marked so `make ops-test` skips it.

Done when:
- `make ops-test` and `make test-int` green; S1 to S5 pass through capture -> Redpanda -> worker.
- Two worker replicas: during S2 both workers claim jobs (log lines show both `worker_id`s) and the run is identical in shape to the baseline.
- Bus outage check: scale Redpanda to 0, fire the S5 fixture at capture -> 503; scale back; Alertmanager's retry delivers and one incident opens.
- Replay check: reset the `ops-worker-changes` group offset to the start (`rpk group seek ... --to start`) -> no new runs, no new incidents.
- `kubectl --context kind-ops-lab top nodes` recorded; the VM stays usable (no pods killed by probes) with Airflow at 0.

## P4. New capture plugins and DAG deploy verification

Goal: the plug-and-play promise: new change sources without worker changes, and DAG deploys verified like service deploys.

Tasks:
1. `k8s_rollout_watch`: watch Deployments with label `ops.service`; emit `ops.deploy.v1` when `status.observedGeneration >= metadata.generation` and `updatedReplicas == replicas == availableReplicas` for a generation newer than the cursor in `capture_cursors` (`deployment uid -> generation`).
   On start, existing Deployments are recorded as the baseline without emitting. Track from label `track`, version from label `version` else image tag.
   Enable it next to `argocd_webhook`; the worker's `dedup_key` keeps one run per rollout.
2. `gitea_push_webhook`: Gitea push webhook on repo `ops/dags` (create it in `local/scripts/seed_dags.sh`); emit one `ops.dag_deploy.v1` per changed DAG file (`dag_ids` from the file name convention used by `dag_factory.py`; document the convention).
3. `gcs_pubsub`: subscriber on a configured subscription; handles notifications with `eventType=OBJECT_FINALIZE` under a configured prefix; acks after Kafka ack; disabled in the lab config.
   Verify the attribute names against the Google Cloud Storage Pub/Sub notification docs (ask the `Web search` session per CLAUDE.md, cite the URL in the plugin docstring).
   Tested against the Pub/Sub emulator (`gcr.io/google.com/cloudsdktool/google-cloud-cli:emulators`) in `make test-int`, with recorded notification fixtures.
4. `firehydrant_webhook`: change events -> `ops.change.v1`, incident events -> `ops.alert.v1`, signature check with a secret from env.
   No live account: build fixtures from FireHydrant's public webhook docs (via the `Web search` session; cite the URLs in `tests/fixtures/payloads/firehydrant/README.md`). Disabled in the lab config.
5. Airflow config (architecture section 3.3): add `local/dags-seed/ops-copilot/dag-defaults.yaml` and `dag-watch.yaml` (opt in `report_03` and a few others, not all), pushed by `seed_dags.sh`; the `dags` profile source reads them; a DAG deploy event triggers an immediate `profile_sync` of that source.
   `gcs_prefix` profile source for production DAG buckets (read-only listing and reads), tested with recorded fixtures.
   `watch_dags`: thresholds from `DagDefaults.runtime` (remove the `dag_watch` block from `adapters.yaml`; `local.yaml` keeps overriding it), per-DAG alerts only for opted-in DAGs, capacity alerts unfiltered.
5b. Code context for the AI (architecture section 4.4): `github` connector `compare(repo, base, head)`, `code_diff` evidence in deploy_verify's `_ai_note`, investigator tool `code_diff`, limits and redaction (extend `util/redact.py` with GitHub token patterns).
   Unit tests with respx-mocked GitHub (normal compare, unknown ref, 401, truncation, redaction).
   Live check only on a repo the user names (see "Inputs from the user").
6. `dag_verify` playbook and checks `dag_import_errors`, `dag_run_status`, `dag_duration` (architecture section 4.2) for opted-in DAGs only, using the airflow connector (add read methods for import errors and DAG runs; keep it read-only).
7. `recent_changes` check and the investigator's change tool include all change kinds from `changes`.

Tests (new): rollout watch state machine with recorded Deployment objects (baseline, rollout in progress, complete, no-op resync), push payload to DAG ids, GCS attribute filtering, FireHydrant signature and mapping, dag checks with respx-mocked Airflow API, opt-in matching (exact id, glob, unlisted), per-DAG override merge, capacity alerts still raised when every affected DAG is unlisted.

Done when:
- `make ops-test` and `make test-int` green.
- S11: `kubectl --context kind-ops-lab -n adserver set image deploy/dummy-adserver-pilot ...` (bypassing ArgoCD, with selfHeal paused for the test) -> a `deploy_verify` run from source `k8s_rollout_watch`. Restore afterwards.
- S12: normal `deploy-pilot` with both ArgoCD and the watch enabled -> exactly one run, the other change stored with `duplicate_of`.
- S13 (Airflow up for this check only): push a `report_03` change with `FAULT=fail` through `dag_fault.sh` -> `dag_verify` run ends `fail`, one incident, AI note in fake mode.
  The same fault on a DAG not in `dag-watch.yaml` -> change recorded, no run, no per-DAG alert. Then `FAULT=none` and scale Airflow back to 0.
- Code diff check (only if the user named a repo): a deploy whose versions map to two refs of that repo shows a `diff` evidence with the commit messages in the AI note (fake mode is enough to see the evidence; no real-model run needed).
- S1 to S5 still pass.

## P5. API service and dashboard

Goal: one place to see everything.

Tasks:
1. `api/`: FastAPI app with the endpoints of architecture section 5, cursor pagination, OpenAPI tags. Move `/api/*` out of the worker (worker keeps only `/healthz`, `/readyz`).
   Consumer lag for `/api/system`: read committed offsets vs high watermarks with aiokafka admin calls, cached 15 s.
2. Manifests `ops-api` Deployment + Service; `make ui` forwards the API on :8080 (scenario runner unchanged).
3. `ops-dashboard/`: `npm create vite@latest` React + TS template, ESLint, Vitest; TanStack Query, React Router, one chart library, a markdown renderer with sanitizing.
   `npm run gen:api` generates `src/api/types.ts` from the API's `/openapi.json` (`openapi-typescript`); commit the generated file and never edit it by hand.
   Pages per architecture section 6. Keep it plain: no design system dependency, CSS modules.
4. `ops-dashboard/Dockerfile`: multi-stage (node build, nginx serve), nginx config proxies `/api` to `ops-api.ops:8080`. Make targets `dash-image`, extend `ops-up`/`ops-reload`; `make ui` forwards :8090.
5. Run detail chart: canary vs baseline value per signal per round from `verify_rounds.results[*].data.signals` (`pilot`, `master`, `breached`).

6. Easter eggs (architecture section 8): `util/eggs.py` with the pools and predicates; hook it into the verdict markdown and notification for `pass` and the low-traffic `warn`, the resolve note, startup logs, the API (`/api/teapot`, `X-Ops-Copilot-Mood` header, `easter_eggs` flag in `/api/system`); dashboard eggs in `ops-dashboard/src/eggs/` gated by that flag.

Tests: API route tests on the test DB (every endpoint, pagination, 404s, feedback validation); Vitest for data formatting helpers and the run detail page with fixture JSON; `npm run build` and `npm run lint` clean.
Easter egg tests: each trigger produces its line; the same id always gives the same line; no egg text in `fail`/`error` verdicts, open-incident notes, triage context notes, AI notes or LLM prompts (assert over every pool string); `OPS_EASTER_EGGS=0` removes all of them (backend and dashboard); verdict, evidence and run `data` are byte-identical with eggs on and off apart from the egg line.

Done when:
- `make ops-test` green, `cd ops-dashboard && npm run lint && npm test && npm run build` clean.
- During S2 (fake LLM), the dashboard at `localhost:8090` shows the run in progress with rounds appearing, then the `fail` verdict, the p99 chart breach, the incident with both notes; verified in the browser (screenshot saved to `local/out/p5-dashboard.png`).
- The System page shows capture plugins with recent heartbeats and a job queue that drains to zero after the run.
- During S1 (pass) the verdict file and dashboard show a pass footer; during S2 (fail) no egg appears anywhere for that run.
- One S2 run with `OPS_LLM_MODE=anthropic` shows the AI note with clickable evidence ids that exist in the run (the only real-model run in this plan).

## P6. Close-out: M6, hardening, docs

Tasks:
1. M6 on the new stack: Airflow up, `make scenario S=S6`, then the `report_03` `FAULT=fail` check (exactly one `DagTaskFailed` incident). Fix what the new architecture broke; record VM load.
2. Onboarding proof (old M7, scenario S7): second service `dummy-adserver-b` in namespace `adserver-b` (1 master + 1 pilot replica), deployed by a new `local/scripts/cd_deploy.sh` with `kubectl apply` (not ArgoCD) that POSTs a CDEvent to capture `/hooks/cdevents` (body shape: `tests/fixtures/payloads/cdevents/service_deployed.json`; service, track and version come from `customData`).
   Its profile is `apps/dummy-adserver-b/ops-profile.yaml` pushed to the gitops repo by the same script (the deploy itself bypasses ArgoCD; the CDEvent has no revision, so the latest synced profile is used).
   Add a provisioned Grafana alert rule on its error rate with a contact point webhook to capture `/hooks/grafana`, handled by a `generic_webhook` plugin instance with this mapping:
   ```yaml
   - name: grafana
     type: generic_webhook
     kind: alert
     items: $.alerts[*]
     map: {name: $.labels.alertname, status: $.status, severity: $.labels.severity, service: $.labels.service,
           fingerprint: $.fingerprint, starts_at: $.startsAt, labels: $.labels, annotations: $.annotations}
   ```
   S7 passes when `cd_deploy.sh v2 latency` gives a deploy event with source `cdevents`, a `fail` run, and the Grafana alert opens an incident, AND the diff for this task touches only config, scripts, manifests and profiles (no worker, playbook or check code). Scale it to 0 afterwards if the VM needs the room.
3. Carry over from old M8: `make scenarios` runs every scenario and writes the report (pass/fail, detection time, notes); `make rate RUN= RATING=` posts feedback; a FireHydrant incident sink and a disabled Slack notifier sink built only from documented payloads with unit tests (no live calls); `make all PROFILE=full` brings up the whole lab (including Postgres, Redpanda, ops-copilot, dashboard, seed-gitops, logs-setup, k6, Airflow) on a fresh VM.
4. Docs: `ops-copilot/README.md` (architecture summary pointing at `docs/ARCHITECTURE-V2.md`, how to add a capture plugin, a check, a profile source, a service profile, a DAG to the opt-in list); update `CLAUDE.md` commands and architecture sections; remove superseded text from `PROGRESS.md` and `docs/PLAN-REMAINING.md`.
5. Remove dead code and config left from v1 (grep for `OPS_DB_PATH`, `EventQueue`, `Router`, `config/services`).

Done when:
- `make nuke && make all PROFILE=full && make scenarios` passes end to end on a fresh Colima VM (S1 to S6, S8 to S13; S8 is the 90 min soak, run it last).
- `PROGRESS.md` shows v2 done and lists every deviation.

## Scenario additions

| ID | Phase | Action | Expected |
|----|-------|--------|----------|
| S9 | P1 | `deploy-pilot V=v2 FAULT=latency`, delete the ops-copilot pod (a worker pod from P3 on) after round 1 | run resumes, ends `fail`, rounds 1..n without gaps or repeats |
| S10 | P2 | change `initialDelaySeconds` in `ops-profile.yaml` and the pilot version in one commit | first round due at the new delay; run `profile_ref.ref` = that commit |
| S11 | P4 | `kubectl set image` on the pilot Deployment (ArgoCD selfHeal paused) | run created from `k8s_rollout_watch` |
| S12 | P4 | `deploy-pilot V=v2 FAULT=none` with ArgoCD and K8s watch both on | exactly one run; one change marked `duplicate_of` |
| S13 | P4 | `dag_fault.sh report_03 fail` pushed through Gitea | `dag_verify` run `fail`, one incident |

## Inputs from the user

- `GITHUB_TOKEN` in `.env`: a fine-grained, read-only token (repository permissions Contents: read, Metadata: read) limited to the repos ops-copilot must read, with an expiry. The agent never reads the value.
- Which GitHub repo(s) hold application code for the code diff live check, and how a deployed version maps to a git ref there (tag pattern or image tag = commit sha). Without it, the code diff is tested with mocks only.
- A bigger Colima VM, if a phase's resource check says the lab does not fit.

## Risks to watch

- VM capacity: Redpanda (1 GB), Postgres, three Python Deployments and nginx come on top of a VM that Airflow already saturates. Measure after each phase; if it does not fit, ask the user (bigger Colima VM, or fewer lab components running per phase).
- Duplicate deploy reports from several sources: covered by `dedup_key`; if versions are not set consistently (no `version` label), dedup fails open (two runs) and the second supersedes the first. Log it; do not guess versions.
- Profile read at the deploy's revision needs a `revision` on the deploy event; K8s watch and CDEvents deploys have none and use the latest synced profile (up to 120 s old).
- GitHub API rate limits (5000 requests per hour for a token): the sync lists trees, not single files, and skips unchanged content; log remaining quota from the response headers.
- Kafka down: webhooks return 503 and rely on sender retries. Check in P3 whether ArgoCD notifications retry a failed webhook (log the answer in `PROGRESS.md`); if not, a deploy can be missed while the bus is down. The K8s rollout watch (cursor-based) covers that gap once P4 is in.
