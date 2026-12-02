# NorthStar Alert Architecture (Lab 6 Task 3)

Scope: the churn model endpoint `northstar-churn-prod`, its data pipeline, and the Track B
offer-generation system. Every alert below is defined as code in this directory
(`main.tf`) and applied with Terraform; this file is the specification and the
escalation policy that the code implements.

## Alert set

ModelLatency is emitted in **microseconds**: 200 ms = `200000`, 500 ms = `500000`.

| # | Alert (resource name) | Layer | Condition | Tier | Notifies |
|---|---|---|---|---|---|
| 1 | `northstar-dev-p1-endpoint-5xx-errors` | Application / availability | Champion `Invocation5XXErrors` Sum > 5 per minute in 3 of 5 minutes | **P1** | `alerts-p1` |
| 2 | `northstar-dev-p1-latency-p95-500ms` | Application | Champion p95 `ModelLatency` > `500000` µs (500 ms) for 5 consecutive 1-min periods — Runbook B | **P1** | `alerts-p1` |
| 3 | `northstar-dev-p2-latency-p95-200ms` (+ `-routed` composite) | Application | Champion p95 `ModelLatency` > `200000` µs (200 ms) for 3 consecutive 1-min periods — the Task 1 threshold | **P2** | `alerts-p2`, via composite |
| 4 | `northstar-dev-p3-endpoint-cpu-high` | Infrastructure | Champion `CPUUtilization` Average > 80 for 3 consecutive 5-min periods | **P3** | `alerts-p3` |
| 5 | `northstar-dev-p3-model-drift-detected` (+ `-routed` composite) | Model | `NorthStar/ChurnModel DriftDetected` ≥ 1 (any planned feature drifted) — Runbook A | **P3** | `alerts-p3`, via composite |
| 6 | `northstar-dev-p3-glue-job-failed` (EventBridge rule) | Pipeline | Any `northstar-dev-*` Glue job run ends `FAILED`, `ERROR` or `TIMEOUT` | **P3** | `alerts-p3` |
| 7 | `northstar-dev-p3-offer-bedrock-throttles` | Offer generation (Track B) | Bedrock `InvocationThrottles` > 0 for the Haiku 4.5 profile in 2 of 3 five-minute periods | **P3** | `alerts-p3` |
| 8 | `northstar-dev-p4-endpoint-memory-high` | Infrastructure | Champion `MemoryUtilization` > 85% for 3 consecutive 5-min periods | **P4** | `alerts-p4` |
| 9 | `northstar-dev-p4-churn-alert-volume-drop` | Business | `ChurnAlertVolumeChangePct` < −30 (flagged customers today vs 7-day average) | **P4** | `alerts-p4` |

Plus one non-paging marker, `northstar-dev-maint-retraining-window`, used only to suppress
(see below). Distribution: 2 × P1, 1 × P2, 4 × P3, 2 × P4. The pages (P1/P2) are reserved for
things customers or the retention team feel within minutes; drift, pipeline and Bedrock
problems degrade quality over hours, so they go to Slack and a ticket.

Design choices:
- **No alert evaluates a single period.** The first request after a deploy runs about 6×
  slower (~24,000 µs) and the first CPU datapoint after InService is junk (measured
  1,101%). Multi-period evaluation keeps our own deployments from paging us.
- **CPU threshold reading.** SageMaker reports `CPUUtilization` as the **sum over vCPUs**,
  0–200% on these 2-vCPU instances. We apply the Task 1 "80%" literally as 80, i.e. 40% of
  the whole machine: an early, conservative warning, which is why it is P3 and not a page.
  80% of the whole machine would be 160.
- **Pipeline failures use the job's state-change event, not Glue task metrics**, because a
  run that died on an S3 AccessDenied reported `numFailedTasks = 0`.

## Escalation per tier

| Tier | Escalation action | Integration on the tier's SNS topic | Response target |
|---|---|---|---|
| **P1** | Wake the on-call ML engineer **and** page the engineering manager immediately | PagerDuty high-urgency service with a 15-minute escalation to the manager | Acknowledge in 5 min |
| **P2** | Page the on-call ML engineer | PagerDuty low-urgency service (pages in business hours, notifies overnight) | Acknowledge in 15 min |
| **P3** | Post to Slack `#northstar-ml-alerts` and open a ticket | AWS Chatbot → Slack, plus email-to-ticket (Jira) | Triage same business day |
| **P4** | Open a ticket only | Email-to-ticket (Jira) | Next working day |

Topics are `northstar-dev-alerts-p1` … `-p4`. The lab account has no PagerDuty or Slack, so
no subscriptions are committed; set `alert_email` to subscribe an inbox to every tier for
testing (`terraform apply -var alert_email=you@example.com`).

## Suppression rules

Both are real CloudWatch composite alarms with an **actions suppressor**: the underlying
alarm still changes state (and shows on the dashboard), but its notification is withheld
while the suppressor alarm is in ALARM.

1. **Scheduled retraining mutes drift.** Condition: `northstar-dev-maint-retraining-window`
   is in ALARM, i.e. the training pipeline has published `RetrainingInProgress = 1`.
   Suppressed: the P3 drift alert (`northstar-dev-p3-model-drift-routed`), for the window
   plus a 60-minute extension. Why: retraining replaces the reference data, so the next
   drift run compares against a moving baseline and would page on an expected change.
2. **One incident pages once (latency alert storm).** Condition:
   `northstar-dev-p1-latency-p95-500ms` is in ALARM. Suppressed: the P2 200 ms latency alert
   (`northstar-dev-p2-latency-p95-200ms-routed`), plus a 5-minute extension. Why: any latency
   above 500 ms is also above 200 ms, so without this rule a single slow-down pages the
   on-call twice at two tiers.

## Who runs what: observer vs executor

The drift analysis runs as `northstar-dev-ModelMonitorExecution`, a service **execution**
identity that can pull the processing container and write reports, and only under
`monitoring/`, so a drift job can never overwrite the `raw/`, `features/` or `artifacts/`
data it judges. Watching is a different identity: `northstar-dev-ModelMonitor` is a
read-only **observer** (CloudWatch metrics and alarms, read-only `artifacts/`, no S3 write),
for the humans and automation that respond to these alerts. Neither role publishes custom
metrics; `monitoring/publish_metrics.py` does that from the operator's laptop after a
drift job, which also keeps alerting independent of the job's container.

## Apply and remove

```bash
cd monitoring/alerts
terraform init && terraform apply     # local state; terraform.tfstate is gitignored
terraform destroy                     # BEFORE scripts/teardown-lab6.sh
```

Destroy this stack before running `scripts/teardown-lab6.sh`: that script deletes metric
alarms only, and CloudWatch refuses to delete a metric alarm while a composite alarm
references it. `terraform destroy` removes the composites, alarms, topics and the
EventBridge rule in the right order.
