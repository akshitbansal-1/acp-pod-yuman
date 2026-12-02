import asyncio

from kubernetes import client, config


class KubernetesConnector:
    """Read-only. Methods are sync (the client is sync); call via asyncio.to_thread."""

    def __init__(self, cfg: dict):
        self.in_cluster = cfg.get("in_cluster", True)
        self._core = None
        self._apps = None

    def _init(self) -> None:
        if self._core:
            return
        if self.in_cluster:
            config.load_incluster_config()
        else:
            config.load_kube_config()
        self._core = client.CoreV1Api()
        self._apps = client.AppsV1Api()

    def list_pods(self, namespace: str, label_selector: str = ""):
        self._init()
        return self._core.list_namespaced_pod(namespace, label_selector=label_selector).items

    def list_pods_on_node(self, node_name: str):
        self._init()
        return self._core.list_pod_for_all_namespaces(
            field_selector=f"spec.nodeName={node_name}").items

    def list_events(self, namespace: str):
        self._init()
        return self._core.list_namespaced_event(namespace).items

    def list_nodes(self, label_selector: str = ""):
        self._init()
        return self._core.list_node(label_selector=label_selector).items

    def list_deployments(self, namespace: str, label_selector: str = ""):
        self._init()
        return self._apps.list_namespaced_deployment(namespace, label_selector=label_selector).items

    def list_all_deployments(self, label_selector: str = ""):
        self._init()
        return self._apps.list_deployment_for_all_namespaces(label_selector=label_selector).items

    async def healthcheck(self) -> tuple[bool, str]:
        try:
            def probe():
                self._init()
                self._core.list_namespace(limit=1)
            await asyncio.to_thread(probe)
            return True, "ok"
        except Exception as e:
            return False, str(e)
