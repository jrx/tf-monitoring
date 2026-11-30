#!/usr/bin/env python3
"""Generate the n8n Governance & Quota dashboard as deterministic JSON.

Prometheus only. Follows the n8n Monitoring Pack conventions (same panel
style, $job variable, no SQL against n8n's tables) so it can be offered
upstream as an eighth pack dashboard.

    python3 dashboards/build-governance-dashboard.py             # local build
    python3 dashboards/build-governance-dashboard.py --portable  # upstream build

Local build  -> dashboards/n8n-governance.json
    Hardcoded `prometheus` datasource UID (module convention), uid
    n8n-governance, schemaVersion 42.
Portable build -> dashboards/upstream/n8n-governance.json
    `$ds` datasource variable, uid n8n-governance-portable, schemaVersion 39,
    title in the pack's "n8n — <Name>" style. Not picked up by dashboards.tf
    (fileset is non-recursive).

Metric prerequisites (n8n 2.39.6 env names):
    N8N_METRICS_INCLUDE_WORKFLOW_STATISTICS      n8n_production_executions, n8n_workflows, ...
    N8N_METRICS_INCLUDE_WORKFLOW_INFO            n8n_active_workflow_info{workflow_id,workflow_name}
    N8N_METRICS_INCLUDE_MESSAGE_EVENT_BUS_METRICS n8n_workflow_{started,success,failed}_total,
                                                  n8n_audit_workflow_updated_total
    N8N_METRICS_INCLUDE_WORKFLOW_ID_LABEL + _NAME_LABEL   labels on the counters above
    (execution duration histogram is on by default)

Semantics worth knowing:
  * Event-bus counters and the duration histogram are emitted once per
    execution by the process that owns its lifecycle hooks (main or webhook
    processor for what they enqueue, the worker for sub-workflows and error
    workflows it runs in-process), so sum() over job="$job" does not double
    count.
  * "In range" panels count increase() for series that existed at range
    start plus the current value of series born inside the range (see
    total()); plain increase() would drop the first burst after a series
    appears. They are only as complete as Prometheus retention; the 7d / 30d windows on the stale and
    zombie tables need at least that much retention.
  * The lifetime gauges (n8n_production_root_executions etc.) come from the
    license-metrics repository, survive pod restarts and carry n8n's
    production eligibility rule; they are the only quota-grade numbers here.
    The runtime counters (histogram, event-bus) are observed estimates for
    operational questions, never billing figures.
  * "Not edited" is derived from n8n_audit_workflow_updated_total, the
    event-bus counter for n8n.audit.workflow.updated. It fires whether or
    not a log-streaming destination exists.

Not carried over from the SQL version: executions by project. n8n exposes no
project label on any metric.
"""
import json
import sys
from pathlib import Path

PORTABLE = "--portable" in sys.argv

DS = {"type": "prometheus", "uid": "${ds}" if PORTABLE else "prometheus"}
# Portable: dashboard ships with $environment / $cluster selector variables
# (multi-select, default to all) on top of the local $job variable; local
# build keeps the single job filter it always had.
JOB = ('environment=~"$environment",cluster=~"$cluster",job="$job"'
       if PORTABLE else 'job="$job"')

NEXT_ID = 0
def nid():
    global NEXT_ID
    NEXT_ID += 1
    return NEXT_ID

def max_by_env(expr):
    """max(), grouped by (environment, cluster) in the portable build so a
    multi-env/cluster selection doesn't collapse distinct instances into one
    number; local build has one job per dashboard, so plain max() is enough."""
    return f'max by (environment, cluster) ({expr})' if PORTABLE else f'max({expr})'


def env_legend(suffix=None):
    """Portable: prefix with the {{environment}} template so a multi-select
    doesn't blend series into one number. Local: the suffix alone (or no
    legend at all when there isn't one)."""
    if PORTABLE:
        return "{{environment}}" + (f" · {suffix}" if suffix else "")
    return suffix


def grid(x, y, w, h):
    return {"x": x, "y": y, "w": w, "h": h}


def thresholds(*steps):
    """steps: (color, value) pairs; first value is None (base)."""
    if not steps:
        steps = (("green", None),)
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in steps]}


def target(expr, ref="A", *, legend=None, instant=False, interval=None, fmt=None):
    t = {"datasource": DS, "expr": expr, "refId": ref}
    if legend:
        t["legendFormat"] = legend
    if instant:
        t["instant"] = True
        t["range"] = False
    if interval:
        t["interval"] = interval
    if fmt:
        t["format"] = fmt
    return t


def stat(title, targets, x, y, w, h, *, unit="short", desc="", thr=None,
         text_mode="auto", color_mode="value", decimals=None):
    defaults = {"custom": {}, "thresholds": thr or thresholds(), "unit": unit}
    if decimals is not None:
        defaults["decimals"] = decimals
    return {
        "id": nid(), "type": "stat", "title": title, "description": desc,
        "datasource": DS, "gridPos": grid(x, y, w, h),
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": text_mode, "colorMode": color_mode,
        },
        "targets": targets,
    }


def gauge(title, targets, x, y, w, h, *, unit="percent", desc="", thr=None,
          vmin=0, vmax=100):
    return {
        "id": nid(), "type": "gauge", "title": title, "description": desc,
        "datasource": DS, "gridPos": grid(x, y, w, h),
        "fieldConfig": {"defaults": {"custom": {}, "thresholds": thr or thresholds(),
                                     "unit": unit, "min": vmin, "max": vmax},
                        "overrides": []},
        "options": {
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "showThresholdLabels": False, "showThresholdMarkers": True,
        },
        "targets": targets,
    }


def timeseries(title, targets, x, y, w, h, *, unit="short", desc="",
               stacking=None, overrides=None):
    custom = {"drawStyle": "line", "fillOpacity": 8, "lineWidth": 1, "showPoints": "never"}
    if stacking:
        custom["stacking"] = {"mode": stacking, "group": "A"}
        custom["drawStyle"] = "bars"
        custom["fillOpacity"] = 80
    return {
        "id": nid(), "type": "timeseries", "title": title, "description": desc,
        "datasource": DS, "gridPos": grid(x, y, w, h),
        "fieldConfig": {"defaults": {"custom": custom, "thresholds": thresholds(),
                                     "unit": unit},
                        "overrides": overrides or []},
        "options": {
            "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
        "targets": targets,
    }


def table(title, targets, x, y, w, h, *, desc="", columns, sort_by, overrides=None,
          hidden=()):
    """Instant multi-query table. `columns` maps raw field name -> header.
    Fields not in `columns` are hidden. Queries are joined on their shared
    labels via the merge transformation. `hidden` names extra raw fields to
    drop (e.g. a numerator query kept only to join on, never displayed)."""
    exclude = {"Time": True, "__name__": True, "job": True}
    for name in hidden:
        exclude[name] = True
    return {
        "id": nid(), "type": "table", "title": title, "description": desc,
        "datasource": DS, "gridPos": grid(x, y, w, h),
        "fieldConfig": {
            "defaults": {"custom": {"align": "auto", "cellOptions": {"type": "auto"},
                                    "filterable": True},
                         "thresholds": thresholds(), "unit": "short"},
            "overrides": overrides or [],
        },
        "options": {"cellHeight": "sm", "showHeader": True,
                    "sortBy": [{"displayName": sort_by, "desc": True}]},
        "transformations": [
            {"id": "merge", "options": {}},
            {"id": "organize", "options": {
                "excludeByName": exclude,
                "renameByName": columns,
                "indexByName": {name: i for i, name in enumerate(columns)},
            }},
        ],
        "targets": targets,
    }


def pct_override(field, header):
    return {
        "matcher": {"id": "byName", "options": header},
        "properties": [
            {"id": "unit", "value": "percentunit"},
            {"id": "min", "value": 0}, {"id": "max", "value": 1},
            {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "gradient"}},
            {"id": "color", "value": {"mode": "continuous-RdYlGr"}},
        ],
    }


def heat_override(header, scheme="continuous-BlPu", no_value=None):
    """Count column. decimals 0: increase() extrapolates, so raw values read
    like 7.0003 executions."""
    properties = [
        {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "gradient"}},
        {"id": "color", "value": {"mode": scheme}},
        {"id": "decimals", "value": 0},
    ]
    if no_value is not None:
        properties.append({"id": "noValue", "value": no_value})
    return {"matcher": {"id": "byName", "options": header}, "properties": properties}


# ---------------------------------------------------------------------------
# PromQL fragments
# ---------------------------------------------------------------------------
BY_WF = "by (workflow_id, workflow_name)"


def total(metric, window):
    """Per-series count of `metric` events inside `window`.

    n8n's event-bus counters (and the per-label children of the duration
    histogram) are created lazily on the first event and never
    zero-initialised, so plain increase() misses every event that happened
    before Prometheus saw the series: a counter born at 12 and flat since
    reports 0. Split the series set instead:
      * existed at window start  -> increase() over the window
      * born inside the window   -> its last value in the window (the events
                                    that created it)
    The two sets are disjoint, so `or` unions them. Both left-hand sides are
    range-vector functions, so a series that went stale inside the window
    (pod scaled away, HPA churn) still counts as long as it has a sample in
    the window; an instant selector there would drop it. A pod restart
    inside the window lands the new pod's series in the second set, which is
    the right answer too. Aggregate the result with sum()/sum by ()."""
    sel = f'{metric}{{{JOB}}}'
    return (f'((increase({sel}[{window}]) and {sel} offset {window}) '
            f'or (last_over_time({sel}[{window}]) unless {sel} offset {window}))')


HIST_COUNT = "n8n_workflow_execution_duration_seconds_count"
STARTED_RANGE = f'sum {BY_WF} ({total("n8n_workflow_started_total", "$__range")})'
SUCCESS_RANGE = f'sum {BY_WF} ({total("n8n_workflow_success_total", "$__range")})'
FAILED_RANGE = f'sum {BY_WF} ({total("n8n_workflow_failed_total", "$__range")})'
ACTIVE_WF = f'max {BY_WF} (n8n_active_workflow_info{{{JOB}}})'


def seen(metric, window):
    """Set of workflow_id with at least one `metric` event inside `window`.
    Aggregated by workflow_id only so a renamed workflow still joins onto
    its current name from n8n_active_workflow_info."""
    return f'sum by (workflow_id) ({total(metric, window)}) > 0'


SUCCESS_SEEN = seen("n8n_workflow_success_total", "$stale_window")
STARTED_SEEN = seen("n8n_workflow_started_total", "$stale_window")
UPDATED_SEEN = seen("n8n_audit_workflow_updated_total", "$zombie_window")

STALE = f'{ACTIVE_WF} unless on (workflow_id) ({SUCCESS_SEEN})'
ZOMBIE = (f'{ACTIVE_WF} and on (workflow_id) ({STARTED_SEEN}) '
          f'unless on (workflow_id) ({UPDATED_SEEN})')

quota_thr = thresholds(("green", None), ("yellow", 70), ("orange", 90), ("red", 100))

panels = []

# --- Row 1: quota (lifetime statistics gauges) -------------------------------
# These come from n8n's workflow_statistics table via the licence-metrics
# query, are gauges, survive pod restarts, and are the only stock metrics that
# carry n8n's root/production eligibility rule. Every pod reports the same
# shared value (300s cache), hence max(), never sum().
ROOT = max_by_env(f'n8n_production_root_executions{{{JOB}}}')
PROD = max_by_env(f'n8n_production_executions{{{JOB}}}')
MANUAL = max_by_env(f'n8n_manual_executions{{{JOB}}}')

panels.append(stat(
    "Production root executions (lifetime)",
    [target(ROOT, instant=True, legend=env_legend())],
    0, 0, 6, 8,
    desc="n8n_production_root_executions: the number n8n's own licence "
         "reporting uses. Root executions only (no sub-workflows, no manual, no "
         "error-workflow runs); success, error and crashed all count. Lifetime "
         "since the database was created; a decrease means a restore or clone, "
         "not a restart. Needs N8N_METRICS_INCLUDE_WORKFLOW_STATISTICS; "
         "refreshes every 300s.",
))
panels.append(gauge(
    "Lifetime root executions vs quota",
    [target(f'{ROOT} / $quota', instant=True, legend=env_legend())],
    6, 0, 6, 8,
    unit="percentunit", vmin=0, vmax=1,
    thr=thresholds(("green", None), ("yellow", 0.7), ("orange", 0.9), ("red", 1)),
    desc="Production root executions as a share of $quota (editable textbox). "
         "Lifetime, not per period: to get usage for a contract period, "
         "subtract a stored baseline outside Grafana. Colours at 70 / 90 / 100 %.",
))
panels.append(stat(
    "Completed executions (lifetime)",
    [target(ROOT, "A", legend=env_legend("production root"), instant=True),
     target(PROD, "B", legend=env_legend("production incl. sub-workflows"), instant=True),
     target(MANUAL, "C", legend=env_legend("manual"), instant=True)],
    12, 0, 6, 8, text_mode="value_and_name",
    desc="Three statistics totals side by side. production + manual is the "
         "broadest completed-run total n8n keeps; it still excludes canceled, "
         "unfinished and chat-mode runs. None of these is 'all executions'.",
))
panels.append(stat(
    "Workflows: total / active",
    [target(max_by_env(f'n8n_workflows{{{JOB}}}'), "A", legend=env_legend("total"), instant=True),
     target(max_by_env(f'n8n_active_workflow_count{{{JOB}}}'), "B", legend=env_legend("active"), instant=True)],
    18, 0, 6, 8, text_mode="value_and_name",
    desc="n8n_workflows (all, incl. inactive) next to n8n_active_workflow_count.",
))

# --- Row 2: observed volume in range (runtime counters) ----------------------
panels.append(timeseries(
    "Hourly finished executions by mode (observed)",
    [target(f'sum by (mode) ({total(HIST_COUNT, "1h")})',
            legend="{{mode}}", interval="1h")],
    0, 8, 18, 8, stacking="normal",
    desc="From the execution-duration histogram: every finished execution, "
         "split by n8n mode, one bar per hour. trigger / webhook / cli / retry "
         "/ evaluation are the production-eligible modes; manual, integrated "
         "(sub-workflow), error (error workflow), chat and internal are not. "
         "No source label, so Instance AI runs cannot be separated. Hourly on "
         "purpose: a 1d step is evaluated at midnight UTC and hides the "
         "current day; calendar-day and business-timezone totals belong in a "
         "snapshot collector, not in PromQL. Counters reset with the emitting "
         "main pod.",
))
panels.append(stat(
    "Finished executions in range (observed)",
    [target(f'sum by (status) ({total(HIST_COUNT, "$__range")})', legend="{{status}}", instant=True)],
    18, 8, 6, 8, text_mode="value_and_name",
    desc="Same histogram over the dashboard range, split success / failed. "
         "Operational estimate: counts what Prometheus observed, so a scrape "
         "gap or retention shorter than the range under-reports. Not a billing "
         "figure; use the lifetime gauges above for that.",
    thr=thresholds(("green", None)),
))

# --- Row 3: hotspots ---------------------------------------------------------
panels.append(table(
    "Top 10 workflows by executions (range)",
    [target(f'topk(10, {STARTED_RANGE})', "A", instant=True, fmt="table"),
     target(f'clamp_max((({SUCCESS_RANGE}) / ({STARTED_RANGE})) and on (workflow_id, workflow_name) topk(10, {STARTED_RANGE}), 1)',
            "B", instant=True, fmt="table")],
    0, 16, 12, 8,
    desc="n8n_workflow_started_total by workflow over the range, with success "
         "ratio. Needs the workflow_id / workflow_name label flags. Hidden "
         "label \"ID\" disambiguates renamed workflows.",
    columns={"workflow_name": "Workflow", "workflow_id": "ID",
             "Value #A": "Executions", "Value #B": "Success ratio"},
    sort_by="Executions",
    overrides=[heat_override("Executions"), pct_override("Value #B", "Success ratio")],
))
panels.append(table(
    "Top 10 workflows by failures (range)",
    [target(f'topk(10, {FAILED_RANGE} > 0)', "A", instant=True, fmt="table"),
     target(f'clamp_max((({FAILED_RANGE}) / ({STARTED_RANGE})) and on (workflow_id, workflow_name) topk(10, {FAILED_RANGE} > 0), 1)',
            "B", instant=True, fmt="table")],
    12, 16, 12, 8,
    desc="n8n_workflow_failed_total by workflow over the range, with failure "
         "ratio. Empty when nothing failed.",
    columns={"workflow_name": "Workflow", "workflow_id": "ID",
             "Value #A": "Failures", "Value #B": "Failure ratio"},
    sort_by="Failures",
    overrides=[
        heat_override("Failures", "continuous-YlRd"),
        {"matcher": {"id": "byName", "options": "Failure ratio"},
         "properties": [
             {"id": "unit", "value": "percentunit"},
             {"id": "min", "value": 0}, {"id": "max", "value": 1},
             {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "gradient"}},
             {"id": "color", "value": {"mode": "continuous-GrYlRd"}},
         ]},
    ],
))

# --- Row 4: unattended workflows --------------------------------------------
panels.append(table(
    "Stale active workflows (no success in $stale_window)",
    [target(STALE, "A", instant=True, fmt="table"),
     target(f'sum by (workflow_id) ({total("n8n_workflow_failed_total", "$stale_window")}) '
            f'and on (workflow_id) ({STALE})', "B", instant=True, fmt="table")],
    0, 24, 12, 8,
    desc="Active workflows (n8n_active_workflow_info, leader main) with no "
         "observed n8n_workflow_success_total event in $stale_window, and how "
         "often they failed in that window. Either broken or never triggered. "
         "$stale_window must not exceed Prometheus retention or the table "
         "over-reports.",
    columns={"workflow_name": "Workflow", "workflow_id": "ID", "Value #B": "Failures"},
    sort_by="Failures",
    hidden=("Value #A",),
    overrides=[heat_override("Failures", "continuous-YlRd", no_value="0")],
))
panels.append(table(
    "Zombie workflows (running, not edited in $zombie_window)",
    [target(ZOMBIE, "A", instant=True, fmt="table"),
     target(f'sum by (workflow_id) ({total("n8n_workflow_started_total", "$zombie_window")}) '
            f'and on (workflow_id) ({ZOMBIE})', "B", instant=True, fmt="table")],
    12, 24, 12, 8,
    desc="Active workflows that executed in $stale_window but had no observed "
         "n8n.audit.workflow.updated event in $zombie_window (event-bus counter "
         "n8n_audit_workflow_updated_total). Still doing work, nobody is "
         "looking at them. $zombie_window must not exceed Prometheus retention; "
         "on an instance younger than the window every running workflow "
         "shows here. Executions column = starts in $zombie_window.",
    columns={"workflow_name": "Workflow", "workflow_id": "ID", "Value #B": "Executions"},
    sort_by="Executions",
    hidden=("Value #A",),
    overrides=[heat_override("Executions")],
))

# --- Row 5: instance totals --------------------------------------------------
panels.append(stat(
    "Instance totals",
    [target(max_by_env(f'n8n_users{{{JOB}}}'), "A", legend=env_legend("users"), instant=True),
     target(max_by_env(f'n8n_enabled_users{{{JOB}}}'), "B", legend=env_legend("enabled users"), instant=True),
     target(max_by_env(f'n8n_credentials{{{JOB}}}'), "C", legend=env_legend("credentials"), instant=True),
     target(max_by_env(f'n8n_manual_executions{{{JOB}}}'), "D", legend=env_legend("manual executions (lifetime)"), instant=True)],
    0, 32, 24, 6, text_mode="value_and_name",
    desc="Lifetime counts from n8n's licence metrics. Needs "
         "N8N_METRICS_INCLUDE_WORKFLOW_STATISTICS.",
))

# ---------------------------------------------------------------------------
# Templating
# ---------------------------------------------------------------------------
templating = []
if PORTABLE:
    templating.append({
        "type": "datasource", "name": "ds", "label": "Prometheus",
        "query": "prometheus", "hide": 0, "refresh": 1,
        "regex": "",
        "multi": False, "includeAll": False,
        "current": {},
        "options": [],
    })
    templating.append({
        "type": "query", "name": "environment", "label": "Environment", "hide": 0,
        "datasource": DS,
        "query": {"qryType": 1,
                  "query": 'label_values(n8n_nodejs_heap_size_used_bytes{job="n8n"}, environment)',
                  "refId": "environment-variable"},
        "definition": 'label_values(n8n_nodejs_heap_size_used_bytes{job="n8n"}, environment)',
        "refresh": 1, "sort": 1, "includeAll": True, "allValue": ".*",
        "multi": True, "current": {}, "options": [],
    })
    templating.append({
        "type": "query", "name": "cluster", "label": "Cluster", "hide": 0,
        "datasource": DS,
        "query": {"qryType": 1,
                  "query": 'label_values(n8n_nodejs_heap_size_used_bytes{job="n8n",environment=~"$environment"}, cluster)',
                  "refId": "cluster-variable"},
        "definition": 'label_values(n8n_nodejs_heap_size_used_bytes{job="n8n",environment=~"$environment"}, cluster)',
        "refresh": 1, "sort": 1, "includeAll": True, "allValue": ".*",
        "multi": True, "current": {}, "options": [],
    })
JOB_QUERY = ('label_values(n8n_nodejs_heap_size_used_bytes{environment=~"$environment",cluster=~"$cluster"}, job)'
             if PORTABLE else 'label_values(n8n_nodejs_heap_size_used_bytes, job)')
templating.append({
    "type": "query", "name": "job", "label": "n8n scrape job", "hide": 0,
    "datasource": DS,
    "query": {"qryType": 1, "query": JOB_QUERY, "refId": "variable"},
    "definition": JOB_QUERY,
    "refresh": 1, "sort": 1, "includeAll": False, "multi": False,
    "current": {} if PORTABLE else {"selected": True, "text": "n8n", "value": "n8n"},
    "options": [],
})
templating.append({
    "type": "textbox", "name": "quota", "label": "Execution quota",
    "description": "Lifetime production root executions allowed (licence quota); "
                   "the gauge shows usage against it. Editable per session.",
    "query": "600000", "hide": 0,
    "current": {"selected": True, "text": "600000", "value": "600000"},
    "options": [{"selected": True, "text": "600000", "value": "600000"}],
})
templating.append({
    "type": "textbox", "name": "stale_window", "label": "Stale window",
    "description": "Lookback for the stale table and the executed-recently test of the zombie table. Keep at or below Prometheus retention.",
    "query": "7d", "hide": 0,
    "current": {"selected": True, "text": "7d", "value": "7d"},
    "options": [{"selected": True, "text": "7d", "value": "7d"}],
})
templating.append({
    "type": "textbox", "name": "zombie_window", "label": "Zombie window",
    "description": "Lookback for the not-edited test of the zombie table. Keep at or below Prometheus retention.",
    "query": "30d", "hide": 0,
    "current": {"selected": True, "text": "30d", "value": "30d"},
    "options": [{"selected": True, "text": "30d", "value": "30d"}],
})

dashboard = {
    "id": None,
    "uid": "n8n-governance-portable" if PORTABLE else "n8n-governance",
    "title": "n8n — Governance & Quota" if PORTABLE else "n8n Governance & Quota",
    "description": (
        "Who is using the instance and what is unattended: execution volume "
        "against a quota, per-workflow hotspots, stale and zombie active "
        "workflows, lifetime instance totals. Prometheus only, no SQL against "
        "n8n's tables. Needs N8N_METRICS_INCLUDE_WORKFLOW_STATISTICS, "
        "_WORKFLOW_INFO, _MESSAGE_EVENT_BUS_METRICS and the "
        "_WORKFLOW_ID_LABEL / _WORKFLOW_NAME_LABEL flags; the 7d / 30d tables "
        "need matching Prometheus retention."
        + ("" if PORTABLE else
           " Generated by dashboards/build-governance-dashboard.py.")
    ),
    "tags": (["n8n", "portable", "n8n-solutions", "terraform-managed"] if PORTABLE
             else ["n8n", "governance", "prometheus"]),
    "editable": True,
    "graphTooltip": 1,
    # Fixed business timezone so daily panels line up the same for everyone.
    "timezone": "utc" if PORTABLE else "Europe/Berlin",
    "schemaVersion": 39 if PORTABLE else 42,
    "version": 1,
    "refresh": "5m",
    "time": {"from": "now-30d", "to": "now"},
    "timepicker": {},
    "templating": {"list": templating},
    "annotations": {"list": []},
    "links": [] if PORTABLE else [{
        "asDropdown": True, "icon": "external link", "includeVars": False,
        "keepTime": True, "tags": ["n8n"], "targetBlank": False,
        "title": "n8n dashboards", "type": "dashboards"}],
    "panels": panels,
}

here = Path(__file__).resolve().parent
out = (here / "upstream" if PORTABLE else here) / "n8n-governance.json"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(dashboard, indent=2, ensure_ascii=False) + "\n")
print(f"wrote {out.relative_to(here.parent)}  ({len(panels)} panels)")
