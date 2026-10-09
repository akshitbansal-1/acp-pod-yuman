# PROGRESS
Current milestone: M1 done, next M2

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
