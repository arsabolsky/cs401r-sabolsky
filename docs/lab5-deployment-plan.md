# Lab 5 — Deployment Plan: NorthStar Churn Model

Endpoint `northstar-churn-prod` in us-east-1. Run every command from the repository root as
the operator identity, with `export AWS_PROFILE=northstar AWS_REGION=us-east-1`.

## 1. Deployment strategy and rationale

**Real-time endpoint with a canary.** NorthStar scores a customer at the moment of contact:
when the retention agent or the offer generator (Lab 3) handles a customer, it needs that
customer's churn probability now, from features as of today. That is a few thousand
on-demand calls a day, one customer at a time.
Nightly Batch Transform would score all ~10,000 customers whether contacted or not, and a
score could be up to a day stale at the moment of contact. A canary rather than a direct swap
lets the new model take 10% of real traffic beside the incumbent, so a regression reaches one
customer in ten and is reversed in about 90 seconds.

Variants: `champion` (incumbent, weight 9) and `canary` (new version, weight 1), both on
ml.m5.large (non-burstable, so it can auto-scale), with data capture on for Lab 6.

## 2. Pre-deployment checklist

1. The new version passes all gates in its `evaluation_metrics.json`: precision@10% ≥ 0.50,
   recall@10% ≥ 0.25, and a 95% CI on AUC lift over the recency baseline that excludes zero.
2. **The ML Platform Lead approves it** — a human reviewing those numbers, not the pipeline.
   The MLEngineer role that trains models cannot approve them (it has no
   `UpdateModelPackage`). For this release the ML Platform Lead (operator identity
   `cs401r-lab`) approved versions 1 and 2 on 2026-12-02 against: AUC 0.7875, precision@10%
   0.7267, recall@10% 0.3303, lift +0.0667, 95% CI [0.0478, 0.0869]. Record it in the registry:
   ```bash
   aws sagemaker update-model-package --model-package-arn \
     arn:aws:sagemaker:us-east-1:<account-id>:model-package/northstar-churn-models/<version> \
     --model-approval-status Approved --approval-description "<approver role>, <metrics reviewed>"
   ```
3. Quota: `aws service-quotas get-service-quota --service-code sagemaker --quota-code L-614B09FD --query Quota.Value`
   is at least 3 (two variants plus one scale-out).
4. MLEngineer can write `datacapture/*` (statement `S3DataCaptureWrite`), so capture works.
5. No endpoint named `northstar-churn-prod` already exists (`aws sagemaker list-endpoints`).

Deploy (about 7 minutes); the script refuses unapproved versions:
```bash
CHAMPION_VERSION=1 CANARY_VERSION=2 bash deployment/configs/deploy-canary.sh
```

## 3. Rollback criteria

**Trigger:** the canary's **p95 `ModelLatency` exceeds 200 ms — `200000` microseconds** (the
metric's unit) — for **3 consecutive 1-minute periods**. This is the CloudWatch alarm
`northstar-churn-rollback-canary-latency` defined in `deployment/configs/rollback-alarm.json`.
Healthy latency is about 4 ms, so 200 ms means the canary is failing.

**Who decides:** the on-call ML Engineer rolls back on ALARM without waiting for approval, and
the Release Owner may roll back at any time for any other reason (for example error responses
from the canary). Rollback sends all traffic to the champion in about 90 seconds with no
dropped requests:
```bash
bash deployment/configs/rollback-action.sh
```
Weight 0 does not stop the canary billing; cleanup (section 7) does.

## 4. Monitoring window

**Production:** 48 hours at 9:1 before promotion. **This lab:** 60 minutes, then a rollback to
prove the control works. During the window, watch the canary's `ModelLatency` p95 (the alarm),
`Invocation5XXErrors` per variant, invocations per variant (the split should stay near 9:1),
and that `.jsonl` files keep arriving in `datacapture/`. **Clean** means the alarm stayed in
OK, zero canary 5XX errors, and the observed split matched the weights.

**What the compression trades away.** Sixty minutes sees one slice of one weekday. A 48-hour
window also covers a full daily cycle (overnight lows and peak-hour load, where auto-scaling
and latency matter), a scale-in event after the 600-second cooldown, enough canary traffic to
compare score distributions between variants rather than only latency, and slow faults such as
memory growth. A real rollout would also watch downstream offer acceptance.

## 5. Stakeholder notifications

| Stage | ML Engineer (on call) | Release Owner | Retention / Marketing lead | Data Engineering lead | Customer Service manager |
|---|---|---|---|---|---|
| Deployment start | Runs it; gets alarm notifications | Start time, versions, approval record | Notice that 10% of scores come from a new model | Notice of the window (no action) | — |
| Promotion | Executes the weight change | Approves promotion; receives window summary | New model now scores all customers | — | — |
| Rollback | Executes rollback, posts the alarm state | Paged immediately; owns the decision record | Scores reverted; flag offers made from canary scores in the window | Asked to check input data if the cause is data-related | Told if any customer-facing offer may be affected |

## 6. Post-deployment review

Within two business days of promotion or rollback, the Release Owner chairs a 30-minute review
with the on-call ML Engineer, the ML Platform Lead and the Retention lead. The artifact is a
short review note committed next to `docs/lab5-deployment-output.txt`: what was deployed, the
observed split, the alarm history, any rollback and its cause, and follow-up actions with
owners.

## 7. Resource cleanup

After the window, delete in this order: scaling policies and scalable targets → rollback
alarms → endpoint → endpoint configs → SageMaker models. The script does all of it and then
checks the live API:
```bash
bash scripts/teardown-lab5.sh          # writes docs/lab5-teardown-output.txt
grep -c ' OK$' docs/lab5-teardown-output.txt   # expect 6
```
Cleanup is verified when that file reads OK on every line and
`aws sagemaker list-endpoints --query 'length(Endpoints)'` returns 0. The approved model
packages stay in the registry; they do not bill.
