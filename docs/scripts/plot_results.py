#!/usr/bin/env python3
"""Draws the figures of docs/load-and-chaos-testing.md from the metrics kept by Prometheus.

Each figure stacks what k6 saw (load and errors), the latency measured by the gateway and
the metric that explains the fault (pods, connection pool, circuit breaker, CPU), with the
periods of chaos as colored bands. The figures of the guide come from the runs of
2026-11-30; to draw those of new runs, edit FIGURES (test id and times in UTC, printed by
"make load-run") while Prometheus still has them (retention: 10 days).

    kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090 &
    python3 docs/scripts/plot_results.py                 # every figure
    python3 docs/scripts/plot_results.py pod-kill-customers

Requires matplotlib. Writes docs/images/<figure>.png.
"""
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

PROMETHEUS = os.environ.get("PROMETHEUS_URL", "http://127.0.0.1:9090")
OUT = os.path.join(os.path.dirname(__file__), "..", "images")
DAY = "2026-11-30"

# --- Queries ----------------------------------------------------------------------------

def k6_requests(testid):
    return {"title": "What k6 sees (requests per second)", "unit": "req/s", "series": [
        (f'sum(rate(k6_http_reqs_total{{testid="{testid}"}}[30s]))', "all requests", "tab:blue"),
        (f'sum(rate(k6_http_reqs_total{{testid="{testid}",expected_response="false"}}[30s]))',
         "errors", "tab:red"),
    ]}

def k6_vus(testid):
    return {"title": "Virtual users started by k6", "unit": "VUs", "series": [
        (f'sum(k6_vus{{testid="{testid}"}})', "virtual users", "tab:purple")]}

def k6_errors_by_route(testid):
    return {"title": "Errors seen by k6, per route (per second)", "unit": "err/s", "series": [
        (f'sum by (name) (rate(k6_http_reqs_total{{testid="{testid}",expected_response="false"}}[30s]))',
         "{name}", None)]}

GATEWAY_LATENCY = {"title": "Mean latency per route, at the gateway", "unit": "ms", "log": True, "series": [
    ('1000 * sum by (routeId) (rate(spring_cloud_gateway_requests_seconds_sum{namespace="petclinic"}[30s]))'
     ' / sum by (routeId) (rate(spring_cloud_gateway_requests_seconds_count{namespace="petclinic"}[30s]))',
     "{routeId}", None),
    ('1000 * sum(rate(http_server_requests_seconds_sum{namespace="petclinic",app_kubernetes_io_component="api-gateway",'
     'uri="/api/gateway/owners/{ownerId}"}[30s])) / sum(rate(http_server_requests_seconds_count{namespace="petclinic",'
     'app_kubernetes_io_component="api-gateway",uri="/api/gateway/owners/{ownerId}"}[30s]))',
     "owner details (customers + visits)", "black"),
]}

def available_pods(deployment):
    return {"title": f"Available pods of {deployment}", "unit": "pods", "series": [
        (f'kube_deployment_status_replicas_available{{namespace="petclinic",deployment="{deployment}"}}',
         deployment, "tab:green")]}

HIKARI = {"title": "Connection pool of customers-service (Hikari: 10 connections per pod, 2 pods)",
          "unit": "connections",
          "series": [
              ('sum(hikaricp_connections_active{namespace="petclinic",app_kubernetes_io_component="customers-service"})',
               "in use (20 at most)", "tab:orange"),
              ('sum(hikaricp_connections_pending{namespace="petclinic",app_kubernetes_io_component="customers-service"})',
               "requests waiting for a connection", "tab:red"),
          ]}

def circuit_breaker(name):
    # One circuit breaker per pod of the gateway: they open and close independently
    return {"title": f"Circuit breaker {name} of the gateway, per pod", "unit": "state",
            "yticks": {0: "closed", 1: "half open", 2: "open"}, "series": [
        (f'sum by (pod) (resilience4j_circuitbreaker_state{{namespace="petclinic",name="{name}",state="half_open"}})'
         f' + 2 * sum by (pod) (resilience4j_circuitbreaker_state{{namespace="petclinic",name="{name}",state="open"}})',
         "{pod}", None)]}

CPU_CUSTOMERS = {"title": "CPU of the customers-service pods, and of the workers", "unit": "cores", "series": [
    ('sum by (pod) (rate(container_cpu_usage_seconds_total{namespace="petclinic",pod=~"customers-service.*",container!=""}[1m]))',
     "{pod}", None),
    ('2 * (1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle",instance=~"192.168.1.23.:9100"}[1m])))',
     "worker {instance} (of 2 cores)", None),
]}

CPU_WORKERS = {"title": "CPU of the workers (2 cores each)", "unit": "cores", "series": [
    ('2 * (1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle",instance=~"192.168.1.23.:9100"}[1m])))',
     "worker {instance}", None)]}

# --- Figures ----------------------------------------------------------------------------
# bands: (start, end, label); marks: (time, label). Times in UTC, on DAY.

FIGURES = {
    "pod-kill-customers": {
        "title": "pod-kill-customers: one of the 2 pods of customers-service killed, under 8 sessions/s",
        "start": "17:16:30", "end": "17:24:00",
        "marks": [("17:18:10", "pod killed"), ("17:20:31", "Eureka evicts it")],
        "panels": [k6_requests("soak-20261130-181609"), GATEWAY_LATENCY, available_pods("customers-service")],
    },
    "pod-kill-discovery-server": {
        "title": "pod-kill-discovery-server: the only pod of Eureka killed, under 8 sessions/s",
        "start": "18:10:45", "end": "18:16:30",
        "marks": [("18:12:16", "Eureka killed"), ("18:12:53", "services register again")],
        "panels": [k6_requests("soak-20261130-191015"), k6_errors_by_route("soak-20261130-191015"),
                   available_pods("discovery-server")],
    },
    "network-partition-gateway-visits": {
        "title": "network-partition-gateway-visits: gateway and visits-service cut for 2 minutes",
        "start": "18:16:00", "end": "18:21:15",
        "bands": [("18:17:20", "18:19:20", "partition")],
        "panels": [k6_requests("soak-20261130-191015"), GATEWAY_LATENCY, circuit_breaker("getOwnerDetails")],
    },
    "network-delay-mysql": {
        "title": "network-delay-mysql: +200 ms on the packets of MySQL for 2 minutes (step of the Workflow)",
        "start": "18:22:30", "end": "18:28:00",
        "bands": [("18:23:20", "18:25:20", "MySQL +200 ms")],
        "panels": [k6_requests("soak-20261130-191015"), GATEWAY_LATENCY, HIKARI,
                   circuit_breaker("defaultCircuitBreaker")],
    },
    "stress-cpu-customers": {
        "title": "stress-cpu-customers: 2 CPU burnt in each pod of customers-service for 3 minutes",
        "start": "17:40:30", "end": "17:47:00",
        "bands": [("17:42:20", "17:45:20", "CPU stress")],
        "panels": [k6_requests("soak-20261130-182718"), GATEWAY_LATENCY, CPU_CUSTOMERS],
    },
    "workflow-cascade": {
        "title": "workflow-cascade: kill, pause, slow MySQL, pause, CPU stress",
        "start": "18:20:00", "end": "18:31:00",
        "marks": [("18:21:20", "kill customers"), ("18:23:35", "Eureka evicts it")],
        "bands": [("18:21:50", "18:23:20", "pause"), ("18:23:20", "18:25:20", "MySQL +200 ms"),
                  ("18:25:20", "18:26:50", "pause"), ("18:26:50", "18:28:50", "CPU stress")],
        "panels": [k6_requests("soak-20261130-191015"), GATEWAY_LATENCY, HIKARI],
    },
}

# The load scenarios, without chaos: the marks give the steps of the load
FIGURES["load"] = {
    "title": "load: steps of 5, 10 and 15 users, 3 minutes each",
    "start": "19:12:00", "end": "19:25:30",
    "marks": [("19:13:20", "5 VUs"), ("19:17:20", "10 VUs"), ("19:21:20", "15 VUs")],
    "panels": [k6_vus("load-20261130-201212"), k6_requests("load-20261130-201212"), GATEWAY_LATENCY,
               CPU_WORKERS],
}
FIGURES["stress"] = {
    "title": "stress: arrival rate from 5 to 60 sessions/s, until it breaks",
    "start": "19:25:00", "end": "19:36:00",
    "marks": [("19:27:15", "15/s"), ("19:29:15", "30/s"), ("19:31:15", "45/s"), ("19:33:15", "60/s")],
    "panels": [k6_vus("stress-20261130-202505"), k6_requests("stress-20261130-202505"), GATEWAY_LATENCY,
               HIKARI, circuit_breaker("defaultCircuitBreaker"), CPU_WORKERS],
}

# --- Drawing ----------------------------------------------------------------------------

def at(hms):
    return dt.datetime.fromisoformat(f"{DAY}T{hms}+00:00")

def query_range(expr, start, end, step="15s"):
    params = urllib.parse.urlencode({"query": expr, "start": start.isoformat(), "end": end.isoformat(),
                                     "step": step})
    with urllib.request.urlopen(f"{PROMETHEUS}/api/v1/query_range?{params}", timeout=30) as resp:
        body = json.load(resp)
    if body["status"] != "success":
        raise RuntimeError(f"{expr}: {body}")
    return body["data"]["result"]

def draw(name, fig_spec):
    start, end = at(fig_spec["start"]), at(fig_spec["end"])
    panels = fig_spec["panels"]
    fig, axes = plt.subplots(len(panels), 1, figsize=(11, 2.6 * len(panels) + 0.6), sharex=True)
    fig.suptitle(fig_spec["title"], fontsize=11, fontweight="bold")
    for ax, panel in zip(axes, panels):
        for expr, label, color in panel["series"]:
            for result in query_range(expr, start, end):
                points = [(dt.datetime.fromtimestamp(t, dt.timezone.utc), float(v))
                          for t, v in result["values"] if v not in ("NaN", "+Inf", "-Inf")]
                if not points:
                    continue
                legend = label.format(**result["metric"]) if "{" in label else label
                ax.plot([p[0] for p in points], [p[1] for p in points], label=legend, color=color,
                        linewidth=1.4, drawstyle="steps-post" if "yticks" in panel else "default")
        ax.set_title(panel["title"], fontsize=9, loc="left")
        ax.set_ylabel(panel["unit"], fontsize=8)
        if panel.get("log"):
            ax.set_yscale("log")
        if "yticks" in panel:
            ax.set_yticks(list(panel["yticks"]), list(panel["yticks"].values()))
            ax.set_ylim(-0.2, max(panel["yticks"]) + 0.2)
        ax.grid(True, alpha=0.3)
        ax.tick_params(labelsize=8)
        handles, _ = ax.get_legend_handles_labels()
        if handles:
            ax.legend(fontsize=7, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)
        for b_start, b_end, b_label in fig_spec.get("bands", []):
            pause = b_label == "pause"
            ax.axvspan(at(b_start), at(b_end), color="tab:gray" if pause else "tab:red",
                       alpha=0.07 if pause else 0.12)
        for m_time, _ in fig_spec.get("marks", []):
            ax.axvline(at(m_time), color="tab:red", linestyle="--", linewidth=1)
    top = axes[0]
    for b_start, b_end, b_label in fig_spec.get("bands", []):
        middle = at(b_start) + (at(b_end) - at(b_start)) / 2
        # Inside the panel, between the load and the errors: the marks go above it
        top.annotate(b_label, (middle, 0.55), xycoords=("data", "axes fraction"), ha="center", va="center",
                     fontsize=8, color="dimgray" if b_label == "pause" else "tab:red")
    # A mark close to the previous one goes one line higher, so that the labels do not overlap
    level, previous = 0, None
    for m_time, m_label in fig_spec.get("marks", []):
        close = previous is not None and (at(m_time) - previous) < (end - start) * 0.12
        level = level + 1 if close else 0
        previous = at(m_time)
        top.annotate(m_label, (at(m_time), 1.0), xycoords=("data", "axes fraction"), ha="left",
                     va="bottom", fontsize=8, color="tab:red", xytext=(3, 11 * level), textcoords="offset points")
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=dt.timezone.utc))
    axes[-1].set_xlabel(f"UTC time, {DAY}", fontsize=8)
    fig.tight_layout()
    path = os.path.join(OUT, f"{name}.png")
    fig.savefig(path, dpi=110, bbox_inches="tight")
    plt.close(fig)
    print(path)

def main():
    os.makedirs(OUT, exist_ok=True)
    names = sys.argv[1:] or list(FIGURES)
    for name in names:
        draw(name, FIGURES[name])

if __name__ == "__main__":
    main()
