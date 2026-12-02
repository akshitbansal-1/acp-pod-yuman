SHELL := /bin/bash
REPO_ROOT := $(shell pwd)
PROFILE ?= core
COLIMA_PROFILE ?= ops-lab
COLIMA_CPU ?= 8
COLIMA_MEM ?= 10
CLUSTER := ops-lab
KCTX := kind-$(CLUSTER)
# Every cluster call is pinned to the local kind cluster; never rely on the current context
# (the shell may point at a production cluster).
KUBECTL := kubectl --context $(KCTX)
export REPO_ROOT

-include .env
export
ANTHROPIC_FROM_ENV_FILE := $(foreach v,ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL,$(if $(filter file,$(origin $(v))),$(v)))

.PHONY: bus-up test-int db-up test-db-up test-db-check airflow-up airflow-setup seed-dags dag-fault nodepool-full nodepool-free logs-setup scenario lint-config ops-image ops-config ops-secrets ops-up ops-reload ops-test adserver-image seed-gitops k6 deploy-pilot promote reset load prereqs colima-up cluster-up platform-up seed ui ui-stop down nuke all

prereqs:
	@for b in colima docker docker-buildx kind kubectl helm helmfile uv jq yq; do \
	  command -v $$b >/dev/null || echo "MISSING: $$b"; done; \
	  helm plugin list | grep -q '^diff' || echo "MISSING: helm plugin diff"; \
	  echo "prereq check done"

colima-up:
	colima start -p $(COLIMA_PROFILE) --cpu $(COLIMA_CPU) --memory $(COLIMA_MEM) --disk 80 \
	  --vm-type vz --mount-type virtiofs --mount "$(REPO_ROOT):w"
	docker context use colima-$(COLIMA_PROFILE) >/dev/null
	colima ssh -p $(COLIMA_PROFILE) -- sudo sysctl -w vm.max_map_count=262144
	colima ssh -p $(COLIMA_PROFILE) -- sudo sysctl -w fs.inotify.max_user_instances=512
	colima ssh -p $(COLIMA_PROFILE) -- sudo sysctl -w fs.inotify.max_user_watches=524288

cluster-up:
	@mkdir -p local/out
	envsubst '$$REPO_ROOT' < local/kind.yaml.tmpl > local/kind.yaml
	kind get clusters | grep -qx $(CLUSTER) || kind create cluster --config local/kind.yaml
	$(KUBECTL) taint nodes -l pool=airflow-workers dedicated=airflow:NoSchedule --overwrite

platform-up:
	@test -n "$$GITEA_ADMIN_PASSWORD" || (echo "set GITEA_ADMIN_PASSWORD in .env"; exit 1)
	cd local && helmfile --kube-context $(KCTX) -l tier=core sync $(if $(filter full,$(PROFILE)),&& helmfile --kube-context $(KCTX) -l 'tier=full,name!=airflow' sync,)

# Creates empty ops/gitops repo via Gitea API (needs port-forward; make ui or this target's own).
seed:
	@$(KUBECTL) -n gitea port-forward svc/gitea-http 3001:3000 >/dev/null 2>&1 & echo $$! > /tmp/ops-seed-pf.pid; sleep 3; \
	for r in gitops dags; do \
	  curl -s -o /dev/null -w "repo $$r: %{http_code}\n" -u ops:$$GITEA_ADMIN_PASSWORD \
	    -H 'Content-Type: application/json' -d "{\"name\":\"$$r\",\"default_branch\":\"main\"}" \
	    http://localhost:3001/api/v1/user/repos; done; \
	kill $$(cat /tmp/ops-seed-pf.pid)

ui:
	@mkdir -p local/out/.pf
	@pf() { $(KUBECTL) -n $$1 port-forward svc/$$2 $$3 >/dev/null 2>&1 & echo $$! >> local/out/.pf/pids; }; \
	rm -f local/out/.pf/pids; \
	pf argocd argocd-server 8081:80; \
	pf monitoring kube-prometheus-stack-grafana 3000:80; \
	pf gitea gitea-http 3001:3000; \
	pf ops ops-copilot 8080:8080; \
	pf ops ops-capture 8082:8080; \
	pf ops ops-api 8083:8080; \
	pf ops ops-dashboard 8090:8080; \
	pf logging opensearch-dashboards 5601:5601; \
	pf logging opensearch-cluster-master 9200:9200; \
	pf monitoring kube-prometheus-stack-prometheus 9090:9090; \
	pf monitoring kube-prometheus-stack-alertmanager 9093:9093; \
	echo "ops-worker :8080  ops-capture :8082  ops-api :8083  ops-dashboard :8090  Dashboards :5601  OpenSearch :9200  ArgoCD :8081  Grafana :3000  Gitea :3001  Prometheus :9090  Alertmanager :9093"

ui-stop:
	@test -f local/out/.pf/pids && xargs kill < local/out/.pf/pids; rm -f local/out/.pf/pids; true

down: ui-stop
	kind delete cluster --name $(CLUSTER)

nuke: down
	colima delete -p $(COLIMA_PROFILE) -f

all: colima-up cluster-up platform-up seed

adserver-image:
	DOCKER_BUILDKIT=0 docker build -t dummy-adserver:1.0.0 local/dummy-adserver
	kind load docker-image dummy-adserver:1.0.0 --name $(CLUSTER)

# needs `make ui` running (Gitea on :3001)
seed-gitops: adserver-image
	local/scripts/seed_gitops.sh

k6:
	$(KUBECTL) apply -f local/manifests/k6.yaml

deploy-pilot:
	@test -n "$(V)" || (echo "usage: make deploy-pilot V=v2 FAULT=latency"; exit 1)
	local/scripts/deploy_pilot.sh $(V) $(or $(FAULT),none)

promote:
	local/scripts/promote.sh

reset:
	local/scripts/reset.sh

load:
	$(KUBECTL) -n load set env deploy/k6 RATE=$(or $(RATE),200)

# ---- Airflow (M6; excluded from platform-up PROFILE=full) ----
airflow-up:
	cd local && helmfile --kube-context $(KCTX) -l name=airflow sync

# creates ml_pool; needs the Airflow webserver Running
airflow-setup:
	local/scripts/airflow_setup.sh

# needs `make ui` (Gitea on :3001)
seed-dags:
	local/scripts/seed_dags.sh

dag-fault:
	@test -n "$(DAG)" || (echo "usage: make dag-fault DAG=report_03 FAULT=fail|slow|none"; exit 1)
	local/scripts/dag_fault.sh $(DAG) $(or $(FAULT),none)

nodepool-full:
	local/scripts/nodepool_full.sh

nodepool-free:
	local/scripts/nodepool_free.sh

# ---- ops-copilot ----
bus-up:
	bash local/scripts/bus_up.sh

db-up: ops-secrets
	bash local/scripts/db_up.sh

test-db-up:
	bash local/scripts/test_db_up.sh

test-db-check:
	@cd ops-copilot && uv run python ../local/scripts/test_db_check.py

ops-test: test-db-check
	cd ops-copilot && uv run ruff check . && uv run pytest -q -m 'not integration'

test-int: test-db-check
	cd ops-copilot && uv run pytest -q -m integration

ops-image:
	DOCKER_BUILDKIT=0 docker build -t ops-copilot:dev ops-copilot
	bash local/scripts/load_ops_image.sh

# Config tree -> one flat ConfigMap; "/" in paths becomes "__" (the app maps it back).
ops-config:
	$(KUBECTL) apply -f local/manifests/ops-copilot/namespace.yaml
	cd ops-copilot/config && $(KUBECTL) -n ops create configmap ops-copilot-config \
	  $$(find . -type f -name '*.yaml' | sed 's|^\./||' | while read f; do printf -- "--from-file=%s=%s " "$$(echo $$f | sed 's|/|__|g')" "$$f"; done) \
	  --dry-run=client -o yaml | $(KUBECTL) apply -f -

ops-secrets:
	$(KUBECTL) apply -f local/manifests/ops-copilot/namespace.yaml
	@python3 local/scripts/ops_secrets.py

ops-up: db-up bus-up ops-image ops-config
	$(KUBECTL) apply -f local/manifests/ops-copilot/rbac.yaml
	$(KUBECTL) -n ops delete job/ops-migrate --ignore-not-found --wait=true
	$(KUBECTL) apply -f local/manifests/ops-copilot/migrate.yaml
	$(KUBECTL) -n ops wait --for=condition=complete job/ops-migrate --timeout=180s
	$(KUBECTL) -n ops delete deploy/ops-copilot --ignore-not-found --wait=true
	@set -e; existing="$$( $(KUBECTL) -n ops get deploy ops-capture ops-worker --ignore-not-found \
	  -o custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas --no-headers | awk '$$2 > 0 {print "deployment/" $$1}' )"; \
	$(KUBECTL) apply -f local/manifests/ops-copilot/deployment.yaml; \
	if [[ -n "$$existing" ]]; then $(KUBECTL) -n ops rollout restart $$existing; fi
	$(KUBECTL) -n ops rollout status deploy/ops-capture --timeout=180s
	$(KUBECTL) -n ops rollout status deploy/ops-worker --timeout=180s

ops-reload: ops-image ops-config
	$(KUBECTL) -n ops rollout restart deploy/ops-capture deploy/ops-worker
	$(KUBECTL) -n ops rollout status deploy/ops-capture --timeout=180s
	$(KUBECTL) -n ops rollout status deploy/ops-worker --timeout=180s

# ---- API service and dashboard (PLAN-V2 P5) ----
api-up: ops-image ops-config
	$(KUBECTL) apply -f local/manifests/ops-api/
	$(KUBECTL) -n ops rollout restart deploy/ops-api
	$(KUBECTL) -n ops rollout status deploy/ops-api --timeout=180s

dash-image:
	DOCKER_BUILDKIT=0 docker build -t ops-dashboard:dev ops-dashboard
	kind load docker-image ops-dashboard:dev --name $(CLUSTER) --nodes $(CLUSTER)-worker

dash-up: dash-image
	$(KUBECTL) apply -f local/manifests/ops-dashboard/
	$(KUBECTL) -n ops rollout restart deploy/ops-dashboard
	$(KUBECTL) -n ops rollout status deploy/ops-dashboard --timeout=120s

lint-config:
	cd ops-copilot && OPS_CONFIG_DIR=config uv run python -m ops_copilot.lint_config

scenario:
	@test -n "$(S)" || (echo "usage: make scenario S=S2"; exit 1)
	python3 local/scenarios/run.py $(S)

# Index pattern `logs` (id=logs) used by the Discover links in evidence. Needs `make ui`.
logs-setup:
	curl -s -X POST localhost:5601/api/saved_objects/index-pattern/logs -H 'osd-xsrf: true' \
	  -H 'Content-Type: application/json' \
	  -d '{"attributes":{"title":"logs-*","timeFieldName":"@timestamp"}}' | head -c 200; echo
