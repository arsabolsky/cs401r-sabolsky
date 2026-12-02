# Lab 6 — NorthStar Churn Model: Drift Plan, SLOs and Runbooks

System: the churn model served at `northstar-churn-prod` (variants `champion` and
`canary`, data capture on), fed by the Lab 2 Glue pipeline and Feature Store. Alerts are
defined in `monitoring/alerts/` (tiers P1–P4, escalation and suppression in
`monitoring/alerts/README.md`). All latency figures in CloudWatch are microseconds.

---

## Part 1 — Drift detection plan (Task 2)

### 1. Drift types most likely for NorthStar

**Data drift is the most likely and the most frequent.** Every feature is a behavioral
aggregate of recent purchases, so anything that changes how customers buy moves the
inputs even when the churn relationship is unchanged:
- **Holiday and promotional events.** November–December promotions inflate
  `purchase_frequency_30d`/`90d` and `total_spend_90d` for the whole base, and pull
  `days_since_last_purchase` down. The model was trained on features as of 2026-04-01, a
  quiet-season cutoff, so a Q4 scoring window will look shifted on exactly the features the
  model weights most.
- **Catalog refreshes.** NorthStar sells in 8 categories; adding or retiring a category
  changes `category_diversity_score` (distinct categories ÷ 8) without any change in
  customer loyalty.
- **Channel and economic shifts.** A push to online ordering moves `online_to_store_ratio`;
  an economic downturn lowers `avg_order_value` and basket size across all tiers.

**Concept drift is the second risk and the more damaging one.** The meaning of a feature
can change: a loyalty-program change (new Gold benefits, a points expiry) or a competitor
promotion can make a recent buyer churn anyway, so "recent purchase → retained" weakens.
It is slower and invisible to input checks, because the inputs can look normal while the
relationship to churn has moved.

**Model degradation** is the consequence of either, not an independent cause here: the
model is a static XGBoost artifact, so its performance decays only because data or concept
drift. It shows up last, as falling precision/recall once 90-day labels arrive.

### 2. Statistical tests per feature

**Baseline window:** the 6,999 customers in the model's training split
(`monitoring/baseline/baseline.csv`, the 11 endpoint features in `FEATURE_COLUMNS` order),
whose features describe behavior in the observation window 2025-04-01 → 2026-04-01.
**Comparison window:** the `champion` variant's data capture — it takes ~90% of traffic, so
it reaches the 500-record minimum first; the canary sees the same inputs and is analyzed
separately only when its model differs. Duplicate payloads (smoke tests) are dropped.
Run after every 500+ new captured predictions and at least daily.

These are exactly the entries in `DRIFT_PLAN` in `monitoring/evidently_drift.py`:

| Feature | Test | Threshold (drift when…) | Why this test |
|---|---|---|---|
| `days_since_last_purchase` | PSI | > 0.2 | Top feature for churn; PSI on binned values tracks the shape of the recency distribution, and 0.2 is the standard "significant shift" line |
| `purchase_frequency_90d` | PSI | > 0.2 | Discrete counts suit PSI's binning; first to move in a promotion |
| `total_spend_90d` | PSI | > 0.2 | Heavy right tail; PSI is robust to a few extreme spenders |
| `avg_order_value` | KS | p < 0.01 | Continuous; KS compares whole distributions. At ~2,700 records KS rejects at p < 0.05 for trivial shifts, so 0.01 |
| `customer_tenure_days` | KS | p < 0.01 | Continuous; a shift means a cohort change (e.g. a wave of new customers) |
| `category_diversity_score` | Jensen–Shannon | > 0.1 | Bounded (k/8), few distinct values; JSD is bounded 0–1 and stable on discrete-like data |
| `online_to_store_ratio` | Jensen–Shannon | > 0.1 | Bounded 0–1 and spiky at 0 and 1; same reasoning |

PSI and JSD are distances (drift when the value is **above** the threshold); KS is reported
as a **p-value** (drift when it is **below**). `drift_direction()` encodes that per test and
refuses unknown tests. Any drifted feature sets `DriftDetected = 1` → P3 alert.

### 3. Concept drift detection before labels exist

`churn_label` for a prediction made today exists only after its 90-day outcome window. Until
then we watch three proxies, fastest first:

1. **Prediction-score distribution shift (lag: same day).** PSI between the distribution of
   churn probabilities the endpoint returns (captured `endpointOutput`) and the score
   distribution on the training split. If inputs look stable but scores move, the model is
   reacting to something the per-feature tests do not see. Threshold PSI > 0.2, P3.
2. **Flag-rate shift (lag: same day).** `ChurnAlertVolume` vs its 7-day average (already
   alerted at −30%). A drop with stable inputs suggests the score-to-risk relationship moved.
3. **Early-silence rate among flagged customers (lag: 30 days).** Of customers scored
   ≥ 0.5, the share with no purchase in the first 30 days after scoring. It is a partial
   label available a third of the way through the outcome window; if it diverges from the
   rate the model predicts for that score band, the concept has drifted. Confirmed only by
   the full 90-day labels (weekly sample, SLO 3 below).

---

## Part 2 — SLOs for the churn prediction model (Task 4)

Volume assumption for the request-based budgets: ~3,000 scoring requests a day (one per
customer contact), **~90,000 requests per 30-day month** (43,200 minutes). Quality and
fairness are measured on a weekly labeled sample, 13 weeks per quarter.

| SLO | Target | SLI (good / total) | Error budget | Deployment freeze trigger |
|---|---|---|---|---|
| **Availability** | 99.5% | Successful predictions (non-5XX) / total requests | **0.5% = 450 failed requests per month** (≈ 216 minutes of full outage) | Freeze all non-fix deployments when month-to-date failed requests exceed **225 (50% of budget) before day 15**, or **450 at any time**; lift when the trailing-30-day rate is back under 0.5% |
| **Latency (p95)** | < 20 ms (`ModelLatency` ≤ 20000 µs) | Requests completing < 20 ms / total requests | **5% = 4,500 slow requests per month** | Freeze when month-to-date slow requests exceed **3,375 (75% of budget)**, because each deploy's cold start (~24,000 µs) spends budget; or immediately if p95 > 20000 µs for **3 consecutive days** |
| **Prediction quality** | Recall@10% ≥ 0.25 on the weekly sample | Weekly samples passing / total weekly samples | **1 failing week per quarter** (12 of 13 must pass, 92.3%) | Freeze model promotions (rollback and retraining only) after **2 consecutive failing weeks**, or a **2nd failing week in the same quarter** |
| **Fairness** | Recall@10% gap across loyalty tiers ≤ 10 pp | Weeks within the gap threshold / total weeks | **1 week over 10 pp per quarter** (92.3%) | Freeze model promotions and open Runbook D after **any single week with a gap > 15 pp**, or a **2nd week over 10 pp in the same quarter** |

Why the latency SLO (20 ms) is far below the latency alert (200 ms): the SLO is a promise
spent down over a month; the alert is the point to wake someone. Measured champion p95 is about
4–9 ms (4,300–9,200 µs on ml.t2.medium, 2026-12-02), so 20 ms keeps a ~2–5× margin yet is still breached by our own deploys — which is
why the error budget, not the alert, governs deployment freezes. The quality target is 0.25
(the Lab 4 promotion gate), not higher, because the top-10% budget caps recall near 0.45
and the shipped model measured 0.33; an SLO it fails at launch would be ignored. Weekly
quality and fairness samples use labels from predictions made 90 days earlier.

---

## Part 3 — Runbooks (Task 5)

## Runbook: Data drift on days_since_last_purchase (Scenario A)

### Detection
- **Alert:** `northstar-dev-p3-model-drift-detected` (routed by
  `northstar-dev-p3-model-drift-routed`, P3) fires when `NorthStar/ChurnModel DriftDetected`
  ≥ 1; this runbook applies when `drift_violations.json` lists
  `days_since_last_purchase` with **PSI > 0.2**.
- **Secondary signals:** `DriftCapturedRecords` ≥ 500 (the window is trustworthy;
  `underpowered_window: false`); PSI also elevated on `purchase_frequency_90d` or
  `total_spend_90d` (a broad behavior shift, e.g. a promotion); `ChurnAlertVolumeChangePct`
  moving sharply; no recent Glue failure (`northstar-dev-p3-glue-job-failed` quiet).

### Triage (< 5 minutes)
- Step 1: Open the latest report and confirm the violation is real:
  `aws s3 ls s3://northstar-dev-data-<acct>/monitoring/reports/ --recursive | tail -3`,
  then check `captured_records ≥ 500`, `underpowered_window: false`, and the PSI value.
- Step 2: Check whether it is expected: is a promotion, holiday or catalog change running
  (marketing calendar), or a retraining window (`northstar-dev-maint-retraining-window`
  state)? Check the pipeline ran clean: `aws glue get-job-runs --job-name
  northstar-dev-feature-engineer --query 'JobRuns[:3].[StartedOn,JobRunState]'`.

### Containment Options
- **Option A — Accept and watch (expected seasonal drift).** If a known promotion explains
  the shift and the score distribution (proxy 1) and `ChurnAlertVolumeChangePct` are within
  bounds, annotate the alert with the event, keep serving, and re-run the drift job after
  the event ends. Choose when the cause is known and temporary.
- **Option B — Graceful degradation to the recency rule.** If the shift is unexplained or
  the score distribution has also moved, stop letting the model drive retention targeting:
  the offer pipeline switches to the rule-based `churn_risk_score` (pure recency heuristic,
  always computable from the Feature Store) and caps daily offers at the 7-day average
  volume. The endpoint keeps serving so monitoring continues, but its scores are advisory
  until a retrained model passes the Lab 4 gates. Choose when the model cannot be trusted
  and a fix will take days.
- **Option C — Retrain.** Trigger the training pipeline on a refreshed feature snapshot
  (publish `RetrainingInProgress = 1` first so drift alerts are suppressed), approve only if
  it passes every gate, and roll it out through the Lab 5 canary.

### Escalation
- **Trigger for escalating beyond on-call:** drift persists on **two consecutive daily runs
  with no known cause**, or the 30-day early-silence proxy diverges by more than 5 pp from
  the predicted rate, or PSI > 0.5.
- **Who is paged:** the ML Platform Lead (owns retraining and the approval decision), and
  the Retention Marketing Lead is notified because targeting changes under Option B.
- **SLA for response:** 4 business hours (P3 escalation).

### Resolution Verification
- The next drift run over ≥ 500 records reports `days_since_last_purchase` PSI **≤ 0.2**
  and `violation_count` 0 in `drift_violations.json`.
- `northstar-dev-p3-model-drift-detected` returns to **OK** after the publisher posts
  `DriftDetected = 0`, and `ChurnAlertVolumeChangePct` is back above −30.

### Post-Incident Actions
- **Within 24 hours:** record the cause (event or unexplained) in the drift log; if a
  recurring calendar event caused it, add it to the retraining/suppression calendar; log the
  drift run to the MLflow `northstar-drift` experiment.
- **Postmortem required:** **yes** if Option B or C was used, or drift lasted more than
  7 days; **no** for an explained seasonal shift handled by Option A.

## Runbook: Inference latency spike (Scenario B)

### Detection
- **Alert:** `northstar-dev-p1-latency-p95-500ms` (P1) — champion p95 `ModelLatency`
  > **500000 µs (500 ms) for 5 consecutive minutes**. (The P2 200 ms alert is suppressed
  while this one fires, so the on-call is paged once.)
- **Secondary signals:** `Invocation5XXErrors` rising (`northstar-dev-p1-endpoint-5xx-errors`);
  `CPUUtilization` above 80 (per-core sum) or `MemoryUtilization` above 85%; `Invocations`
  per instance near the auto-scaling target of 1000; `OverheadLatency` high while
  `ModelLatency` is normal (points at the platform, not the model).

### Triage (< 5 minutes)
- Step 1: See which variant is slow and whether it is load:
  `aws cloudwatch get-metric-statistics --namespace AWS/SageMaker --metric-name ModelLatency
  --dimensions Name=EndpointName,Value=northstar-churn-prod Name=VariantName,Value=canary
  --start-time <15 min ago> --end-time <now> --period 60 --extended-statistics p95`
  (repeat for `champion`), and the same for `Invocations`.
- Step 2: Check for a recent change: `aws sagemaker describe-endpoint --endpoint-name
  northstar-churn-prod --query '[EndpointStatus,LastModifiedTime,ProductionVariants[].[VariantName,CurrentWeight,CurrentInstanceCount]]'`
  — a deploy in the last hour points at the new variant.

### Containment Options
- **Option A — Shift traffic off the slow variant.** If only the canary is slow, run
  `bash deployment/configs/rollback-action.sh` (canary → weight 0, ~90 s, no dropped
  requests). If the champion is slow and load is high, raise capacity:
  `aws sagemaker update-endpoint-weights-and-capacities --endpoint-name northstar-churn-prod
  --desired-weights-and-capacities VariantName=champion,DesiredInstanceCount=2`.
- **Option B — Graceful degradation to cached scores.** If the endpoint cannot recover
  quickly (e.g. instance failure during a capacity shortage), callers stop waiting on it:
  the scoring client's 300 ms timeout returns the customer's last nightly batch score, or
  the rule-based `churn_risk_score` for customers without one, marked as a fallback score.
  Retention offers continue at reduced precision instead of stalling customer contacts.

### Escalation
- **Trigger for escalating beyond on-call:** latency still above 500000 µs **15 minutes
  after containment**, or `Invocation5XXErrors` alarm also firing (customers failing, not
  just slow).
- **Who is paged:** the engineering manager (P1 escalation) and the AWS support case owner
  if the cause is the platform (`OverheadLatency`, instance health).
- **SLA for response:** acknowledge in 5 minutes; contained within 30 minutes.

### Resolution Verification
- `northstar-dev-p1-latency-p95-500ms` and `northstar-dev-p2-latency-p95-200ms` both return
  to **OK**, and champion p95 `ModelLatency` is back in its measured normal range (**4,000–10,000 µs** on ml.t2.medium)
  for 30 consecutive minutes.
- `Invocation5XXErrors` Sum is 0 over the same 30 minutes; if Option B was used, the
  fallback-score count returns to 0.

### Post-Incident Actions
- **Within 24 hours:** record minutes of degraded service against the latency SLO's error
  budget (and availability, if errors occurred) and check whether the freeze trigger was
  crossed; delete any extra instance added in containment once load is normal.
- **Postmortem required:** **yes** — every P1 incident gets a blameless postmortem within
  5 business days, covering the cause, the time to detect and contain, and the alert or
  capacity change that would have prevented it.
