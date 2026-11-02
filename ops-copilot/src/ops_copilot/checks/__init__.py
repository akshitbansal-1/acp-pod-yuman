from .error_templates import ErrorTemplates
from .firing_alerts import FiringAlerts
from .k8s_snapshot import K8sSnapshot
from .new_error_logs import NewErrorLogs
from .pilot_vs_master import PilotVsMaster
from .pod_health import PodHealth
from .recent_changes import RecentChanges

CHECKS = {c.name: c for c in (PilotVsMaster(), NewErrorLogs(), PodHealth(), ErrorTemplates(),
                              RecentChanges(), FiringAlerts(), K8sSnapshot())}
