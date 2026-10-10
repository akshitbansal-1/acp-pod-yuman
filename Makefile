SHELL := /bin/bash
REPO_ROOT := $(shell pwd)
PROFILE ?= core
COLIMA_PROFILE ?= ops-lab
COLIMA_CPU ?= 6
COLIMA_MEM ?= 12
CLUSTER := ops-lab
export REPO_ROOT

-include .env
export

.PHONY: ops-image ops-config ops-secrets ops-up ops-reload ops-test adserver-image seed-gitops k6 deploy-pilot promote reset load prereqs colima-up cluster-up platform-up seed ui ui-stop down nuke all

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
	kubectl config use-context kind-$(CLUSTER)
	kubectl taint nodes -l pool=airflow-workers dedicated=airflow:NoSchedule --overwrite

platform-up:
	@test -n "$$GITEA_ADMIN_PASSWORD" || (echo "set GITEA_ADMIN_PASSWORD in .env"; exit 1)
	cd local && helmfile -l tier=core sync $(if $(filter full,$(PROFILE)),&& helmfile -l tier=full sync,)

# Creates empty ops/gitops repo via Gitea API (needs port-forward; make ui or this target's own).
seed:
	@kubectl -n gitea port-forward svc/gitea-http 3001:3000 >/dev/null 2>&1 & echo $$! > /tmp/ops-seed-pf.pid; sleep 3; \
	for r in gitops dags; do \
	  curl -s -o /dev/null -w "repo $$r: %{http_code}\n" -u ops:$$GITEA_ADMIN_PASSWORD \
	    -H 'Content-Type: application/json' -d "{\"name\":\"$$r\",\"default_branch\":\"main\"}" \
	    http://localhost:3001/api/v1/user/repos; done; \
	kill $$(cat /tmp/ops-seed-pf.pid)

ui:
	@mkdir -p local/out/.pf
	@pf() { kubectl -n $$1 port-forward svc/$$2 $$3 >/dev/null 2>&1 & echo $$! >> local/out/.pf/pids; }; \
	rm -f local/out/.pf/pids; \
	pf argocd argocd-server 8081:80; \
	pf monitoring kube-prometheus-stack-grafana 3000:80; \
	pf gitea gitea-http 3001:3000; \
	pf ops ops-copilot 8080:8080; \
	pf monitoring kube-prometheus-stack-prometheus 9090:9090; \
	pf monitoring kube-prometheus-stack-alertmanager 9093:9093; \
	echo "ops-copilot :8080  ArgoCD :8081  Grafana :3000  Gitea :3001  Prometheus :9090  Alertmanager :9093"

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
	kubectl apply -f local/manifests/k6.yaml

deploy-pilot:
	@test -n "$(V)" || (echo "usage: make deploy-pilot V=v2 FAULT=latency"; exit 1)
	local/scripts/deploy_pilot.sh $(V) $(or $(FAULT),none)

promote:
	local/scripts/promote.sh

reset:
	local/scripts/reset.sh

load:
	kubectl -n load set env deploy/k6 RATE=$(or $(RATE),200)

# ---- ops-copilot ----
ops-test:
	cd ops-copilot && uv run ruff check . && uv run pytest -q

ops-image:
	DOCKER_BUILDKIT=0 docker build -t ops-copilot:dev ops-copilot
	kind load docker-image ops-copilot:dev --name $(CLUSTER)

# Config tree -> one flat ConfigMap; "/" in paths becomes "__" (the app maps it back).
ops-config:
	kubectl apply -f local/manifests/ops-copilot/namespace.yaml
	cd ops-copilot/config && kubectl -n ops create configmap ops-copilot-config \
	  $$(find . -type f -name '*.yaml' | sed 's|^\./||' | while read f; do printf -- "--from-file=%s=%s " "$$(echo $$f | sed 's|/|__|g')" "$$f"; done) \
	  --dry-run=client -o yaml | kubectl apply -f -

ops-secrets:
	kubectl apply -f local/manifests/ops-copilot/namespace.yaml
	kubectl -n ops create secret generic ops-copilot-secrets \
	  --from-literal=ANTHROPIC_API_KEY="$$ANTHROPIC_API_KEY" \
	  --from-literal=AIRFLOW_USER="$$AIRFLOW_USER" --from-literal=AIRFLOW_PASSWORD="$$AIRFLOW_PASSWORD" \
	  --dry-run=client -o yaml | kubectl apply -f -

ops-up: ops-image ops-config ops-secrets
	kubectl apply -f local/manifests/ops-copilot/
	kubectl -n ops rollout restart deploy/ops-copilot
	kubectl -n ops rollout status deploy/ops-copilot --timeout=180s

ops-reload: ops-image ops-config
	kubectl -n ops rollout restart deploy/ops-copilot
	kubectl -n ops rollout status deploy/ops-copilot --timeout=180s
