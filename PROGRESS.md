# PROGRESS
Current milestone: M4 done, next M5

## Checklist
### M0
- [x] Repo skeleton: .gitignore, .env.example, Makefile
- [x] Colima start + sysctls; kind cluster from template; taint airflow node
- [x] helmfile with 7 releases, tier labels, pinned versions; values for core releases
- [x] make seed: Gitea admin + empty ops/gitops repo

## Log
- 2026-10-09: installed kind, helmfile, yq via brew; helm-diff needed --verify=false (Helm 4). Pinned chart versions.

## Deviations from plan
- Airflow chart pinned to 1.16.0 (Airflow 2.10.5); chart 1.17+ ships Airflow 3.x.
- Helm is v4.3.0; helm-diff plugin installed with --verify=false.
- Colima uses a dedicated profile `ops-lab` (variable COLIMA_PROFILE) so existing `default` VM is untouched.
- seed also creates empty ops/dags repo (needed in M6; harmless).
- Alertmanager chart default routes (Watchdog/InfoInhibitor) reference receiver "null"; added `null` receiver alongside ops-copilot in kube-prometheus-stack values.
- 2026-10-09: M0 Done-when all verified: nodes labeled, gitea/argocd/monitoring pods Ready, UIs respond via make ui, hostPath /ops-out write visible on Mac.
- Colima VM sized 6cpu/10GB (Mac has 16GB); previous `default` VM stopped (incl. container breathify-postgres) — restart with `colima start`.
- Service names match plan defaults (gitea-http, argocd-server, kube-prometheus-stack-*).
- buildx plugin exits 255 silently in the agent shell; Makefile builds with DOCKER_BUILDKIT=0 (legacy builder). Works fine for this simple image.
- ArgoCD apps race on CreateNamespace on first sync; added retry policy to Applications.
- 2026-10-09: M1 verified. Pilot share ~20% (30.7 vs 127 rps). deploy-pilot v2 latency: pilot p99 133ms vs master 44ms after ~2 min. reset returns both tracks to v1/none.
- Note for M3: baseline p99 sits near 43ms but spikes toward ~100ms right after pod start (0.5% timeouts at 120ms); skip rounds during warmup.

### M1 (all done)
- [x] dummy-adserver app + Dockerfile + unit tests per FAULT mode
- [x] GitOps seed + Applications applied
- [x] PodMonitor, PrometheusRule, k6
- [x] deploy_pilot.sh, promote.sh, reset.sh; Make targets

### M2
- [x] Project setup: pyproject (uv), FastAPI app, settings, config loader (local.yaml merged last), registry, SQLite store (WAL), asyncio queue + 4 workers, scheduler
- [x] Models (section 4, check/evidence only; investigator models come in M5)
- [x] Source adapters argocd, alertmanager, cdevents, generic with fixture tests
- [x] Sinks file_incidents, file_notifier; API endpoints
- [x] Connectors prometheus, alertmanager, kubernetes + healthchecks; /readyz
- [x] K8s manifests, ArgoCD notifications values, Alertmanager receiver
- [x] Router: deploy -> record_change only; alert -> incident + placeholder note

- 2026-10-10: M2 built. 22 unit tests, ruff clean. ops-copilot deployed (make ops-up), /readyz all connectors OK (RBAC works).
- ArgoCD trigger `oncePer: sync.revision` also fired for the *master* app on any commit (revision changes though nothing deployed) -> would wrongly supersede pilot verification in M3. Changed to `oncePer: operationState.finishedAt`.
- ConfigMap cannot hold paths: `make ops-config` flattens config/ ("/" -> "__"), loader maps back.
- IncidentPlatform gained `find_open(fingerprint)` and `list_incidents()` (needed for dedup / resolve / API).
- ops-copilot Deployment uses strategy Recreate (SQLite on RWO PVC).
- uv resolved Python 3.13 locally; image is 3.12.

### M3
- [x] Signal library, archetype, service file, `make lint-config` (also runs at ops-copilot startup)
- [x] pilot_vs_master and pod_health checks (+ unit tests, fake Prometheus / fake pods)
- [x] deploy_verify playbook (no logs, no AI), verdict files, notifications, DeployVerificationFailed incident
- [x] Scenario runner local/scenarios/run.py (S1, S2, S3, S8); `make scenario S=S2`
- [ ] S1, S2, S3, S8 pass against the cluster
- 2026-10-10: M3 code written; 51 unit tests, ruff clean.
- error_rate signal query changed vs plan: `(5xx rate or <total rate>*0) / total rate`. Plan's version drops the track entirely when no 5xx series exists (ratio vector empty), so the signal would be skipped exactly when things are healthy.
- Verdict rule: fail = 2 consecutive failing rounds; warn = any warn/fail round (not consecutive) or no round could compare (insufficient traffic); pass otherwise. Plan only said "warn if any round warned"; a lone fail round that recovers is also reported as warn.
- Runs left `running` by a previous process are marked `error` at startup.
- `make ops-reload` breaks the :8080 port-forward; rerun `make ui-stop ui`.

### State at end of session (2026-10-10 ~11:10 UTC)
- M3: S1, S2, S3 PASS. S8 was running in background (log /tmp/scen18.log, report local/out/scenario-report.md when done): iteration 1 done (rounds warn,pass x9 = not fail), iterations 2-5 pending.
- M3 + M4 code is UNCOMMITTED in the repo. 76 unit tests pass, ruff clean.
- M4 written locally, not deployed: util/redact.py, util/logtemplate.py, connectors/opensearch.py, checks new_error_logs + error_templates, archetype now lists new_error_logs, S4 in scenario runner, Makefile `logs-setup` + `platform-up PROFILE=full` (airflow excluded via name!=airflow).
- M4 remaining: after S8 ends -> `make platform-up PROFILE=full`, `make ui-stop ui`, `make logs-setup`, confirm logs-* has kubernetes.labels.track, `make ops-reload`, `make lint-config`, run S4 then S1-S3.
- Open risk: do not run ops-reload / helm installs while a scenario is running (it kills the verify runs).
- 2026-10-28: S8 PASS (v2:warn v3..v6:pass, none fail). M3 done. Cluster VM was down after reboot; shell kube context pointed at a PRODUCTION GKE cluster, so every kubectl/helmfile call in Makefile, scripts and scenario runner is now pinned to `kind-ops-lab`.
- Lab tuning (deviation): service overrides bid_rate max_rel_change 0.06 and timeout_rate max_rel_change 1.0 / min_abs 0.004. At ~40 pilot rps the archetype thresholds flapped (bid_rate -3.16% in S4, -3.3% in S2, S8 first run warn). Real faults: nobid -15%.

### M3 / M4 final
- [x] S1, S2, S3, S8 pass (M3). S4 passes; S1-S3 re-run with logs in the loop and pass (M4).
- [x] OpenSearch + Dashboards + Fluent Bit installed (`make platform-up PROFILE=full`, Airflow excluded); `logs-*` has dummy-adserver docs with `kubernetes.labels.track`; `make logs-setup` creates index pattern `logs`.
- new_error_logs rate rule: flagged only if >= 3x master rate per request AND ~3 Poisson sigma above master's expected count (S1 flapped on 5 vs 7 baseline errors).
- Slow first-time image pulls (opensearch 3.9.0 ~10 min); Fluent Bit readiness stays 0/1 for a while until OpenSearch is up.
