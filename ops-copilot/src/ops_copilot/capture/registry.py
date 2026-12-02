from ops_copilot.capture.plugins.alertmanager import AlertmanagerPlugin
from ops_copilot.capture.plugins.argocd import ArgoCDPlugin
from ops_copilot.capture.plugins.cdevents import CDEventsPlugin
from ops_copilot.capture.plugins.generic import GenericPlugin

PLUGINS = {
    "argocd_webhook": ArgoCDPlugin,
    "alertmanager_webhook": AlertmanagerPlugin,
    "cdevents_webhook": CDEventsPlugin,
    "generic_webhook": GenericPlugin,
}
