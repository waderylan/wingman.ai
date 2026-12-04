"""Measured Google Cloud usage of the deployment over a recent window, and a seven-day projection at list prices.

Reads Cloud Monitoring (Cloud Run requests and billable instance time per service; Firestore reads, writes and
deletes) for the window ending now, scales it to 168 hours and prices it with the us-central1 list prices in
docs/research/gcp-services.md. Read-only. This is a measurement of the sampled traffic, not an invoice.

    .venv\\Scripts\\python infra/cloud/usage.py [--hours 1]
"""
import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parents[2]
WEEK_HOURS = 168
# Section 3 of docs/Deployment_Topology.md: (vCPU, GiB) per service; request-based billing.
SIZES = {"coordinator": (1, 1.0), "web": (1, 0.5)}
VCPU_SECOND, GIB_SECOND, PER_REQUEST = 0.000024, 0.0000025, 0.40 / 1_000_000
FIRESTORE = {"read": (0.03 / 100_000, 50_000), "write": (0.09 / 100_000, 20_000), "delete": (0.01 / 100_000, 20_000)}


def series(token: str, project: str, metric: str, start: datetime, end: datetime, group_by: str | None) -> dict:
    """The metric summed over the window, per group_by label value (or under 'all')."""
    params = {"filter": f'metric.type="{metric}"',
              "interval.startTime": start.isoformat().replace("+00:00", "Z"),
              "interval.endTime": end.isoformat().replace("+00:00", "Z"),
              "aggregation.alignmentPeriod": f"{int((end - start).total_seconds())}s",
              "aggregation.perSeriesAligner": "ALIGN_SUM",
              "aggregation.crossSeriesReducer": "REDUCE_SUM"}
    if group_by:
        params["aggregation.groupByFields"] = group_by
    response = httpx.get(f"https://monitoring.googleapis.com/v3/projects/{project}/timeSeries", params=params,
                         headers={"Authorization": f"Bearer {token}"}, timeout=60)
    response.raise_for_status()
    totals: dict[str, float] = {}
    for item in response.json().get("timeSeries", []):
        key = item["resource"]["labels"].get(group_by.rsplit(".", 1)[-1], "all") if group_by else "all"
        for point in item["points"]:
            value = point["value"]
            totals[key] = totals.get(key, 0) + float(value.get("int64Value", value.get("doubleValue", 0)))
    return totals


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=float, default=1.0)
    hours = parser.parse_args().hours
    deployment = json.loads((ROOT / "scratch/cloud-deployment/deployment.json").read_text())
    project = deployment["project"]
    gcloud = shutil.which("gcloud")
    if not gcloud:
        sys.exit("gcloud is required for an access token")
    token = subprocess.run([gcloud, "auth", "print-access-token"], capture_output=True, text=True,
                           check=True).stdout.strip()
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start = end - timedelta(hours=hours)
    scale = WEEK_HOURS / hours

    requests = series(token, project, "run.googleapis.com/request_count", start, end, "resource.label.service_name")
    instance = series(token, project, "run.googleapis.com/container/billable_instance_time", start, end,
                      "resource.label.service_name")
    operations = {kind: series(token, project, f"firestore.googleapis.com/document/{kind}_ops_count", start, end,
                               None).get("all", 0) for kind in FIRESTORE}

    la = ZoneInfo("America/Los_Angeles")
    print(f"Window {start.astimezone(la):%Y-%m-%d %H:%M} to {end.astimezone(la):%H:%M} Los Angeles ({hours:g} h); "
          f"projection x{scale:g} to 168 h at list prices\n")
    total = 0.0
    rows = []
    for service, (cpu, gib) in SIZES.items():
        seconds, count = instance.get(service, 0), requests.get(service, 0)
        cost = seconds * scale * (cpu * VCPU_SECOND + gib * GIB_SECOND) + count * scale * PER_REQUEST
        total += cost
        rows.append({"service": service, "requests": count, "billable_instance_seconds": round(seconds, 1),
                     "week_requests": round(count * scale), "week_instance_hours": round(seconds * scale / 3600, 2),
                     "week_usd_before_free_tier": round(cost, 2)})
        print(f"{service:12} {count:8.0f} requests  {seconds:8.1f} instance-s   week: {count * scale:9.0f} requests, "
              f"{seconds * scale / 3600:6.2f} instance-h, ${cost:.2f}")
    firestore_rows = {}
    for kind, (price, free_per_day) in FIRESTORE.items():
        week = operations[kind] * scale
        gross = week * price
        net = max(0.0, week - free_per_day * 7) * price
        total += net
        firestore_rows[kind] = {"window": operations[kind], "week": round(week), "week_usd_gross": round(gross, 2),
                                "week_usd_after_daily_free": round(net, 2)}
        print(f"firestore {kind:6} {operations[kind]:8.0f} ops       week: {week:9.0f} ops, ${gross:.2f} gross, "
              f"${net:.2f} after the daily free allowance")
    print(f"\nProjected week: ${total:.2f} (Cloud Run before its monthly free tier; Firestore after its daily free "
          "allowance; excludes Tasks, Scheduler, Secret Manager, Artifact Registry, Logging and egress)")
    out = ROOT / "scratch/cloud-deployment/usage" / f"{end.astimezone(la):%Y%m%d-%H%M}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"window_start": start.isoformat(), "window_end": end.isoformat(), "hours": hours,
                               "cloud_run": rows, "firestore": firestore_rows,
                               "projected_week_usd": round(total, 2)}, indent=2))
    print(f"Saved {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
