"""The rules the importable dashboards keep, and the metric names of dashboards and rules."""

import json
import re
from pathlib import Path

import dashboards
import export
import metric_names
import pytest

ROOT = Path(__file__).resolve().parents[1]
FILES = sorted((ROOT / "grafana" / "dashboards").glob("*.json"))
IMPORTABLE = [path for path in FILES if path.name in export.IMPORTABLE]
HEADLINE = "Reuse offered against achieved"
ALLOWED_KVOBS_OUTSIDE_LAB = {"kvobs_offered_reusable_tokens_total", "kvobs_offered_prompt_tokens_total"}
EXTERNAL_IN_LAB = re.compile(r"^(node_|DCGM_)")


def load(path):
    return json.loads(path.read_text())


def walk(panels, lab=False):
    """`(panel, in_lab_row)` for every panel, rows opened."""
    for panel in panels:
        if panel["type"] == "row":
            yield from walk(panel.get("panels") or [], lab=panel.get("collapsed", False) and "Lab" in panel["title"])
        else:
            yield panel, lab


def exprs(panel):
    return [t["expr"] for t in panel.get("targets", []) if "expr" in t]


def test_the_files_are_what_the_generator_writes():
    assert dashboards.main(["--check"]) == 0


def test_four_dashboards_with_stable_uids_titles_and_tag():
    found = {load(path)["uid"]: load(path) for path in FILES}
    assert sorted(found) == ["kvobs-1", "kvobs-2", "kvobs-3", "kvobs-4"]
    assert found["kvobs-1"]["title"] == "vLLM KV Cache / Overview"
    assert found["kvobs-2"]["title"] == "vLLM KV Cache / Queue and head-of-line"
    assert found["kvobs-3"]["title"] == "vLLM KV Cache / Tiers"
    for dashboard in found.values():
        assert "vllm-kv-cache" in dashboard["tags"]
        assert dashboard["time"]["from"] == "now-30m" and dashboard["refresh"] == "5s"
        assert any(link.get("tags") == ["vllm-kv-cache"] for link in dashboard["links"])


@pytest.mark.parametrize("path", IMPORTABLE, ids=lambda path: path.name)
def test_importable_dashboards_use_only_vllm_series_outside_the_lab_row(path):
    dashboard = load(path)
    for panel, lab in walk(dashboard["panels"]):
        for expr in exprs(panel):
            names = metric_names.names_in(expr)
            kvobs = {name for name in names if name.startswith("kvobs")}
            if lab:
                continue
            assert not any(EXTERNAL_IN_LAB.match(name) for name in names), (panel["title"], expr)
            if panel["title"] == HEADLINE:
                assert kvobs <= ALLOWED_KVOBS_OUTSIDE_LAB, (panel["title"], expr)
            else:
                assert not kvobs, (panel["title"], expr)


@pytest.mark.parametrize("path", IMPORTABLE, ids=lambda path: path.name)
def test_importable_dashboards_have_no_fixed_datasource_and_filter_every_vllm_query(path):
    dashboard = load(path)
    names = [variable["name"] for variable in dashboard["templating"]["list"]]
    assert names[:4] == ["datasource", "job", "instance", "model_name"]
    for panel, _ in walk(dashboard["panels"]):
        if panel["type"] == "text":
            continue
        assert panel["datasource"]["uid"] == "${datasource}", panel["title"]
        for target in panel["targets"]:
            assert target["datasource"]["uid"] == "${datasource}", panel["title"]
        for expr in exprs(panel):
            for match in re.finditer(r"vllm:[a-z0-9_]+(\{[^}]*\})?", expr):
                assert match.group(1) and 'job=~"$job"' in match.group(1), (panel["title"], expr)
            assert "[1m]" not in expr and "[15s]" not in expr, (panel["title"], expr)
    for annotation in dashboard["annotations"]["list"]:
        uid = annotation["datasource"]["uid"]
        assert uid in ("-- Grafana --", "${datasource}")


def test_every_panel_says_what_a_bad_shape_looks_like():
    for path in FILES:
        for panel, _ in walk(load(path)["panels"]):
            if panel["type"] != "text":
                assert len(panel.get("description", "")) > 30, (path.name, panel["title"])


def test_the_headline_panel_is_the_first_of_the_reuse_row_and_fills_the_gap():
    panels = load(ROOT / "grafana" / "dashboards" / "kvobs-1-overview.json")["panels"]
    titles = [panel["title"] for panel in panels]
    reuse = next(i for i, title in enumerate(titles) if title.startswith("Reuse:"))
    headline = panels[reuse + 1]
    assert headline["title"] == HEADLINE
    offered = [o for o in headline["fieldConfig"]["overrides"] if o["matcher"]["options"] == "offered by the workload"]
    properties = {p["id"]: p["value"] for p in offered[0]["properties"]}
    assert properties["custom.fillBelowTo"] == "achieved: all caches"
    assert properties["custom.lineStyle"]["fill"] == "dash"
    assert "workload exporter" in headline["description"] and "github.com" in headline["description"]


def test_lab_panels_live_in_one_collapsed_row_at_the_bottom():
    for path in IMPORTABLE:
        panels = load(path)["panels"]
        labs = [panel for panel in panels if panel["type"] == "row" and "Lab" in panel["title"]]
        if labs:
            assert len(labs) == 1 and labs[0]["collapsed"] and panels[-1] is labs[0]


def rule_exprs():
    import yaml

    for name in ("recording.yml", "alerts.yml"):
        for group in yaml.safe_load((ROOT / "prometheus" / "rules" / name).read_text())["groups"]:
            for rule in group["rules"]:
                yield rule.get("record") or rule.get("alert"), rule["expr"]


def test_every_metric_name_is_known():
    known = metric_names.known()
    sources = [(path.name, expr) for path in FILES for panel, _ in walk(load(path)["panels"]) for expr in exprs(panel)]
    sources += list(rule_exprs())
    for dashboard in (load(path) for path in FILES):
        for annotation in dashboard["annotations"]["list"]:
            if "expr" in annotation:
                sources.append((dashboard["uid"], annotation["expr"]))
    for where, expr in sources:
        for name in metric_names.names_in(expr):
            if name.startswith(("kvobs", "node_", "DCGM_")) or name == "ALERTS":
                continue
            assert metric_names.base(name) in known, "%s: %s is not in the metric list" % (where, name)


def test_export_asks_for_the_datasource_and_turns_off_the_repo_annotations():
    for path in IMPORTABLE:
        found = export.import_form(load(path))
        assert found["__inputs"][0]["name"] == "DS_PROMETHEUS"
        assert found["id"] is None and found["version"] == 1
        assert found["templating"]["list"][0]["current"]["value"] == "${DS_PROMETHEUS}"
        enabled = {a["name"]: a["enable"] for a in found["annotations"]["list"]}
        assert enabled["Scenarios"] is False and enabled["KV alerts"] is False
        assert any(r["type"] == "datasource" and r["id"] == "prometheus" for r in found["__requires"])


def test_every_rate_panel_has_a_minimum_interval():
    for path in FILES:
        for panel, _ in walk(load(path)["panels"]):
            if any("$__rate_interval" in expr for expr in exprs(panel)):
                assert panel.get("interval") in ("15s", "30s"), (path.name, panel["title"])
    headline = [p for p, _ in walk(load(ROOT / "grafana" / "dashboards" / "kvobs-1-overview.json")["panels"])
                if p["title"] == HEADLINE][0]
    assert headline["interval"] == "30s"


def test_the_overview_opens_with_numbers_and_every_dashboard_is_grouped_in_rows():
    for path in FILES:
        panels = load(path)["panels"]
        assert panels[0]["type"] == "row", path.name
        assert sum(panel["type"] == "row" for panel in panels) >= 3, path.name
    first = load(ROOT / "grafana" / "dashboards" / "kvobs-1-overview.json")["panels"]
    assert first[0]["title"].startswith("At a glance")
    assert [panel["type"] for panel in first[1:7]] == ["stat"] * 6
