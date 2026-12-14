"""Writes grafana/dashboards/*.json, the four dashboards of this repository, from one source.

    python grafana/dashboards.py           write the files
    python grafana/dashboards.py --check   fail if a file differs from what this writes

Edit this file, not the JSON: a change saved from Grafana's UI is overwritten at the next run.
Dashboards 1 to 3 are importable anywhere: vLLM series only, written inline, every query
filtered on the job, instance and model_name variables, the datasource a variable. The one
`kvobs` series outside a collapsed Lab row is the offered line of the headline panel.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "dashboards")
REPO = "https://github.com/amirhnajafiz/vllm-kv-observatory"
TAG = "vllm-kv-cache"
SCHEMA_VERSION = 41  # Grafana 12, the version pinned in compose.yaml

DS = {"type": "prometheus", "uid": "${datasource}"}
SEL = 'job=~"$job",instance=~"$instance",model_name=~"$model_name"'
RI = "$__rate_interval"


def v(name, extra=""):
    """A vLLM selector filtered on the dashboard's variables."""
    return "%s{%s%s}" % (name, SEL, "," + extra if extra else "")


def rate(name, extra="", window=RI):
    return "rate(%s[%s])" % (v(name, extra), window)


def quantile(q, histogram, by=""):
    return "histogram_quantile(%s, sum by (le%s) (%s))" % (q, ", " + by if by else "", rate(histogram + "_bucket"))


# ---------------------------------------------------------------- panels


def target(expr, legend="", ref="A", instant=False, fmt=None, ds=DS):
    found = {"refId": ref, "datasource": ds, "expr": expr, "legendFormat": legend or "__auto",
             "range": not instant, "instant": instant}
    if fmt:
        found["format"] = fmt
    return found


def targets(queries, ds=DS):
    refs = "ABCDEFGHIJ"
    return [target(q[0], q[1] if len(q) > 1 else "", refs[i], ds=ds) for i, q in enumerate(queries)]


# One colour for one meaning on every dashboard: green is served from a cache or healthy,
# orange is computed or waiting, blue is the tiers below the GPU.
PERCENTILES = {"^p50$": "green", "^p95$": "yellow", "^p99$": "orange"}
QUEUE = {"^running": "green", "^waiting": "orange"}
SOURCES = {"^local_compute$": "orange", "^local_cache_hit$": "green", "^external_kv_transfer$": "blue"}
CACHED = {"^device$": "green", "^host$": "blue", "^disk$": "purple"}
REASONS = {"^capacity$": "orange", "^deferred$": "purple"}


def paint(colors):
    """Overrides that give the series matching each pattern a fixed colour."""
    # Grafana reads a pattern without slashes as a match of the whole name.
    return [{"matcher": {"id": "byRegexp", "options": "/%s/" % pattern},
             "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": color}}]}
            for pattern, color in colors.items()]


def timeseries(title, description, queries, unit="short", stack=False, fill=8, w=12, h=8, minimum=None,
               maximum=None, overrides=None, ds=DS, colors=None):
    defaults = {
        "unit": unit,
        "color": {"mode": "palette-classic"},
        # A stacked series at 0 would draw its line on top of the stack: areas only.
        "custom": {"drawStyle": "line", "lineWidth": 0 if stack else 2, "fillOpacity": 60 if stack else fill,
                   "gradientMode": "none" if stack else "opacity",
                   "showPoints": "never", "spanNulls": False, "axisSoftMin": 0,
                   "stacking": {"mode": "normal" if stack else "none", "group": "A"}},
    }
    if minimum is not None:
        defaults["min"] = minimum
    if maximum is not None:
        defaults["max"] = maximum
    return {"type": "timeseries", "title": title, "description": description, "datasource": ds,
            "targets": targets(queries, ds), "_w": w, "_h": h,
            "fieldConfig": {"defaults": defaults, "overrides": paint(colors or {}) + (overrides or [])},
            "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                        "tooltip": {"mode": "multi", "sort": "desc"}}}


def config_stat(title, description, label, unit="none", w=4, h=6):
    """One label of vllm:cache_config_info as a number."""
    return {"type": "stat", "title": title, "description": description, "datasource": DS, "_w": w, "_h": h,
            "targets": [target("max by (%s) (%s)" % (label, v("vllm:cache_config_info")), ref="A", instant=True,
                               fmt="table")],
            "transformations": [
                {"id": "convertFieldType", "options": {"conversions": [
                    {"targetField": label, "destinationType": "number"}]}},
            ],
            "fieldConfig": {"defaults": {"unit": unit, "color": {"mode": "fixed", "fixedColor": "text"},
                                         "decimals": 2 if label == "kv_cache_max_concurrency" else 0},
                            "overrides": []},
            "options": {"reduceOptions": {"values": False, "calcs": ["lastNotNull"], "fields": "/^%s$/" % label},
                        "colorMode": "none", "graphMode": "none", "textMode": "value", "justifyMode": "center"}}


def glance(title, description, expr, unit, steps, decimals=None, w=4, h=4):
    """One number over the dashboard's time range, coloured by `steps`: [(colour, from value), ...]."""
    defaults = {"unit": unit, "color": {"mode": "thresholds"}, "noValue": "-",
                "thresholds": {"mode": "absolute", "steps": [{"color": color, "value": value}
                                                             for color, value in steps]}}
    if decimals is not None:
        defaults["decimals"] = decimals
    return {"type": "stat", "title": title, "description": description, "datasource": DS, "_w": w, "_h": h,
            "targets": [target(expr, ref="A", instant=True)],
            "fieldConfig": {"defaults": defaults, "overrides": []},
            "options": {"reduceOptions": {"values": False, "calcs": ["lastNotNull"], "fields": ""},
                        "colorMode": "background", "graphMode": "none", "textMode": "value",
                        "justifyMode": "center"}}


def heatmap(title, description, expr, unit="s", w=12, h=8):
    return {"type": "heatmap", "title": title, "description": description, "datasource": DS, "_w": w, "_h": h,
            "targets": [dict(target(expr, "{{le}}"), format="heatmap")],
            "fieldConfig": {"defaults": {"custom": {"scaleDistribution": {"type": "linear"}}}, "overrides": []},
            "options": {"calculate": False, "cellGap": 1, "yAxis": {"unit": unit, "axisPlacement": "left"},
                        "rowsFrame": {"layout": "auto"},
                        "color": {"mode": "scheme", "scheme": "Oranges", "steps": 64, "exponent": 0.5,
                                  "fill": "dark-orange", "scale": "exponential", "reverse": False},
                        "tooltip": {"mode": "single", "yHistogram": True}, "legend": {"show": True},
                        "filterValues": {"le": 1e-9}}}


def state_timeline(title, description, expr, legend, w=24, h=4):
    return {"type": "state-timeline", "title": title, "description": description, "datasource": DS, "_w": w,
            "_h": h, "targets": [target(expr, legend)],
            "fieldConfig": {"defaults": {"color": {"mode": "thresholds"},
                                         "thresholds": {"mode": "absolute", "steps": [
                                             {"color": "green", "value": None}, {"color": "red", "value": 1}]},
                                         "mappings": [{"type": "value", "options": {
                                             "0": {"text": "serving or idle", "color": "green", "index": 0},
                                             "1": {"text": "queue and no tokens", "color": "red", "index": 1}}}],
                                         "custom": {"fillOpacity": 80, "lineWidth": 0}},
                            "overrides": []},
            "options": {"showValue": "never", "mergeValues": True, "rowHeight": 0.9, "alignValue": "left",
                        "legend": {"showLegend": False}, "tooltip": {"mode": "single"}}}


def text(title, content, w=24, h=3):
    return {"type": "text", "title": title, "_w": w, "_h": h,
            "options": {"mode": "markdown", "content": content}}


def row(title, panels, collapsed=False):
    return {"_row": title, "_collapsed": collapsed, "_panels": panels}


# ---------------------------------------------------------------- dashboard frame


def variables(extra=()):
    query_var = {
        "type": "query", "datasource": DS, "refresh": 2, "multi": True, "includeAll": True, "allValue": ".*",
        "current": {"selected": True, "text": ["All"], "value": ["$__all"]}, "sort": 1, "options": [],
    }

    def label_var(name, label, selector):
        found = dict(query_var, name=name, label=label)
        found["definition"] = "label_values(%s, %s)" % (selector, name)
        found["query"] = {"qryType": 1, "query": found["definition"], "refId": "PrometheusVariableQueryEditor"}
        return found

    found = [
        {"type": "datasource", "name": "datasource", "label": "Prometheus", "query": "prometheus",
         "refresh": 1, "regex": "", "options": [], "current": {}},
        label_var("job", "Job", "vllm:num_requests_running"),
        label_var("instance", "Instance", 'vllm:num_requests_running{job=~"$job"}'),
        label_var("model_name", "Model", 'vllm:num_requests_running{job=~"$job",instance=~"$instance"}'),
    ]
    found.extend(extra)
    return found


KV_BYTES = {
    "type": "textbox", "name": "kv_bytes_per_token", "label": "KV bytes a token", "query": "147456",
    "current": {"text": "147456", "value": "147456"}, "options": [],
    "description": "2 x layers x KV heads x head dim x bytes a value, from the model's config.json. "
                   "147456 is Qwen3-4B in bf16 (2 x 36 x 8 x 128 x 2); Qwen3-0.6B is 114688. "
                   "vLLM does not export it.",
}

ANNOTATIONS = [
    {"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True,
     "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
    {"name": "Scenarios", "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True,
     "iconColor": "purple", "target": {"type": "tags", "tags": ["kvobs"], "matchAny": True, "limit": 100}},
    {"name": "KV alerts", "datasource": DS, "enable": False, "iconColor": "red", "step": "15s",
     "expr": 'ALERTS{alertstate="firing", alertname=~"Kv.*"}', "titleFormat": "{{alertname}}",
     "textFormat": "{{instance}} {{tier}}", "useValueForTime": False},
]


def layout(items):
    panels = []
    ids = iter(range(1, 1000))
    y = 0

    def place(group, y):
        x = 0
        row_h = 0
        placed = []
        for panel in group:
            w, h = panel.pop("_w", 12), panel.pop("_h", 8)
            if x + w > 24:
                y += row_h
                x, row_h = 0, 0
            panel["id"] = next(ids)
            panel["gridPos"] = {"x": x, "y": y, "w": w, "h": h}
            placed.append(panel)
            x += w
            row_h = max(row_h, h)
        return placed, y + row_h

    loose = []
    for item in items + [None]:
        if item is None or "_row" in item:
            if loose:
                placed, y = place(loose, y)
                panels.extend(placed)
                loose = []
        if item is None:
            break
        if "_row" in item:
            header = {"type": "row", "title": item["_row"], "id": next(ids), "collapsed": item["_collapsed"],
                      "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}
            placed, end = place(item["_panels"], y + 1)
            if item["_collapsed"]:
                header["panels"] = placed
                panels.append(header)
                y += 1
            else:
                panels.append(header)
                panels.extend(placed)
                y = end
        else:
            loose.append(item)
    return panels


# vLLM's counters move in bursts: a rate over a few seconds is often 0, and a ratio or a
# quantile of two such rates is NaN. A minimum interval on every panel widens
# $__rate_interval (at least the interval plus one scrape) without assuming a scrape interval.
MIN_INTERVAL = "15s"
RATIO_INTERVAL = "30s"
RATIO_MARKERS = ("histogram_quantile", ") / sum", ") / ignoring")


def min_interval(panel):
    """15 s for a rate, 30 s for a ratio or a quantile of rates."""
    exprs = [target.get("expr", "") for target in panel.get("targets", [])]
    if not any("$__rate_interval" in expr for expr in exprs):
        return None
    return RATIO_INTERVAL if any(marker in expr for expr in exprs for marker in RATIO_MARKERS) else MIN_INTERVAL


def set_intervals(panels):
    for panel in panels:
        set_intervals(panel.get("panels") or [])
        interval = min_interval(panel)
        if interval:
            panel["interval"] = interval
    return panels


def dashboard(uid, title, description, items, extra_vars=(), lab=False):
    return {
        "uid": uid, "title": "vLLM KV Cache / " + title, "description": description,
        "tags": [TAG] + (["lab"] if lab else []), "timezone": "browser", "editable": True,
        "graphTooltip": 1, "schemaVersion": SCHEMA_VERSION, "version": 1, "id": None,
        "time": {"from": "now-30m", "to": "now"}, "refresh": "5s",
        "timepicker": {"refresh_intervals": ["1s", "5s", "10s", "30s", "1m", "5m"]},
        "links": [{"type": "dashboards", "tags": [TAG], "asDropdown": False, "includeVars": True, "keepTime": True,
                   "title": "vLLM KV Cache", "icon": "external link"}],
        "annotations": {"list": ANNOTATIONS},
        "templating": {"list": variables(extra_vars)},
        "panels": set_intervals(layout(items)),
    }


LAB = "Lab: needs the workload exporter"
LAB_NOTE = "Needs this repository's exporters (%s); on any other deployment this row stays empty." % REPO


# ---------------------------------------------------------------- dashboard 1


def range_quantile(q, histogram):
    """A quantile over the whole time range of the dashboard."""
    return "histogram_quantile(%s, sum by (le) (increase(%s[$__range])))" % (q, v(histogram + "_bucket"))


SLOW = [("green", None), ("yellow", 2), ("red", 10)]


def at_a_glance():
    by_source = "vllm:prompt_tokens_by_source_total"
    cached = ("sum(increase(%s[$__range])) / sum(increase(%s[$__range]))"
              % (v(by_source, 'source!="local_compute"'), v(by_source)))
    return row("At a glance: the time range in six numbers", [
        glance("Tokens served from cache", "The share of prompt tokens the engine did not compute: GPU "
               "prefix cache hits and KV loaded from the tiers, over the time range. Bad shape: low on a workload "
               "that resends its history. Low is fine when the workload has nothing to reuse.",
               cached, "percentunit", [("red", None), ("yellow", 0.3), ("green", 0.6)], decimals=0),
        glance("Time to first token, p50", "The median wait for the first token over the time range, queue "
               "included. Bad shape: seconds or more on short turns.",
               range_quantile("0.5", "vllm:time_to_first_token_seconds"), "s", SLOW),
        glance("Time in the queue, p50", "The median wait before a request is scheduled, over the time range. "
               "Bad shape: close to the time to first token: requests wait, they are not slow to compute.",
               range_quantile("0.5", "vllm:request_queue_time_seconds"), "s", SLOW),
        glance("Prefill time, p50", "The median prefill time of a request over the time range. Bad shape: "
               "seconds on a workload that adds a few hundred tokens a turn.",
               range_quantile("0.5", "vllm:request_prefill_time_seconds"), "s", [("green", None), ("yellow", 1),
                                                                                 ("red", 3)]),
        glance("Longest queue", "The most requests waiting at once in the time range. Bad shape: far above the "
               "contexts that fit in the GPU cache.",
               "max(max_over_time(%s[$__range]))" % v("vllm:num_requests_waiting"), "short",
               [("green", None), ("yellow", 10), ("red", 50)], decimals=0),
        glance("KV alerts firing", "Alerts of this repository's rules that fire now. Stays 0 without the rules "
               "(prometheus/rules/alerts.yml). Turn on the KV alerts switch above to mark them on every panel.",
               'count(ALERTS{alertstate="firing", alertname=~"Kv.*"}) or vector(0)', "short",
               [("green", None), ("red", 1)], decimals=0),
    ])


def overview():
    health = row("Serving health: how long do requests wait?", [
        timeseries("Time to first token", "p50 and p99 of the first token's wait, queue included. Bad shape: p99 "
                   "climbing while p50 stays flat means some requests wait behind others (see Queue and "
                   "head-of-line); both climbing means every prompt is being computed in full.",
                   [(quantile("0.5", "vllm:time_to_first_token_seconds"), "p50"),
                    (quantile("0.99", "vllm:time_to_first_token_seconds"), "p99")], unit="s", w=8, colors=PERCENTILES),
        timeseries("Inter-token latency", "p50 and p99 of the gap between output tokens. Bad shape: p99 spikes "
                   "line up with long prefills sharing the batch, or with preemptions.",
                   [(quantile("0.5", "vllm:inter_token_latency_seconds"), "p50"),
                    (quantile("0.99", "vllm:inter_token_latency_seconds"), "p99")], unit="s", w=8, colors=PERCENTILES),
        timeseries("End to end latency", "p50 and p99 of a request from arrival to its last token.",
                   [(quantile("0.5", "vllm:e2e_request_latency_seconds"), "p50"),
                    (quantile("0.99", "vllm:e2e_request_latency_seconds"), "p99")], unit="s", w=8, colors=PERCENTILES),
        timeseries("Output tokens a second", "Tokens generated a second. Bad shape: a drop to zero while requests "
                   "wait is a stalled engine, not an idle one.",
                   [("sum by (job, instance) (%s)" % rate("vllm:generation_tokens_total"), "{{job}} {{instance}}")],
                   unit="short", w=12),
        timeseries("Running and waiting", "Requests in the batch and in the queue. Bad shape: running at 0 with "
                   "waiting above 0 is the head-of-line wedge.",
                   [("sum by (job, instance) (%s)" % v("vllm:num_requests_running"), "running {{job}} {{instance}}"),
                    ("sum by (job, instance) (%s)" % v("vllm:num_requests_waiting"), "waiting {{job}} {{instance}}")],
                   w=12, colors=QUEUE),
    ])
    capacity = row("Capacity: how much history fits?", [
        config_stat("GPU KV blocks", "num_gpu_blocks of vllm:cache_config_info: the blocks of the GPU cache.",
                    "num_gpu_blocks"),
        config_stat("GPU KV tokens", "kv_cache_size_tokens of vllm:cache_config_info: tokens the GPU cache holds.",
                    "kv_cache_size_tokens"),
        config_stat("Contexts that fit", "kv_cache_max_concurrency of vllm:cache_config_info: full contexts the GPU "
                    "cache holds at once. Near 2, as on a 24 GB GPU at a 40K context, the cache turns over at "
                    "every admission of an agent workload.", "kv_cache_max_concurrency"),
        timeseries("GPU cache use", "Share of GPU KV blocks in use. Bad shape: pinned at 100 % with a deep queue "
                   "means every admission evicts someone's history.",
                   [("max by (job, instance) (%s)" % v("vllm:kv_cache_usage_perc"), "{{job}} {{instance}}")],
                   unit="percentunit", minimum=0, maximum=1, fill=20, w=6, h=6),
        timeseries("DRAM tier use", "Share of the offloading DRAM tier in use. No data without "
                   "--kv-transfer-config and the OffloadingConnector.",
                   [("max by (job, instance) (%s)" % v("vllm:kv_offload_cpu_cache_usage_perc"),
                     "{{job}} {{instance}}")], unit="percentunit", minimum=0, maximum=1, fill=20, w=6, h=6),
    ])
    by_source = "vllm:prompt_tokens_by_source_total"
    achieved = "sum(%s) / sum(%s)" % (rate(by_source, 'source!="local_compute"'), rate(by_source))
    from_tiers = "sum(%s) / sum(%s)" % (rate(by_source, 'source="external_kv_transfer"'), rate(by_source))
    offered = ("sum(rate(kvobs_offered_reusable_tokens_total[%s])) / sum(rate(kvobs_offered_prompt_tokens_total[%s]))"
               % (RI, RI))
    headline = timeseries(
        "Reuse offered against achieved",
        "Achieved (solid green): the share of prompt tokens the engine did not compute, because the GPU prefix "
        "cache or an offloading tier served them. The blue line is the part of it that came from the tiers. "
        "Both come from vLLM alone.\n\n"
        "Offered (dashed): the share of prompt tokens whose prefix an earlier request had already sent, the hit "
        "rate of a prefix cache with no size limit. vLLM cannot know it; it needs the workload exporter of "
        "%s, and without it the panel has no offered line.\n\n"
        "How to read it: the shaded gap is work the engine did again. A wide gap on an agent workload (weka: 93 %% "
        "offered, 9 %% achieved) means the cache was evicted before the history was reused. Offered and achieved "
        "close together and both low means the workload has nothing to reuse." % REPO,
        [(achieved, "achieved: all caches"), (from_tiers, "of which: offload tiers"),
         (offered, "offered by the workload")],
        unit="percentunit", minimum=0, maximum=1, w=24, h=10, fill=0,
        overrides=[
            {"matcher": {"id": "byName", "options": "offered by the workload"}, "properties": [
                {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [10, 10]}},
                {"id": "custom.fillBelowTo", "value": "achieved: all caches"},
                {"id": "custom.fillOpacity", "value": 25},
                {"id": "custom.gradientMode", "value": "none"},
                {"id": "color", "value": {"mode": "fixed", "fixedColor": "red"}}]},
            {"matcher": {"id": "byName", "options": "achieved: all caches"}, "properties": [
                {"id": "custom.lineWidth", "value": 3},
                {"id": "color", "value": {"mode": "fixed", "fixedColor": "green"}}]},
            {"matcher": {"id": "byName", "options": "of which: offload tiers"}, "properties": [
                {"id": "custom.lineWidth", "value": 1},
                {"id": "color", "value": {"mode": "fixed", "fixedColor": "blue"}}]},
        ])
    reuse = row("Reuse: is the history reused or computed again?", [
        headline,
        timeseries("Where prompt tokens came from", "Prompt tokens a second by source: computed on the GPU, a "
                   "GPU prefix cache hit, or a KV transfer from a tier. Bad shape: almost all local_compute on a "
                   "workload that resends its history.",
                   [("sum by (source) (%s)" % rate("vllm:prompt_tokens_by_source_total"), "{{source}}")],
                   stack=True, w=12, colors=SOURCES),
        timeseries("Cached tokens by tier", "Prompt tokens a second served from a cache, by where they were: "
                   "device (GPU), host (DRAM tier), disk. No host or disk without offloading.",
                   [("sum by (source) (%s)" % rate("vllm:prompt_tokens_cached_by_source_total"), "{{source}}")],
                   stack=True, w=12, colors=CACHED),
    ])
    cost = row("Cost: what does a miss cost?", [
        timeseries("Prefill seconds a request", "p50 and p95 of a request's prefill time. Bad shape: seconds a "
                   "request on a workload whose new tokens a turn are in the hundreds: the history is being "
                   "computed again.",
                   [(quantile("0.5", "vllm:request_prefill_time_seconds"), "p50"),
                    (quantile("0.95", "vllm:request_prefill_time_seconds"), "p95")], unit="s", w=12,
                   colors=PERCENTILES),
        timeseries("Prefill tokens computed a second", "Tokens the GPU computed in prefill, against the prompt "
                   "tokens that arrived. The distance between the two is what the caches saved.",
                   [("sum(%s)" % rate("vllm:request_prefill_kv_computed_tokens_sum"), "computed"),
                    ("sum(%s)" % rate("vllm:prompt_tokens_total"), "arrived")], w=12,
                   colors={"^computed$": "orange", "^arrived$": "text"}),
    ])
    lab = row(LAB, [
        timeseries("Tokens computed that the workload had already sent", LAB_NOTE + " Prompt tokens the GPU "
                   "computed minus the tokens the workload sent for the first time: above zero is recomputed "
                   "history.",
                   [("sum(%s) - sum(rate(kvobs_offered_new_tokens_total[%s]))"
                     % (rate("vllm:prompt_tokens_by_source_total", 'source="local_compute"'), RI), "recomputed")],
                   w=12),
        timeseries("GPU power and utilisation", LAB_NOTE + " From dcgm-exporter.",
                   [("avg(DCGM_FI_DEV_GPU_UTIL) / 100", "utilisation"),
                    ("avg(DCGM_FI_DEV_POWER_USAGE)", "power W")], unit="percentunit", w=12,
                   overrides=[{"matcher": {"id": "byName", "options": "power W"},
                               "properties": [{"id": "unit", "value": "watt"},
                                              {"id": "custom.axisPlacement", "value": "right"}]}]),
    ], collapsed=True)
    return dashboard("kvobs-1", "Overview",
                     "Where prompt tokens come from, what the workload offered against what the cache achieved, "
                     "and the serving health beside it.", [at_a_glance(), health, capacity, reuse, cost, lab])


# ---------------------------------------------------------------- dashboard 2


def idle_with_queue():
    waiting = "sum by (job, instance) (%s)" % v("vllm:num_requests_waiting")
    out = "sum by (job, instance) (%s)" % rate("vllm:generation_tokens_total")
    inp = "sum by (job, instance) (%s)" % rate("vllm:prompt_tokens_total")
    wedged = "((%s > 0) and on (job, instance) (%s == 0) and on (job, instance) (%s == 0))" % (waiting, out, inp)
    return "(%s * 0 + 1) or on (job, instance) (%s * 0)" % (wedged, waiting)


def queue():
    running = ("sum by (job, instance) (%s)" % v("vllm:num_requests_running"), "running {{job}} {{instance}}")
    waiting = ("sum by (job, instance) (%s)" % v("vllm:num_requests_waiting"), "waiting {{job}} {{instance}}")
    stuck = row("Stuck or busy: is the engine working while requests wait?", [
        timeseries("Running and waiting", "Bad shape: running at 0, waiting above 0, for longer than a step. "
                   "A paused client leaves waiting at 0 too; a wedge does not.", [running, waiting], w=12,
                   colors=QUEUE),
        timeseries("Waiting by reason", "capacity: no free blocks. deferred: waiting on its own KV load from a "
                   "tier. Bad shape: deferred that never drains, or capacity while the GPU cache is not full.",
                   [("sum by (reason) (%s)" % v("vllm:num_requests_waiting_by_reason"), "{{reason}}")],
                   stack=True, w=12, colors=REASONS),
        state_timeline("Engine idle with a queue", "Red: requests wait and the engine neither computes a prompt "
                       "token nor generates one. Seconds of red are a stall; minutes are the head-of-line wedge.",
                       idle_with_queue(), "{{job}} {{instance}}"),
    ])
    loads = row("KV loads: do restored requests get scheduled?", [
        timeseries("KV loads by stage", "Requests waiting for an asynchronous KV load: not started, in progress, "
                   "and finished but not yet scheduled. Bad shape: a pile in one stage that does not drain. "
                   "No data without a KV connector.",
                   [("sum by (stage) (%s)" % v("vllm:num_requests_kv_fetch_by_stage"), "{{stage}}")],
                   stack=True, w=12),
        timeseries("Loads finished but not scheduled", "Requests whose KV has landed on the GPU and that the "
                   "scheduler has not reached. Bad shape: above 0 while running is 0: the scan stopped at a "
                   "request in front of them whose load does not fit.",
                   [("sum by (job, instance) (%s)" % v("vllm:num_requests_kv_fetch_by_stage",
                                                        'stage="completed_waiting"'), "{{job}} {{instance}}")],
                   w=12, fill=30, colors={".*": "red"}),
    ])
    pressure = row("Latency and pressure: what does the queue cost?", [
        timeseries("Queue time", "p50, p95 and p99 of the time a request waits before it is scheduled. Bad "
                   "shape: a line that only climbs: the queue never drains.",
                   [(quantile("0.5", "vllm:request_queue_time_seconds"), "p50"),
                    (quantile("0.95", "vllm:request_queue_time_seconds"), "p95"),
                    (quantile("0.99", "vllm:request_queue_time_seconds"), "p99")], unit="s", w=12,
                   colors=PERCENTILES),
        heatmap("Time to first token", "Requests by time to first token. Bad shape: a band that moves up and "
                "stays: every request now waits; two bands: some requests hit the cache, some recompute.",
                "sum by (le) (increase(%s[%s]))" % (v("vllm:time_to_first_token_seconds_bucket"), RI)),
        timeseries("Output tokens a second", "Tokens generated a second. Bad shape: flat at 0 with a queue is a "
                   "stall.",
                   [("sum by (job, instance) (%s)" % rate("vllm:generation_tokens_total"), "{{job}} {{instance}}")],
                   w=8),
        timeseries("Preemptions", "Preemptions a minute, and the mean preemptions of a finished request. Bad "
                   "shape: bursts when many sessions decode on full contexts together.",
                   [("sum(%s) * 60" % rate("vllm:num_preemptions_total"), "a minute"),
                    ("sum(%s) / sum(%s)" % (rate("vllm:request_num_preemptions_sum"),
                                            rate("vllm:request_num_preemptions_count")), "per request")],
                   w=8, overrides=[{"matcher": {"id": "byName", "options": "per request"},
                                    "properties": [{"id": "custom.axisPlacement", "value": "right"}]}]),
        timeseries("Admission rejections", "Requests the engine refused, a second, by reason. Bad shape: zero "
                   "with a long queue: nothing limits the queue, so clients time out first.",
                   [("sum by (reason) (%s)" % rate("vllm:admission_rejections_total"), "{{reason}}")], w=8),
    ])
    return dashboard("kvobs-2", "Queue and head-of-line",
                     "Why requests wait: the queue by cause, KV loads by stage, and the head-of-line wedge.",
                     [stuck, loads, pressure])


# ---------------------------------------------------------------- dashboard 3

NO_OFFLOAD = (" No data without offloading: start vLLM with --kv-transfer-config and the OffloadingConnector "
              "(a DRAM tier, and an fs secondary tier for disk).")


def tiers():
    restore = "sum by (tier) (%s) / sum by (tier) (%s)" % (rate("vllm:kv_offload_tiering_read_bytes_total"),
                                                           rate("vllm:kv_offload_tiering_read_time_total"))
    break_even = "sum(%s) / sum(%s) * $kv_bytes_per_token" % (rate("vllm:request_prefill_kv_computed_tokens_sum"),
                                                              rate("vllm:request_prefill_time_seconds_sum"))
    worth = row("Worth it: is restoring faster than computing again?", [
        timeseries("Restore rate against the break-even rate",
                   "Restore: bytes a tier delivers a second while it reads. Break-even: the GPU's prefill rate "
                   "in KV bytes, the rate at which restoring a token and computing it again cost the same. "
                   "Below the line, restoring is slower than computing: the engine waits on a disk slower than "
                   "its own GPU. Whether read time is wall or summed thread time is not settled yet."
                   + NO_OFFLOAD,
                   [(restore, "restore {{tier}}"), (break_even, "break-even (recompute)")], unit="Bps", w=24,
                   h=9, overrides=[{"matcher": {"id": "byName", "options": "break-even (recompute)"}, "properties": [
                       {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [10, 10]}},
                       {"id": "color", "value": {"mode": "fixed", "fixedColor": "orange"}}]}]),
        timeseries("Lookup delay", "p50 and p99 of a tier lookup, synchronous and asynchronous. Bad shape: the "
                   "fs tier's async delay rising under store load: lookups queue behind writes." + NO_OFFLOAD,
                   [(quantile("0.5", "vllm:kv_offload_tiering_lookup_sync_delay_seconds", "tier"), "sync p50 {{tier}}"),
                    (quantile("0.99", "vllm:kv_offload_tiering_lookup_sync_delay_seconds", "tier"),
                     "sync p99 {{tier}}"),
                    (quantile("0.5", "vllm:kv_offload_tiering_lookup_async_delay_seconds", "tier"),
                     "async p50 {{tier}}"),
                    (quantile("0.99", "vllm:kv_offload_tiering_lookup_async_delay_seconds", "tier"),
                     "async p99 {{tier}}")], unit="s", w=12),
        timeseries("Tier read and write", "Bytes a second read from each tier (up) and written to it (down). "
                   "Bad shape: writes with no later reads: the tier stores KV nobody comes back for." + NO_OFFLOAD,
                   [("sum by (tier) (%s)" % rate("vllm:kv_offload_tiering_read_bytes_total"), "read {{tier}}"),
                    ("sum by (tier) (%s)" % rate("vllm:kv_offload_tiering_write_bytes_total"), "write {{tier}}")],
                   unit="Bps", w=12, colors={"^read": "green", "^write": "orange"},
                   overrides=[{"matcher": {"id": "byRegexp", "options": "^write"},
                               "properties": [{"id": "custom.transform", "value": "negative-Y"}]}]),
    ])
    reach = row("Delivery: does restored KV reach the GPU?", [
        timeseries("Chunk hit ratio by tier", "Share of looked-up chunks a tier held. Bad shape: high here while "
                   "the restore rate is under break-even: the tier has the data and is too slow to help." + NO_OFFLOAD,
                   [("sum by (tier) (%s) / sum by (tier) (%s)" % (rate("vllm:kv_offload_tiering_chunk_hits_total"),
                                                                  rate("vllm:kv_offload_tiering_chunk_queries_total")),
                     "{{tier}}")], unit="percentunit", minimum=0, maximum=1, w=12),
        timeseries("Promotions and cascades in flight", "Jobs moving KV up to DRAM (promotions) and down to the "
                   "secondary tiers (cascades)." + NO_OFFLOAD,
                   [("sum by (tier) (%s)" % v("vllm:kv_offload_tiering_active_promotion_jobs"), "promotions {{tier}}"),
                    ("sum by (tier) (%s)" % v("vllm:kv_offload_tiering_active_cascade_jobs"), "cascades {{tier}}")],
                   w=12),
        timeseries("Promotion allocation failures", "Promotions that found no DRAM room, a second. Bad shape: "
                   "above 0 while the tier is read: restores are being thrown away." + NO_OFFLOAD,
                   [("sum(%s)" % rate("vllm:kv_offload_tiering_promotion_allocation_failures_total"),
                     "failures")], w=12, colors={".*": "red"}),
        timeseries("Promoted against loaded", "Bytes promoted from the tiers into DRAM against bytes loaded from "
                   "DRAM onto the GPU. Bad shape: promotion with no matching load: a landed promotion evicted "
                   "before it was used. The load line is vllm:kv_offload_total_bytes_total for CPU_to_GPU, "
                   "which exists from the start; vllm:kv_offload_load_bytes_total appears only after a first "
                   "load." + NO_OFFLOAD,
                   [("sum(%s)" % rate("vllm:kv_offload_tiering_read_bytes_total"), "promoted (tier reads)"),
                    ("sum(%s)" % rate("vllm:kv_offload_total_bytes_total", 'transfer_type="CPU_to_GPU"'),
                     "loaded to GPU")], unit="Bps", w=12,
                   colors={"^promoted": "blue", "^loaded": "green"}),
    ])
    price = row("Price: what do the tiers cost?", [
        timeseries("Write amplification", "Bytes a tier wrote over the KV bytes of the tokens the GPU computed, "
                   "over 5 minutes. Near 1: each computed block is written once. Above 1: blocks already on disk "
                   "are written again." + NO_OFFLOAD,
                   [("sum by (tier) (%s) / ignoring (tier) group_left () (sum(%s) * $kv_bytes_per_token)"
                     % (rate("vllm:kv_offload_tiering_write_bytes_total", window="5m"),
                        rate("vllm:prompt_tokens_by_source_total", 'source="local_compute"', window="5m")),
                     "{{tier}}")], w=12),
        timeseries("DRAM tier use", "Share of the offloading DRAM tier in use. Bad shape: pinned at 100 % while "
                   "promotions fail: the tier under the GPU is too small for the sessions it serves." + NO_OFFLOAD,
                   [("max by (job, instance) (%s)" % v("vllm:kv_offload_cpu_cache_usage_perc"),
                     "{{job}} {{instance}}")], unit="percentunit", minimum=0, maximum=1, fill=20, w=12),
    ])
    lab = row(LAB, [
            timeseries("Tier device throughput and busy share", LAB_NOTE + " node_exporter's view of every disk: "
                       "find the tier's device. Busy near 100 % with low throughput is a saturated disk.",
                       [("sum by (device) (rate(node_disk_read_bytes_total[%s]))" % RI, "read {{device}}"),
                        ("sum by (device) (rate(node_disk_io_time_seconds_total[%s]))" % RI, "busy {{device}}")],
                       unit="Bps", w=12,
                       overrides=[{"matcher": {"id": "byRegexp", "options": "busy.*"},
                                   "properties": [{"id": "unit", "value": "percentunit"},
                                                  {"id": "custom.axisPlacement", "value": "right"}]}]),
            timeseries("Tier footprint", LAB_NOTE + " Bytes and files in the fs tier directory. Bad shape: "
                       "growing without end: the fs tier never evicts.",
                       [("sum by (tier) (kvobs_tier_bytes)", "bytes {{tier}}"),
                        ("sum by (tier) (kvobs_tier_files)", "files {{tier}}")], unit="bytes", w=12,
                       overrides=[{"matcher": {"id": "byRegexp", "options": "files.*"},
                                   "properties": [{"id": "unit", "value": "short"},
                                                  {"id": "custom.axisPlacement", "value": "right"}]}]),
        ], collapsed=True)
    return dashboard("kvobs-3", "Tiers",
                     "The offloading tiers: restore against recompute, lookups, promotions, and what they write.",
                     [worth, reach, price, lab], extra_vars=[KV_BYTES])


# ---------------------------------------------------------------- dashboard 4

INFINITY = {"type": "yesoreyeram-infinity-datasource", "uid": "kvobs-infinity"}


def workload():
    offered_req = "sum by (workload) (rate(kvobs_offered_requests_total[%s]))" % RI
    scopes = {"session$": "green", "cross_session$": "blue", "^new$": "orange"}
    sends = row("Arrivals: what does the trace send?", [
        timeseries("Offered requests a second", "Requests the trace sent a second, on the trace's clock.",
                   [(offered_req, "{{workload}}")], w=8),
        timeseries("Offered prompt tokens a second", "Prompt tokens a second, split into tokens whose prefix was "
                   "sent before and new ones.",
                   [("sum by (scope) (rate(kvobs_offered_reusable_tokens_total[%s]))" % RI, "reusable: {{scope}}"),
                    ("sum(rate(kvobs_offered_new_tokens_total[%s]))" % RI, "new")], stack=True, w=8, colors=scopes),
        timeseries("Active sessions", "Sessions with a call in the last 60 s of trace time.",
                   [("sum by (workload) (kvobs_sessions_active)", "{{workload}}")], w=8),
        heatmap("Prompt length", "Prompt tokens of finished requests, from vLLM. A band near the context limit "
                "is an agent that resends its history each turn.",
                "sum by (le) (increase(vllm:request_prompt_tokens_bucket[%s]))" % RI, unit="short"),
        heatmap("Output length", "Output tokens of finished requests, from vLLM. Short outputs next to long "
                "prompts mean prefill, and so the cache, decides the cost.",
                "sum by (le) (increase(vllm:request_generation_tokens_bucket[%s]))" % RI, unit="short"),
    ])
    offers = row("Reuse: what does the trace offer a cache?", [
        timeseries("Offered reuse by scope", "The share of prompt tokens whose prefix was sent before: by the "
                   "same session (its own history) or by another (a shared system or tool prompt).",
                   [("sum by (scope) (rate(kvobs_offered_reusable_tokens_total[%s])) / ignoring (scope) group_left "
                     "() sum(rate(kvobs_offered_prompt_tokens_total[%s]))" % (RI, RI), "{{scope}}")],
                   unit="percentunit", stack=True, minimum=0, maximum=1, w=12, colors=scopes),
        {"type": "stat", "title": "Distinct tokens a session against the GPU cache",
         "description": "What one session has sent, p50 and max, against the tokens the GPU cache holds. A session "
                        "near the cache size cannot keep its history with anyone else's.",
         "datasource": DS, "_w": 12, "_h": 8,
         "targets": [target("max by (stat) (last_over_time(kvobs_session_distinct_tokens[$__range]))",
                            "session {{stat}}", "A", instant=True),
                     target("max by (kv_cache_size_tokens) (%s)" % v("vllm:cache_config_info"), "", "B", instant=True,
                            fmt="table")],
         "transformations": [{"id": "convertFieldType", "options": {"conversions": [
             {"targetField": "kv_cache_size_tokens", "destinationType": "number"}]}},
             {"id": "organize", "filter": {"id": "byRefId", "options": "B"},
              "options": {"excludeByName": {"Time": True, "Value": True, "Value #B": True},
                                            "renameByName": {"kv_cache_size_tokens": "GPU cache tokens"}}}],
         "fieldConfig": {"defaults": {"unit": "short", "decimals": 0}, "overrides": []},
         "options": {"reduceOptions": {"values": False, "calcs": ["lastNotNull"], "fields": ""},
                     "colorMode": "none", "graphMode": "none", "textMode": "value_and_name"}},
    ])
    after = row("After a run: what was replayed, and how long did each request wait?", [
        {"type": "table", "title": "Built file attributes",
         "description": "The attribute table of the file being replayed (attributes.py), published by the "
                        "workload exporter at start. Shows the last values in the time range, so it stays "
                        "after the exporter exits.",
         "datasource": DS, "_w": 8, "_h": 11,
         "targets": [target("last_over_time(kvobs_workload_attribute[$__range])", "", "A", instant=True, fmt="table")],
         "transformations": [{"id": "organize", "options": {
             "excludeByName": {"Time": True, "job": True, "instance": True, "__name__": True, "workload": True},
             "renameByName": {"Value": "value"}}}],
         "fieldConfig": {"defaults": {"unit": "short"}, "overrides": []},
         "options": {"showHeader": True, "cellHeight": "sm", "sortBy": [{"displayName": "attribute", "desc": False}]}},
        {"type": "xychart", "title": "Time to first token against arrival (after a run)",
         "description": "Every request of the last finished replay: its arrival on the trace clock against its "
                        "time to first token. Bad shape: a line that only rises: each request waits longer than "
                        "the one before. Read from the client's detailed result (results/latest.requests.json, "
                        "written by workloads/results.py). Needs the Infinity datasource of this repository's "
                        "compose.",
         "datasource": INFINITY, "_w": 16, "_h": 11,
         "targets": [{"refId": "A", "datasource": INFINITY, "type": "json", "source": "url", "format": "table",
                      "parser": "backend", "url": "http://files:9107/latest.requests.json", "url_options": {
                          "method": "GET"}, "root_selector": "", "columns": [
                          {"selector": "arrival_s", "text": "arrival on the trace clock", "type": "number"},
                          {"selector": "ttft_s", "text": "time to first token", "type": "number"},
                          {"selector": "input_length", "text": "prompt tokens", "type": "number"}]}],
         "fieldConfig": {"defaults": {"unit": "s", "custom": {"show": "points", "pointSize": {"fixed": 5}}},
                         "overrides": [{"matcher": {"id": "byName", "options": "prompt tokens"},
                                        "properties": [{"id": "custom.hideFrom",
                                                        "value": {"viz": True, "legend": True, "tooltip": False}}]}]},
         # Auto mapping takes the first number column, the arrival, as x: keep it first in the columns.
         "options": {"mapping": "auto", "series": [{}], "legend": {"showLegend": True},
                     "tooltip": {"mode": "single"}}},
    ])
    return dashboard("kvobs-4", "Workload (lab)",
                     "What an agent workload is: arrivals, sessions, and the reuse it offers. Needs the workload "
                     "exporter of this repository.", [sends, offers, after], lab=True)


DASHBOARDS = {
    "kvobs-1-overview.json": overview,
    "kvobs-2-queue.json": queue,
    "kvobs-3-tiers.json": tiers,
    "kvobs-4-workload.json": workload,
}


def render():
    return {name: json.dumps(build(), indent=2, sort_keys=False) + "\n" for name, build in DASHBOARDS.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="fail if a written file is out of date")
    parser.add_argument("--out", default=OUT)
    args = parser.parse_args(argv)
    stale = []
    os.makedirs(args.out, exist_ok=True)
    for name, content in render().items():
        path = os.path.join(args.out, name)
        current = open(path).read() if os.path.exists(path) else None
        if current == content:
            continue
        if args.check:
            stale.append(name)
        else:
            with open(path, "w") as handle:
                handle.write(content)
            print("wrote", path)
    if stale:
        print("out of date, run python grafana/dashboards.py: %s" % ", ".join(stale), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
