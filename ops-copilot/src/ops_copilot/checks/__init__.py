from .error_templates import ErrorTemplates
from .new_error_logs import NewErrorLogs
from .pilot_vs_master import PilotVsMaster
from .pod_health import PodHealth

CHECKS = {c.name: c for c in (PilotVsMaster(), NewErrorLogs(), PodHealth(), ErrorTemplates())}
