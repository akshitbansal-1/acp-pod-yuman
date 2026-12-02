"""Maps config `type` strings to classes. Adding a tool = one class + one line here + config."""
from .adapters.sinks.file_incidents import FileIncidents
from .adapters.sinks.file_notifier import FileNotifier
from .adapters.sources.alertmanager import AlertmanagerSource
from .adapters.sources.argocd import ArgoCDSource
from .adapters.sources.cdevents import CDEventsSource
from .adapters.sources.generic import GenericSource
from .connectors.airflow import AirflowConnector
from .connectors.alertmanager import AlertmanagerConnector
from .connectors.gitea import GiteaConnector
from .connectors.github import GitHubConnector
from .connectors.kubernetes import KubernetesConnector
from .connectors.opensearch import OpenSearchConnector
from .connectors.prometheus import PrometheusConnector
from .profiles.sources.gitea_repo import GiteaRepoSource
from .profiles.sources.github_repo import GitHubRepoSource

SOURCES = {
    "argocd": ArgoCDSource,
    "alertmanager": AlertmanagerSource,
    "cdevents": CDEventsSource,
    "generic": GenericSource,
}
INCIDENT_PLATFORMS = {"file_incidents": FileIncidents}
NOTIFIERS = {"file_notifier": FileNotifier}
PROFILE_SOURCES = {"gitea_repo": GiteaRepoSource, "github_repo": GitHubRepoSource}
CONNECTORS = {
    "prometheus": PrometheusConnector,
    "alertmanager": AlertmanagerConnector,
    "kubernetes": KubernetesConnector,
    "opensearch": OpenSearchConnector,
    "gitea": GiteaConnector,
    "github": GitHubConnector,
    "airflow": AirflowConnector,
}
