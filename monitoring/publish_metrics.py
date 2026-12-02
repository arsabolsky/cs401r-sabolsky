"""
NorthStar — CloudWatch metric publisher, Lab 6 Task 1.

Runs on the operator's laptop AFTER an Evidently drift job completes, under the
operator's own AWS identity. It is deliberately not part of the processing job:
installing Evidently upgrades urllib3 past what the container's botocore
supports, so the job writes its findings to S3 and this script publishes them.

What it publishes (namespace NorthStar/ChurnModel, dimension EndpointName):

  Model layer   (from drift_violations.json)
    DriftDetected          1 if any feature drifted, else 0     -> P3 alert at >= 1
    DriftViolationCount    number of drifted features
    DriftCapturedRecords   size of the comparison window (trust needs >= 500)

  Business layer (from the endpoint's own data capture)
    ChurnAlertVolume            predictions today at or above --alert-threshold,
                                i.e. customers the model flags for retention
    ChurnAlertVolume7dAvg       mean of the previous 7 daily ChurnAlertVolume values
    ChurnAlertVolumeChangePct   100 * (today - 7d avg) / 7d avg -> P4 alert at < -30

ChurnAlertVolume is a proxy for the business outcome: retention offers can only
go to customers the model flags, so a sudden drop in flagged customers means
either the customer base changed or the model stopped seeing churn -- both worth
a human look before marketing notices the offer queue went quiet.

Usage (from the repo root):
  python monitoring/publish_metrics.py \
      --bucket northstar-dev-data-<account> \
      --violations monitoring/reports/drift_violations.json
Add --dry-run to print the metrics without publishing.
"""

import argparse
import datetime as dt
import json
import sys

import boto3

NAMESPACE = "NorthStar/ChurnModel"


def read_violations(path: str) -> dict:
    with open(path) as fh:
        summary = json.load(fh)
    for key in ("drift_detected", "violation_count", "captured_records"):
        if key not in summary:
            sys.exit(f"FATAL: {path} has no '{key}'. Is this a drift_violations.json?")
    return summary


def daily_alert_volume(s3, bucket: str, endpoint: str, day: dt.date,
                       threshold: float) -> tuple[int, int]:
    """Count today's captured predictions, and those at or above `threshold`.

    Capture is partitioned datacapture/<endpoint>/<variant>/<yyyy>/<mm>/<dd>/<hh>/,
    so every variant's objects for one UTC day are found by listing each variant
    prefix with the date path appended.
    """
    base = f"datacapture/{endpoint}/"
    variants = [p["Prefix"] for page in s3.get_paginator("list_objects_v2").paginate(
                    Bucket=bucket, Prefix=base, Delimiter="/")
                for p in page.get("CommonPrefixes", [])]
    total = flagged = 0
    for vprefix in variants:
        day_prefix = f"{vprefix}{day:%Y/%m/%d}/"
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=day_prefix):
            for obj in page.get("Contents", []):
                body = s3.get_object(Bucket=bucket, Key=obj["Key"])["Body"].read().decode()
                for line in body.splitlines():
                    if not line.strip():
                        continue
                    try:
                        out = json.loads(line)["captureData"]["endpointOutput"]["data"]
                    except (json.JSONDecodeError, KeyError):
                        continue
                    for score in out.strip().replace(",", "\n").split():
                        try:
                            value = float(score)
                        except ValueError:
                            continue
                        total += 1
                        flagged += value >= threshold
    return total, flagged


def trailing_average(cw, endpoint: str, today: dt.date, current: int) -> tuple[float, int]:
    """Mean of the previous 7 daily ChurnAlertVolume values already in CloudWatch.

    With no history (the first day this runs), the 7-day average falls back to
    today's value, which makes the change 0% -- no alert on day one.
    """
    start = dt.datetime.combine(today - dt.timedelta(days=7), dt.time(), dt.timezone.utc)
    end = dt.datetime.combine(today, dt.time(), dt.timezone.utc)
    points = cw.get_metric_statistics(
        Namespace=NAMESPACE, MetricName="ChurnAlertVolume",
        Dimensions=[{"Name": "EndpointName", "Value": endpoint}],
        StartTime=start, EndTime=end, Period=86400, Statistics=["Maximum"],
    )["Datapoints"]
    if not points:
        return float(current), 0
    return sum(p["Maximum"] for p in points) / len(points), len(points)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--bucket", required=True, help="northstar-dev-data-<account>")
    ap.add_argument("--violations", default="monitoring/reports/drift_violations.json",
                    help="drift_violations.json downloaded from the completed drift job")
    ap.add_argument("--endpoint", default="northstar-churn-prod")
    ap.add_argument("--alert-threshold", type=float, default=0.5,
                    help="churn probability at or above which a customer is flagged")
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    session = boto3.Session(region_name=args.region)
    s3, cw = session.client("s3"), session.client("cloudwatch")
    now = dt.datetime.now(dt.timezone.utc)
    dims = [{"Name": "EndpointName", "Value": args.endpoint}]

    drift = read_violations(args.violations)
    total, flagged = daily_alert_volume(s3, args.bucket, args.endpoint, now.date(),
                                        args.alert_threshold)
    avg7, days = trailing_average(cw, args.endpoint, now.date(), flagged)
    change_pct = 0.0 if avg7 == 0 else 100.0 * (flagged - avg7) / avg7

    metrics = [
        ("DriftDetected", 1.0 if drift["drift_detected"] else 0.0, "Count"),
        ("DriftViolationCount", float(drift["violation_count"]), "Count"),
        ("DriftCapturedRecords", float(drift["captured_records"]), "Count"),
        ("ChurnAlertVolume", float(flagged), "Count"),
        ("ChurnAlertVolume7dAvg", float(avg7), "Count"),
        ("ChurnAlertVolumeChangePct", float(change_pct), "Percent"),
    ]

    print(f"predictions captured today: {total:,}; flagged at >= {args.alert_threshold}: "
          f"{flagged:,}; 7-day average {avg7:.1f} from {days} prior day(s)")
    for name, value, unit in metrics:
        print(f"  {NAMESPACE} {name:<27} {value:>10.2f} {unit}")

    if args.dry_run:
        print("dry run: nothing published")
        return 0
    cw.put_metric_data(Namespace=NAMESPACE, MetricData=[
        {"MetricName": name, "Dimensions": dims, "Timestamp": now,
         "Value": value, "Unit": unit}
        for name, value, unit in metrics
    ])
    print(f"published {len(metrics)} metrics at {now:%Y-%m-%dT%H:%M:%SZ}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
