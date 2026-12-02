# Lab 7 — NorthStar AI Platform: Metrics, Unit Economics and Business Value

Every number below is either measured (on this account in Labs 2–6, from the Lab 3 evidence,
or from the AWS Price List on 2026-12-02) or a stated assumption, and each is labeled as one or
the other. Where my numbers differ from the guide's reference implementation, mine are used.

**Model figures** come from the churn model in registry v3 (Lab 6), trained by the Lab 4
pipeline on 9,999 customers with a 6,999 / 3,000 split, seed 42. Lab 5's v1 and v2 produced the
same metrics:

| Quantity | Mine | Reference (guide) |
|---|---|---|
| AUC-ROC | 0.7875 | 0.7696 |
| Recency-only baseline AUC | 0.7208 | 0.7233 |
| AUC lift, 95% CI | +0.0667, [0.0478, 0.0869] | +0.0464, [0.0254, 0.0670] |
| Precision@10% | 0.7267 | 0.6833 |
| Recall@10% | 0.3303 (ceiling 0.4545) | 0.3106 |
| Inference p95 `ModelLatency` | 4,300–9,200 µs (ml.t2.medium, Lab 6) | ~4.1 ms |

**Case figures are used for business math only:**
- 2.1M active customers × 18% annual churn × $340 LTV = $128.5M.
- $3.2B revenue; average order value $87 in store and $112 online; online share 28%.

**Dataset figures are used for model math only:** a 22.0% positive rate over a 90-day label.

Wherever a calculation crosses from one set to the other, the bridging assumption is stated
on the spot.

---

## 1. Metric Pyramid

**Second system:** I chose Track B (offer generation). It was built and evaluated in Lab 3,
using Bedrock Claude Haiku 4.5 and Nova with FAISS retrieval over the policy documents. It was
never deployed as a live service.

**How the tables work:**
- Owners are roles from the NorthStar stakeholder table: CDO Maya Chen, VP Marketing David
  Park, VP Customer Experience Priya Nair, CFO Robert Hess, CPO Sarah Okafor, and VP Technology
  James Wu.
- "Current" values are measured unless marked otherwise.
- A link is **Validated** only if both of its metrics come from an existing pipeline, on the
  same population, over the same window.

### 1A. Churn prediction

#### Layer 1: Model / System

| # | Metric (current) | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| C1 | Recall@10% (0.3303; ceiling 0.4545) | Churners ranked in the top 10% by score ÷ all churners, on a labeled sample | CDO | Weekly on the labeled sample (Lab 6 SLO); also at every retrain | Below 0.25 for 2 consecutive weeks → freeze promotions; roll back or retrain (Lab 6 SLO 3) |
| C2 | AUC lift over the recency-only rule (+0.0667, CI [0.0478, 0.0869]) | Model AUC − AUC of ranking by days_since_last_purchase, with a 95% bootstrap CI | CDO | Every retrain (Lab 4 gate) | CI lower bound ≤ 0 → do not promote; the free recency rule is as good |
| C3 | p95 `ModelLatency` (4,300–9,200 µs) | CloudWatch p95 of `ModelLatency`, in µs | VP Technology | 1-minute, reviewed daily | > 200,000 µs for 3 min → P2 page; > 500,000 µs for 5 min → P1 page and Runbook B |
| C4 | Availability (0 errors in 3,000 test calls) | 1 − `Invocation5XXErrors` ÷ invocations | VP Technology | Per minute; budget reviewed monthly | More than half of the 450-request monthly error budget spent before day 15 → deployment freeze |
| C5 | Recall gap across loyalty tiers | Max − min Recall@10% across Bronze, Silver, Gold and Platinum | CPO | Weekly | > 10 pp twice in a quarter → freeze promotions; > 15 pp once → fairness runbook |

#### Layer 2: Model Output

| # | Metric (current) | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| C6 | Daily alert volume (1,119 captured scores ≥ 0.5 on the Lab 6 test day) | Count of captured scores ≥ 0.5 per day (`ChurnAlertVolume`) | VP Marketing | Daily | Down more than 30% vs. the 7-day average → P4; check the pipeline before the campaign sends |
| C7 | Top-decile cutoff score and feature drift (0 of 7 features drifted) | Score at the 90th percentile; Evidently PSI, KS and JSD per feature against the training baseline | CDO | Weekly drift job | `DriftDetected` ≥ 1 → Runbook A; hold the list if the cutoff moves by more than 0.10 |
| C8 | Top-decile hit rate (0.7267, against a 0.22 base) | Flagged customers who go silent within 90 days ÷ flagged customers | VP Marketing | Each weekly cohort, read at day 90 | Below 0.50 → shrink the contact list to the top 5% to protect offer spend; open a retraining ticket |

#### Layer 3: User Experience

| # | Metric (current) | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| C9 | Contact rate (not captured) | Flagged customers actually reached (delivered email or app push) ÷ flagged | VP Marketing | Weekly | Below 80% → fix contact data with the CRM team before judging the model |
| C10 | Offer acceptance among flagged customers (6% today, generic offer) | Offers redeemed within 30 days ÷ flagged customers contacted | VP Marketing | Weekly | Below 6% for 4 weeks → pause the offer type and test an alternative |
| C11 | Opt-out and complaint rate (not captured) | (Unsubscribes + complaints) ÷ contacted | CPO | Weekly | Above 0.5% → cut contact frequency; privacy review |

#### Layer 4: Business Outcome

| # | Metric (current) | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| C12 | 90-day retention lift (not measured) | Churn in the randomized holdout − churn among treated, over the same top-decile cohort and the same 90 days | CDO | Per cohort, read at day 90; quarterly roll-up | Lift ≥ 3 pp with CI excluding 0 → expand contact to the top 15%; lift ≤ 0 → stop the campaign and redesign the offer |
| C13 | Prevented churn revenue (not measured) | Incremental customers kept × $340 LTV − offer discount cost | CFO | Quarterly | Below platform cost + offer cost for 2 quarters → Hold / Decommission review |
| C14 | 12-month churn rate (18% case baseline) | Customers active at the start of a 12-month window with no purchase in it ÷ customers active at the start | CDO | Quarterly, rolling | Not at least 0.25 pp better than 18% after the first two 90-day cohorts → reset the target with the CFO |

#### Causal links

| Link | From → to | Label | Why / validating experiment |
|---|---|---|---|
| L1 | C1 Recall@10% → C8 top-decile hit rate | **Validated** | The Lab 4 pipeline's evaluation step computes both on the same 3,000 held-out customers and the same 90-day label |
| L2 | C3 / C4 latency and errors → C6 alert volume delivered | **Validated** | Both come from CloudWatch on the same endpoint over the same minutes (Lab 6 dashboard, window 1) |
| L3 | C8 flagged list → C10 offer acceptance | **Assumed** | No pipeline joins campaign sends or redemptions to the scored list. Experiment: an offer-ledger pilot that writes a unique promotion code per flagged customer and joins POS and e-commerce redemptions back for 4 weekly cohorts |
| L4 | C10 offer acceptance → C12 90-day retention | **Assumed** | The save rate has never been measured. Experiment: a randomized holdout of the top decile (Section 5, Experiment 1) |
| L5 | C12 retention lift → C13 / C14 revenue and annual churn | **Assumed** | Converting a 90-day lift into 12-month churn and $340 LTV assumes saved customers behave like average customers. Experiment: follow the holdout cohorts for 12 months and compare their spend with LTV |

### 1B. Offer generation (Track B)

#### Layer 1: Model / System

| # | Metric (current) | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| B1 | Faithfulness (Haiku 4.5: 0.458; guarded Nova Pro: 0.667; target 0.80) | RAGAS faithfulness mean, scored by an LLM judge on sampled offers | CDO | Every prompt or model change; weekly on a 10% judged sample | Below 0.80 → no prompt version is promoted; below 0.60 in production → fallback-only mode |
| B2 | Guardrail fallback rate (Haiku 4.5: 3 of 4 = 75%) | Offers replaced by the policy-bound template ÷ offers generated | VP Technology | Daily | Above 25% → redesign to structured offers before launch |
| B3 | p95 end-to-end offer latency (not measured in production) | p95 of request → offer returned | VP Technology | Per minute | Above 2 s for 5 min → serve the standard tier offer and page on-call |
| B4 | Cost per offer (modeled at $0.0036 for generation) and Bedrock throttles | Token cost ÷ offers; `InvocationThrottles` | CFO | Monthly (cost); 5-minute (throttles) | Cost above $0.01 per offer → prompt caching or a smaller model; throttles in 2 of 3 periods → P3 (Lab 6 alert) |

#### Layer 2: Model Output

| # | Metric (current) | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| B5 | Policy-verified offer share (not captured; 4 of 4 after fallback) | Offers whose every benefit claim maps to a retrieved policy chunk ÷ offers | CPO | Daily | Below 99% → block sending; review |
| B6 | High-LTV deep-discount share | Gold and Platinum customers offered ≥ 20% off ÷ Gold and Platinum customers offered anything | CFO | Weekly | Above 5% → tighten tier rules (case goal: protect margin on high-LTV customers) |
| B7 | Personalization coverage | Offers that reference the customer's tier or top category ÷ offers | VP Marketing | Weekly | Below 70% → fix retrieval or the profile |

#### Layer 3: User Experience

| # | Metric (current) | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| B8 | Offer redemption rate (6% generic baseline; target 12%) | Promotion codes redeemed within 30 days ÷ offers sent | VP Marketing | Weekly | Below the generic arm after 4 weeks → stop the personalized arm |
| B9 | Open and click-through rate | Opens (clicks) ÷ offers delivered | VP Marketing | Daily | Below the generic arm by 2 pp → creative review |
| B10 | Unhonorable-offer reports and complaints | Customer reports of a benefit that wasn't honored ÷ offers sent | VP Customer Experience | Weekly | Any confirmed case → P2 incident and fallback-only mode |

#### Layer 4: Business Outcome

| # | Metric (current) | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| B11 | Incremental revenue per offer sent | (90-day revenue of personalized arm − generic arm) ÷ offers | CFO | Quarterly, at the 90-day read | Below cost per offer (tokens + discount) → Redesign or Decommission |
| B12 | Offer margin | Gross margin of redeemed orders after discount, personalized vs. generic | CFO | Monthly | More than 1 pp worse than generic → limit discount depth |
| B13 | 90-day retention of recipients | Churn of personalized-offer recipients vs. generic-offer recipients | CDO | Quarterly | No difference → Track B's value is margin only; re-scope |

#### Causal links

| Link | From → to | Label | Why / validating experiment |
|---|---|---|---|
| M1 | B1 faithfulness → B5 policy-verified share | **Validated** (n = 4) | The Lab 3 evaluation harness writes both into `rag_eval.csv` for the same cases in the same run. The sample is tiny; scale it to 200 cases |
| M2 | B3 latency → offers delivered within 2 s | **Assumed** | There is no production telemetry. Experiment: a 1,000-request load test at peak concurrency against the deployed service |
| M3 | B5 / B7 personalized, verified offer → B8 redemption | **Assumed** | The 6% → 12% target has no evidence behind it. Experiment: A/B test of personalized vs. generic 20% offers (Section 5, Experiment 2) |
| M4 | B8 redemption → B11 / B13 incremental revenue and retention | **Assumed** | Redeemers may be customers who would have bought anyway. Experiment: a third, no-offer arm in the same A/B test, read at 90 days |

---

## 2. Unit Economics

**Usage sources** (Cost Explorer is enabled):
- October and November 2026 usage comes from Cost Explorer `UsageQuantity`. `UnblendedCost`
  is $0 on every line, so no dollar figure here comes from the bill.
- December (the Labs 5–6 re-runs on 2026-12-02) had not reached Cost Explorer yet. That usage
  comes from logged evidence: `describe-training-job` and the Glue run times in the lab outputs.
- The two sources cross-check exactly:
  - Glue: November ETL was 0.163333 DPU-hr = 588 DPU-s, which is the one Lab 4 pass
    (102 s + 192 s, × 2 DPU).
  - Training: November spot training was 0.0622 hr = 224 billable seconds, the sum of the four
    November jobs (49 + 66 + 48 + 61).

All raw output is in `docs/lab7-pricing-output.txt`.

**How Section 2 ties to the CSV:**
- Every monthly dollar figure below is a row in `docs/lab7-cost-model.csv`, or a sum or ratio
  of named rows. `scripts/lab7_cost_model.py` regenerates the file.
- The 38 rows in the six categories sum to the stated total.
- Two extra rows carry the 2d before/after comparison. They are tagged with the category
  `2d scenario (excluded from total)` so they never enter that sum.
- Check:
  `python3 -c "import csv;print(round(sum(float(r['monthly_cost_usd']) for r in csv.DictReader(open('docs/lab7-cost-model.csv')) if not r['category'].startswith('2d')),2))"`
  → `30547.19`.

**Conventions:** a month is 730 hours = 30.4167 days. Predictions per month =
2,100,000 × 30.4167 = **63,875,000**.

### 2a. Rate card (AWS Price List API, pulled 2026-12-02, us-east-1)

The pricing endpoint is selected with `--region us-east-1`; the priced region with the
`regionCode` filter. Four of the pulls, with the returned price dimension:

```
$ aws pricing get-products --service-code AmazonSageMaker --region us-east-1 \
    --filters 'Type=TERM_MATCH,Field=usagetype,Value=USE1-Host:ml.m5.large' \
              'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' --query 'PriceList' --output json
  usagetype=USE1-Host:ml.m5.large  unit=Hrs  USD=0.1150000000
  description="$0.115 per Hosting ml.m5.large hour in US East (N. Virginia)"

$ aws pricing get-products --service-code AWSGlue --region us-east-1 \
    --filters 'Type=TERM_MATCH,Field=usagetype,Value=USE1-ETL-DPU-Hour' \
              'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' --query 'PriceList' --output json
  usagetype=USE1-ETL-DPU-Hour  unit=DPU-Hour  USD=0.4400000000
  description="$0.44 per Data Processing Unit-Hour for AWS Glue ETL job"

$ aws pricing get-products --service-code AmazonSageMaker --region us-east-1 \
    --filters 'Type=TERM_MATCH,Field=usagetype,Value=USE1-FeatureStore:ReadRequestUnits' \
              'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' --query 'PriceList' --output json
  usagetype=USE1-FeatureStore:ReadRequestUnits  unit=ReadRequestUnits  USD=0.0000002500
  description="$0.25 per million SageMaker Feature Store read request units in US East (N. Virginia)"

$ aws pricing get-products --service-code AmazonSageMaker --region us-east-1 \
    --filters 'Type=TERM_MATCH,Field=usagetype,Value=USE1-Tsform:ml.m5.large' \
              'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' --query 'PriceList' --output json
  usagetype=USE1-Tsform:ml.m5.large  unit=Hrs  USD=0.1150000000
  description="$0.115 per BatchTransform Job ml.m5.large hour in US East (N. Virginia)"
```

The same command pattern (full output in `docs/lab7-pricing-output.txt`) returned:

| Resource (usagetype) | Rate | Description field |
|---|---|---|
| Hosting ml.t2.medium (`USE1-Host:ml.t2.medium`) | $0.056/hr | "$0.056 per Hosting ml.t2.medium hour in US East (N. Virginia)" |
| Training ml.m5.large (`USE1-Train:ml.m5.large`) | $0.115/hr | "$0.115 per Training ml.m5.large hour in US East (N. Virginia)" |
| Processing ml.t3.medium / ml.m5.large | $0.05 / $0.115 per hr | "$0.05 per Processing ml.t3.medium hour ..." / "$0.115 per Processing ml.m5.large hour ..." |
| Serverless Inference 2 GB (`USE1-ServerlessInf:Mem-2GB`) | $0.00004/s | "$0.00004 per sec for Serverless Inference Mem-2GB in US East (N. Virginia)" |
| Glue crawler / Glue Flex | $0.44 / $0.29 per DPU-hr | "$0.44 per Data Processing Unit-Hour for AWS Glue crawler" / "$0.29 ... Glue Flex ETL job" |
| Feature Store writes / online storage | $1.25 per M RU / $0.45 per GB-mo | "$1.25 per million SageMaker Feature Store write request units ..." / "$0.45 per GB-Month of SageMaker Feature Store Storage ..." |
| S3 storage / PUT / GET | $0.023 per GB-mo / $0.005 per 1K / $0.0004 per 1K | "$0.023 per GB - first 50 TB / month of storage used" / "$0.005 per 1,000 PUT, COPY, POST, or LIST requests" / "$0.004 per 10,000 GET and all other requests" |
| NAT gateway hours / data | $0.045 per hr / $0.045 per GB | "$0.045 per NAT Gateway Hour" / "$0.045 per GB Data Processed by NAT Gateways" |
| CloudWatch alarm / composite alarm / API | $0.10 / $0.50 per alarm-month / $0.01 per 1K | "$0.10 per alarm metric month (standard resolution) ..." / "$0.50 per composite alarm month ..." / "$0.01 per 1,000 requests" |
| CloudWatch custom metric (`CW:MetricMonitorUsage`) | **$0.30** per metric-month | API returned 4 tiers. Ours is "$0.30 per metric-month for the first 10,000 metrics"; **not** "$0.02 per metric-month for over 1,000,000 metrics" |
| Lambda compute / requests | $0.0000166667 per GB-s / $0.20 per M | 3 tiers returned; "... Total Compute ... Tier-1" is ours |
| CodeBuild general1.medium | $0.01/min | "AWS CodeBuild - Build minutes on build.general1.medium" (the description has no price; the 0.01 is from `pricePerUnit`) |
| KMS key | $1 per key-month | "$1 per customer managed KMS key version in US East (N. Virginia)" |
| Titan Text Embeddings V2 | $0.00002 per 1K tokens | "$0.00002 per 1K tokens for TitanEmbeddingsV2-Text-input-tokens in US East" |

**Bedrock exception, confirmed on this account.** Listing `usagetype` for `AmazonBedrock`
returns only `USE1-Claude3Haiku-input-tokens`. There is no Claude Haiku 4.5 entry and no Claude
output-token price, and Haiku 4.5 is billed through AWS Marketplace
(`USE1-MP:USE1_InputTokenCount-Units`). The Bedrock pricing page's tables would not render for
a programmatic read on 2026-12-02. So the Claude Haiku 4.5 rate used is **$1.00 / $5.00 per 1M
input / output tokens**, the Anthropic list price read 2026-12-02, stated as an **assumption**
for Bedrock. If Bedrock's `us.` cross-region profile charges a regional premium, every Bedrock
row scales linearly with it; a 10% premium would raise the Bedrock category by 10%.

### 2b. Cost per 1,000 predictions: churn model, 2.1M customers scored daily

| Component | CSV row(s) | Monthly cost | ÷ 63,875 thousand predictions |
|---|---|---|---|
| Inference: persistent real-time endpoint, as in Labs 5–6 | `churn_realtime_endpoint_2x_ml.m5.large`: 2 × 730 hr × $0.115 | $167.90 | **$0.002629** |
| Amortized training | `churn_retraining_ml.m5.large`: 4 jobs × 9.04 hr × $0.115 | $4.16 | **$0.000065** |
| Feature Store online reads, 1 per prediction | `feature_store_reads_churn`: 63,875,000 RU × $0.25/M | $15.97 | **$0.000250** |
| Data pipeline allocated to churn | 50% × (`glue_etl_daily_pass` $565.37 + `glue_crawler_daily` $420.29) | $492.83 | **$0.007716** |
| **Total** | | | **$0.011 per 1,000 predictions** ($0.010660) |

**Inference.** 2.1M requests a day ÷ 1,440 minutes = 1,458 invocations a minute. Lab 5's
scaling target is 1,000 per instance per minute, so the champion runs at its autoscaling
maximum of 2 × ml.m5.large around the clock.

**Training.** This component comes out near zero for two reasons:
- Training is small. The longest measured job was 155 s of `TrainingTime` on 9,999 customers.
  Scaled linearly by 210× (2.1M ÷ 9,999), that is 9.04 instance-hours per job. Four jobs a
  month is an upper bound, because in November it took 4 pipeline runs to ship one model.
- It moved rather than disappeared. The model is retrained monthly, so one model's lifetime
  serves 63.875M predictions. And Lab 3's experiments ran locally, so their cost sits in
  `labor_data_science_experiments` ($1,600.00 a month), which no AWS bill shows. Charged to
  predictions, that labor alone would be $0.025 per 1,000, more than twice the AWS cost.

**Pipeline scale factor, derived from the case.**
- Transactions a year = $3.2B × 72% ÷ $87 + $3.2B × 28% ÷ $112 = 26,482,759 + 8,000,000 =
  **34,482,759**.
- The lab file `northstar-raw-sample.csv` holds **163,255** raw rows spanning **15 months**
  (2025-04-01 to 2026-06-30). Over the same 15 months NorthStar has 43,103,448 transactions.
- **Scale = 43,103,448 ÷ 163,255 = 264.0×.** Cross-check: the customer ratio is 210×.
- ETL: measured passes were 588, 570 and 570 DPU-s. 576 mean × 264.03 = 42.24 DPU-hr a day ×
  30.4167 × $0.44 = $565.37 a month.
- Crawler: 428 DPU-s per measured run × 264.03 = 31.40 DPU-hr a day, giving $420.29 a month.
- The customer feature group feeds two models, churn and offer generation (the Track C agent
  reads order systems instead), so churn is allocated 50%.
- Linear scaling of a job that is mostly Spark start-up overstates the cost. The case actually
  specifies **weekly** scoring, which would cut the pipeline line by 7×.

**Sensitivity to the noisy Glue input:**

| Glue assumption | Pipeline per 1,000 | Total per 1,000 |
|---|---|---|
| Reference low: 380 DPU-s, customer scale 210× | $0.0049 | $0.0079 |
| My mean: 576 DPU-s, 264× (used) | $0.0077 | $0.0107 |
| My max: 588 DPU-s, 264× | $0.0078 | $0.0108 |
| Reference high: 502 DPU-s, 264× | $0.0071 | $0.0101 |

My three passes vary by only 3% (570–588) because they ran on fixed 2-worker jobs; the
reference saw a 32% spread. Across every case above, the answer stays between $0.008 and $0.011
per 1,000, and the pipeline is the largest component. The conclusion is not sensitive to the
noisy input. What it *is* sensitive to is the cadence assumption: daily versus weekly.

### 2c. Total platform cost (all three systems), monthly

| Category | Monthly cost ($) | Stated assumption |
|---|---|---|
| Compute (training) | 4.16 | Churn only: 4 × 9.04 hr ml.m5.large at the on-demand rate (upper bound; spot billed 44–66 of 140–155 s). Track B and C use foundation models with no fine-tuning ($0.00 row) |
| Compute (inference) | 347.06 | Churn endpoint 2 × ml.m5.large 24×7 ($167.90). Track B offer service 2 × ml.m5.large 24×7 for the 2-second requirement ($167.90). Track C agent tools on Lambda: 8,680 routine contacts a day × 5 calls × 512 MB-s ($11.26) |
| Data pipeline, storage and transfer | 1,203.58 | **All Glue is here, once:** ETL $565.37 and crawler $420.29, both at 264× daily. Feature Store writes $79.84, reads $16.02, storage $1.89. S3 storage (300.6 GB) $6.91 and requests $15.04. NAT hours $32.85 and data $65.37 (Nov measured 0.1809 GB per cycle × 264 × daily) |
| Third-party APIs and services (Bedrock) | 4,973.49 | Haiku 4.5 at $1/$5 per 1M tokens (pricing assumption above, read 2026-12-02). Track B: 210,000 offers × (2,350 in + 256 out), plus a 10% LLM-judge sample at the measured Lab 3 judge size, plus Titan query embeddings = $981.55. Track C (not built): 8,680 contacts a day × 4 calls × (2,500 in + 256 out) = $3,991.94 |
| Human labor (estimate at $80/hr) | 24,000.00 | 300 hr a month: ML engineer for churn operations 60, data engineer 60, LLM engineer for Track B and C 120, on-call 20, privacy and fairness review 20, data-science experiments 20 |
| Platform and tooling | 18.90 | 30 alarms, 6 composites, 18 custom metrics at the $0.30 tier, 100K CloudWatch API calls, 300 CodeBuild minutes, 3 KMS keys, a weekly Evidently drift job (ml.m5.large, with a 100% allowance for failed runs), and MLflow App at $0.00 |
| **Total** | **30,547.19** | **35.9% of the $85,000/month budget** (sum of the six categories in `lab7-cost-model.csv`) |

**This is a finding, not an error.** The AWS infrastructure (training, inference, pipeline and
tooling) is **$1,573.70 a month, 1.9% of the budget**. Bedrock is 5.9%, and 80% of that is the
Track C agent, which hasn't been built yet. Labor is **78.6% of total cost**.

So the decisions that move NorthStar's AI spend are not instance types:
- **Staffing** for the LLM systems.
- **Token design for the agent:** prompt length, caching, and model choice. Its $3,991.94 is
  more than double all of the AWS infrastructure.
- **Architecture items that bill by the hour.** One MLflow Tracking Server would cost $438.00
  a month (see the `mlflow_app_serverless` row), 23 times the whole tooling category.

The bigger implication is on the value side. A platform that uses about a third of its budget is
judged against a $128.5M problem, so ROI turns on whether retention offers keep customers
(Section 3), not on what the platform costs. The unused two thirds of the budget is best spent
measuring that.

### 2d. One optimization: replace the 24×7 churn endpoint with a nightly SageMaker Batch Transform job

| | Arithmetic | Monthly cost |
|---|---|---|
| Before | `churn_realtime_endpoint_2x_ml.m5.large`: 2 × 730 hr × $0.115 | $167.90 |
| After | `2d_after_churn_batch_transform_ml.m5.large`: (2.1M rows × 9.2 ms + 453 s start-up) = 5.49 hr a day × 30.4167 days = 167.06 hr × $0.115 | $19.21 |
| Saving | $167.90 − $19.21 = **$148.69 a month (88.6%)** | |

**Basis for the "after" figure.** 9.2 ms per row is the *upper* end of the per-request p95
latency measured in Lab 6, so the estimate is conservative; batching rows amortizes the HTTP
overhead. 453 s is the measured endpoint start-up.

**Effect on unit and platform cost.** Cost per 1,000 predictions falls from $0.0107 to
$0.0083, a 22% cut. The platform total barely moves: $30,547.19 becomes $30,398.50, which is
0.5%. That is the honest scale of any AWS-only saving here (see 2c).

**Tradeoff I accept:** scores become up to 24 hours stale.
- A customer who just made a purchase, or just went quiet, isn't re-scored until the next
  nightly run.
- Track B can't ask for a fresh score in real time. It reads last night's score from the
  Feature Store.
- No canary traffic split exists for batch. A new version is shadow-scored on the full list
  and compared offline before it replaces the champion.
- A failed run means the campaign goes out on yesterday's list. Job failures therefore need
  the same EventBridge alert the Glue jobs have.

**Checked against my four Lab 6 SLOs:**

| Lab 6 SLO | Survives? | Why |
|---|---|---|
| Availability, 99.5% of requests succeed (450-request budget) | **No (invalidated)** | There are no requests. Replace it with "the scored list lands by 06:00 ET on 99% of days", with an error budget of 3 late days a year |
| Latency, p95 < 20 ms (`ModelLatency` ≤ 20,000 µs) | **No (invalidated)** | Per-request latency no longer exists, and the P1/P2 latency alerts and Lab 5 rollback alarm go away. Replace it with "the batch job finishes in under 6 hours". 5.49 hr nearly fills the window, so run it on 2 instances: half the time at the same instance-hours, the same $19.21 |
| Prediction quality, Recall@10% ≥ 0.25 weekly | **Yes** | Computed from scores and 90-day labels, whatever serves them. Batch Transform data capture keeps the drift plan running |
| Fairness, tier gap ≤ 10 pp | **Yes** | Same reason |

The case itself specifies weekly batch scoring, which this matches.

**Levers found but not taken:**
- Incremental crawls (crawl new folders only), which would cut most of the $420.29 crawler row.
- An S3 gateway endpoint, which removes the NAT data line of $65.37.
- Prompt caching for the agent.

---

## 3. Executive Value Scorecard

### NorthStar AI Platform — Q4 2026 Value Scorecard

#### Platform Summary

NorthStar loses about 18% of its 2.1M active customers every year, which costs about $128.5M in
lifetime value. The AI platform ranks every customer by their risk of going quiet in the next 90
days, so that the retention team can spend its offer budget on the 10% most likely to leave. A
second system writes a personalized retention offer for each of those customers. The platform
runs for about $30,500 a month, 36% of the $85,000 budget, and three quarters of that is staff
time.

#### Systems in Production

| System | Business Metric | Current Performance | vs. Target | Status |
|---|---|---|---|---|
| Churn Prediction | Customers kept per year (annual churn rate) | The ranking works. Of every 100 customers it flags, about 73 would go quiet within 90 days, which is 3.3 times the average. Its list contains about 1 in 3 of all customers who will leave. No retention campaign has yet run against its list, so no customers have been kept *yet* | Target: 18% → 14% (84,000 kept). Realistic in year one: 18% → 17.0–17.6% | **Action Required** (on the target, not the system) |
| Offer Generation | Offer redemption rate (6% today) | Not yet sent to customers. In a four-customer test, 3 of the 4 AI-written offers promised things NorthStar's policy does not support, and a safe standard offer replaced them | Target: 6% → 12%. Not yet measurable | **Action Required** |

#### Can We Hit the Stated Target?

**No, not in one year with this program design.** These are the numbers behind that answer.

1. **What 18% → 14% requires.** Four points of 2.1M customers = **84,000 customers kept** each
   year. Of the 378,000 customers who leave each year, that is 22%.

2. **How many leavers the list can reach.** The program contacts 210,000 customers, the riskiest
   10%. On our measured test data the system puts 33.0% of all future leavers in that group.
   - *Bridging assumption:* that share, measured over a 90-day window on a 10,000-customer
     sample, holds for the full 2.1M base over a year.
   - On that basis, 0.330 × 378,000 = **about 124,900 future leavers are on the contact list**.
     The other 85,000 contacted customers would have stayed anyway.

3. **What the offer would have to achieve.** 84,000 ÷ 124,900 = **67%**. Two of every three
   at-risk customers who get an offer would have to change their minds and stay. (Measured
   against everyone contacted, it is 40%.)

4. **Is that achievable? No.** The published benchmarks are well below it:
   - **NorthStar's own record:** today's generic offer is *redeemed* by 6% of recipients, and
     the offer system's target is 12% (NorthStar case overview). Redemption overstates
     customers kept, because some redeemers would have stayed anyway.
   - **Industry benchmark:** Chargebee's 2024 subscription benchmarks report an average
     e-commerce "save rate" of 17.4%, and 22.9% for apparel and beauty. That is the share of
     customers kept among those *actively trying to cancel* (Chargebee, "Navigating Retention:
     Chargebee Subscription Insights 2024", chargebee.com, read 2026-12-02). Those customers
     are easier to reach than a retail customer who quietly stops shopping, so this is an
     optimistic ceiling for NorthStar.
   - The required 67% is **3 to 11 times** these benchmarks.
   - Even if the system found every single customer about to leave and NorthStar contacted all
     378,000, an average-benchmark offer (17.4%) would keep 65,800. That is still short of
     84,000.

5. **What is achievable.**

   | Offer keeps this share of at-risk customers reached | Customers kept per year | Annual churn | Lifetime value kept (before discount cost) |
   |---|---|---|---|
   | 6% (today's redemption rate) | 7,500 | 17.6% | $2.5M |
   | 12% (the offer system's target) | 15,000 | 17.3% | $5.1M |
   | 17.4% (industry average, optimistic) | 21,700 | 17.0% | $7.4M |

   **Recommended restated year-one target:** 18% → 17.3%, about 15,000 customers kept, about
   $5.1M in lifetime value. Count it only as measured against a comparison group that receives
   no offer.

6. **What would have to change to get closer to 14%.**
   - **Better offers are the biggest lever.** Every point of offer effectiveness is worth about
     1,250 customers a year.
   - **The ranking has a hard ceiling.** With only 10% of customers contactable, even a perfect
     ranking could reach at most 45% of leavers, versus 33% today. That improvement alone would
     cut the offer success needed from 67% to 49%, still far above any benchmark.
   - **Contacting more customers** helps only if offers stay cost-effective further down the
     list.
   - **Time.** 14% is realistic only as a multi-year goal that combines offers with service and
     product changes, not as a one-year promise for one AI system.

**What this means for the investment.** Missing the target does not make the system a poor
investment:
- At 12%, the retention program keeps about $5.1M of lifetime value a year.
- Our measured comparison: a simple manual list of the customers who have gone longest without
  buying would reach 93% as many leavers as the system does. So the system's *own* added value
  is the extra ~8,400 at-risk customers it reaches, about **$0.34M a year at 12%**.
- The churn system costs about **$121,000 a year**, mostly staff time. It pays for itself about
  2.8 times over, or 1.4 times at today's 6%.

#### Attribution

- **Method: randomized holdout.** Each week, 2% of the 210,000-customer contact list (about
  4,200 customers) is chosen at random and receives no offer. Everyone else is contacted as
  normal.
- **Counterfactual.** The holdout group shows what happens to the same kind of high-risk
  customer, in the same week, under the same season and promotions, when NorthStar does
  nothing. Separately, a second comparison against the retention team's current manual list
  ("no purchase in 60+ days") shows what the system adds beyond that list.
- **Timing.** Each weekly group is judged 90 days after it was selected, because that is how
  long it takes to know whether a customer left. The first result arrives about 14 weeks after
  launch.
- **Confidence: Low today, Medium after two quarters.** Today the cost side is measured to the
  cent, and the system's ability to rank customers is measured with an error margin that rules
  out luck. But the one number the value depends on, the share of contacted customers an offer
  actually keeps, has never been observed. With about 4,200 customers held out per week, one
  quarter of results can detect a difference of about 1 percentage point. That is enough to
  confirm or rule out the 12% scenario.

#### Investment Recommendation

| System | Recommendation | Rationale |
|---|---|---|
| Churn Prediction | **Expand** | It works, costs little, and pays for itself even at today's offer performance. Expand it with two conditions. First, switch to nightly scoring instead of an always-on service, which cuts its computing cost 89% with no loss in list quality. Second, launch the holdout this quarter, and restate the year-one target to 17.3% |
| Offer Generation | **Redesign** | Free-form AI wording made unsupported promises in 3 of 4 test offers. Rebuild it to pick from pre-approved, policy-checked offer options and personalize only the wording. Then run a head-to-head test against the generic 20% offer before any wider rollout |

#### Open Questions

- **How many contacted customers does an offer keep?** This is the single number the business
  case depends on. It closes with the weekly holdout above, first result in about 14 weeks.
- **Is the personalized offer better than the generic 20% discount?** Run a split test with at
  least 1,500 customers per arm, read at 30 days for redemption and 90 days for retention.
- **Do we capture offers at all?** Nothing today records which customer received which offer,
  or whether they used it. A unique promotion code per offer, joined to store and online
  purchases, would close this in about 4–6 weeks of engineering.
- **Do saved customers stay saved?** The $340 lifetime value assumes saved customers behave like
  average ones. Follow the first holdout cohorts for 12 months to check.

---

## 4. Value Methodology Note

### Value Methodology Note: Churn Prediction

| Field | Value |
|---|---|
| 1. System name | NorthStar churn prediction (registry v3; scores every active customer for 90-day churn risk; top decile goes to the retention campaign) |
| 2. Business objective | Reduce 12-month churn among 2.1M active customers by directing retention offers to the customers most likely to go silent in the next 90 days. Restated year-one target: 18% → 17.3% (≈15,000 incremental customers kept); the original 18% → 14% is shown infeasible in Section 3 |
| 3. Value dimension | **Revenue** (retained lifetime value), with a secondary **efficiency** effect: offer budget is no longer spent on the customers who would have stayed |
| 4. Primary metric | 90-day incremental retention: churn rate of the randomized no-contact holdout − churn rate of contacted top-decile customers, per weekly cohort, with 95% CI. Churn means no purchase in the 90 days after the scoring date, the same definition as `churn_label` |
| 5. Guardrail metrics (≥ 2) | (a) Recall@10% on the weekly labeled sample ≥ 0.25 (Lab 6 SLO). (b) Recall gap across loyalty tiers ≤ 10 pp (fairness SLO). (c) Opt-out and complaint rate among contacted customers ≤ 0.5%. (d) Offer discount cost per incremental customer kept ≤ $340 × gross margin, so no customer is "saved" at a loss |
| 6. Attribution method | Randomized holdout: 2% of each week's top-decile list (≈4,200 customers) is randomly withheld from all retention contact, and the difference is measured at day 90. A secondary arm uses the retention team's manual "days since last purchase > 60" list, which isolates the model's contribution from the outreach's |
| 7. Counterfactual | Without the model, the retention team sends the same generic 20% discount to customers with no purchase in more than 60 days. Measured on our 9,999-customer dataset, that rule flags **19.9%** of customers (≈418,000 at NorthStar scale, twice the contact budget) and catches **43.1%** of 90-day churners, but only 47.6% of the people it contacts would actually leave. Cut down to the 10% budget it becomes a longest-since-purchase list, which catches **30.8%** of churners vs. the model's **33.0%**, i.e. the manual approach surfaces **≈93%** of the churners the model finds. Generic-offer redemption today is 6% |
| 8. Measurement window | Each weekly scoring cohort is observed for its **full 90 days** after the scoring date. Results are reported quarterly, and only for cohorts whose 90 days have elapsed. The first outcome reading is at day 97 (7 days of enrollment + 90). The annual target is judged on the 12-month churn of the full base, with the first full-year reading 12 months after launch |
| 9. Time to observe outcome | **90 days**, the label window: a customer has churned only after 90 days with no purchase. **Handling the gap:** for the first 97 days, only leading indicators are reported (contact rate, redemption, alert volume), labeled "leading — not an outcome". No retention figure is computed for any cohort younger than 90 days. The 30-day lookbacks such as `purchase_frequency_30d` are inputs, never outcome windows |
| 10. Confidence level | **Low today → Medium after two quarters of holdout readings.** Model ranking is measured with an interval excluding zero (lift CI [0.0478, 0.0869]). The value-driving save rate is unmeasured. Medium requires ≥ 2 quarterly holdout readings with a CI under ±1.5 pp. High requires a 12-month follow-up showing saved customers' spend matches the $340 LTV |
| 11. Known confounders | Seasonality (holiday Q4 spend lowers apparent churn); concurrent marketing and loyalty promotions reaching the holdout (contamination); store remodels and closures (Store Operations data); price changes; regression to the mean among top-risk customers (why a holdout, not a before/after comparison); drift in the score distribution between cohorts; the dataset vs. case base-rate gap (22.0% per 90 days vs. 18% per year) |
| 12. Financial conversion logic | Annual value = Σ over cohorts of (holdout churn − treated churn) × treated customers × $340 LTV − offer discount cost (redemptions × discount value) − allocated platform cost (≈$121,000 a year for churn, from `lab7-cost-model.csv`). Bridging assumption: a customer kept for 90 days realizes the case's average $340 LTV, which is checked by the 12-month follow-up in field 10 |
| 13. Metric owner and review cadence | Owner: Maya Chen, CDO (board reporting). VP Marketing David Park owns the campaign and holdout execution. CFO Robert Hess signs off the financial conversion. Review: weekly leading indicators (VP Marketing); quarterly outcome review (CDO + CFO) on cohorts with complete 90-day windows; annual target review against 12-month churn |

---

## 5. Measurement Reflection

**Weakest assumption 1: churn link L4, offer acceptance (C10) → 90-day retention lift (C12).**
- **Why it matters:** the entire ROI rests on this one unmeasured save rate. Section 3 shows the
  target needs 67%, while benchmarks say 6–23%.
- **Experiment:** take one weekly top-decile list and randomize 1,500 customers to no contact
  and 1,500 to the standard offer.
- **Metric:** 90-day churn per the `churn_label` definition.
- **Duration:** 1 week of enrollment + 90 days.
- **Power:** the measured top-decile churn is 73%. Detecting a 5-point drop (73% → 68%) at
  α = 0.05 and 80% power needs n = 7.84 × (0.73·0.27 + 0.68·0.32) ÷ 0.05² ≈ 1,301 per arm,
  so 1,500 per arm is enough.
- **Success criterion:** a lift of ≥ 8.8 points (a ≥ 12% save rate × 73%) with a CI that
  excludes 0. That supports the restated target. A lift below 5 points falsifies the 12%
  scenario.

**Weakest assumption 2: Track B link M3, personalized verified offer (B5/B7) → redemption rate
(B8).**
- **Why it matters:** the 6% → 12% target has no evidence behind it, and in Lab 3, 3 of 4
  free-form offers had to be replaced by a fallback template.
- **Experiment:** randomize top-decile contacted customers between the personalized offer and
  the generic 20% offer.
- **Metric:** promotion-code redemption within 30 days.
- **Power:** detecting 6% → 9% (half the target) needs n = 7.84 × (0.06·0.94 + 0.09·0.91) ÷
  0.03² ≈ 1,205 per arm, so use 1,500.
- **Duration:** a 30-day redemption window, plus 90 days for the retention secondary.
- **Success criterion:** personalized redemption ≥ 9% with a CI on the difference that excludes
  0, with no worse margin (B12) and zero confirmed unhonorable offers (B10).

**Least observed layer: User Experience.**
- **What's missing:** the platform records scores, latency, drift and alert volume, but nothing
  about what happens next. No record links a customer to the offer they received, whether it
  was delivered or opened, or whether it was redeemed. The POS schema has a `promotion_code`
  field, but nothing ties it to an offer.
- **Engineering to capture it:**
  - Write an offer ledger at send time (customer_id, offer_id, unique promotion code, model
    version, arm) to S3.
  - Add a Glue job that joins POS and Shopify `promotion_code` and the 4-hourly loyalty
    redemption sync to that ledger.
  - Publish C9–C11 and B8–B10 as CloudWatch metrics next to the Lab 6 dashboard.
- **Effort and timing:** about 4–6 weeks for one data engineer and one ML engineer. The first
  retention outcome joins 90 days after that.
