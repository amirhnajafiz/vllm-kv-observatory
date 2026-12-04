"""Writes dist/dashboards/*.json: dashboards 1 to 3 in the form Grafana's import takes.

    python grafana/export.py            (make export)

The import form asks for the Prometheus datasource on import (`__inputs` DS_PROMETHEUS),
names what it needs (`__requires`), has no id and version 1, and turns off the annotation
queries that only this repository's scenarios and alert rules fill.
"""

import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "dashboards")
DIST = os.path.join(os.path.dirname(HERE), "dist", "dashboards")
IMPORTABLE = ["kvobs-1-overview.json", "kvobs-2-queue.json", "kvobs-3-tiers.json"]
GRAFANA_VERSION = "12.2.0"
OPTIONAL_ANNOTATIONS = {"Scenarios", "KV alerts"}


def panel_types(panels):
    for panel in panels:
        yield panel["type"]
        yield from panel_types(panel.get("panels") or [])


def import_form(dashboard):
    found = copy.deepcopy(dashboard)
    found["id"] = None
    found["version"] = 1
    found.pop("iteration", None)
    for variable in found["templating"]["list"]:
        if variable["type"] == "datasource":
            variable["current"] = {"selected": False, "text": "${DS_PROMETHEUS}", "value": "${DS_PROMETHEUS}"}
    for annotation in found["annotations"]["list"]:
        if annotation.get("name") in OPTIONAL_ANNOTATIONS:
            annotation["enable"] = False
    requires = [{"type": "grafana", "id": "grafana", "name": "Grafana", "version": GRAFANA_VERSION},
                {"type": "datasource", "id": "prometheus", "name": "Prometheus", "version": "1.0.0"}]
    for kind in sorted(set(panel_types(found["panels"])) - {"row"}):
        requires.append({"type": "panel", "id": kind, "name": kind, "version": ""})
    head = {"__inputs": [{"name": "DS_PROMETHEUS", "label": "Prometheus", "description": "The Prometheus that "
                          "scrapes your vLLM's /metrics", "type": "datasource", "pluginId": "prometheus",
                          "pluginName": "Prometheus"}],
            "__elements": {}, "__requires": requires}
    head.update(found)
    return head


def main():
    os.makedirs(DIST, exist_ok=True)
    for name in IMPORTABLE:
        with open(os.path.join(SOURCE, name)) as handle:
            dashboard = json.load(handle)
        out = os.path.join(DIST, name)
        with open(out, "w") as handle:
            json.dump(import_form(dashboard), handle, indent=2)
            handle.write("\n")
        print("wrote", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
