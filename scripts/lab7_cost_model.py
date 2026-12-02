"""Lab 7 cost model. Usage: python3 scripts/lab7_cost_model.py [out.csv]

Writes docs/lab7-cost-model.csv and prints every derived figure used in
docs/lab7-value-scorecard.md Section 2. Rates: AWS Price List API, 2026-12-02
(raw output in docs/lab7-pricing-output.txt).
"""
import csv, sys

OUT = sys.argv[1] if len(sys.argv) > 1 else "docs/lab7-cost-model.csv"
HRS = 730.0                  # hours per month
DAYS = HRS / 24              # 30.4167 days per month
CUST = 2_100_000             # active customers, scored daily
PRED = CUST * DAYS           # predictions per month

# Scale factor: case revenue / AOV -> transactions, vs the lab file
REV, ECOM = 3.2e9, 0.28
TXN_YR = REV * (1 - ECOM) / 87 + REV * ECOM / 112
LAB_ROWS, LAB_MONTHS = 163_255, 15        # raw rows, 2025-04-01..2026-06-30
TXN_15MO = TXN_YR * LAB_MONTHS / 12
SCALE = TXN_15MO / LAB_ROWS
SCALE_CUST = CUST / 9_999

ETL_DPUS = [588, 570, 570]                 # measured per pass (Labs 4, 5, 6)
ETL_MEAN = sum(ETL_DPUS) / 3
CRAWL_DPUS = 0.118944 * 3600               # Nov CE, one Lab 4 crawler run

rows = []
def row(item, cat, qty, unit, rate, source, assumption):
    cost = round(qty * rate, 2)
    rows.append([item, cat, ('%.4f' % qty).rstrip('0').rstrip('.'), unit, ('%.10f' % rate).rstrip('0').rstrip('.') or '0', '%.2f' % cost, source, assumption])
    return cost

T, I, D, B, H, P = ("Compute (training)", "Compute (inference)",
                    "Data pipeline, storage and transfer",
                    "Third-party APIs and services (Bedrock)",
                    "Human labor", "Platform and tooling")
PL = "AWS Price List API 2026-12-02"

# ---- Compute (training)
train_hrs_job = 155 * SCALE_CUST / 3600
c_train = row("churn_retraining_ml.m5.large", T, 4 * train_hrs_job, "instance-hr", 0.115, PL + " (USE1-Train:ml.m5.large)",
              f"4 training jobs/month (Nov 2026 took 4 pipeline runs to ship one model; failed and superseded runs bill); "
              f"longest measured job 155 s TrainingTime at 9,999 customers x {SCALE_CUST:.0f} (2.1M/9,999) = {train_hrs_job:.2f} hr/job; "
              f"on-demand rate used as an upper bound (managed spot billed 44-66 s of 140-155 s)")
row("llm_systems_training", T, 0, "instance-hr", 0.115, PL,
    "Track B and Track C use Bedrock foundation models with no fine-tuning; prompt and guardrail work is in Human labor")

# ---- Compute (inference)
c_endpoint = row("churn_realtime_endpoint_2x_ml.m5.large", I, 2 * HRS, "instance-hr", 0.115, PL + " (USE1-Host:ml.m5.large)",
                 "Lab 5 architecture, persistent 24x7; 2.1M/day / 1,440 min = 1,458 invocations/min vs Lab 5 target 1,000/instance/min -> champion at its autoscaling max of 2")
row("offer_service_endpoint_2x_ml.m5.large", I, 2 * HRS, "instance-hr", 0.115, PL + " (USE1-Host:ml.m5.large)",
    "Track B RAG app (retrieval + FAISS index in memory) hosted 24x7 on 2 instances for the 2-second real-time requirement; Lab 3 ran it locally")
agent_calls = 14_000 * 0.62 * DAYS      # routine contacts the agent attempts
row("agent_tool_lambda_requests", I, agent_calls * 5, "requests", 0.0000002, PL + " (AWSLambda Request)",
    f"Track C: 14,000 contacts/day x 62% routine = 8,680/day attempted by the agent; 5 tool calls each")
row("agent_tool_lambda_compute", I, agent_calls * 5 * 0.5, "GB-second", 0.0000166667, PL + " (Lambda-GB-Second Tier-1)",
    "512 MB x 1 s per tool call; Tier-1 rate: the API returns three tiers and only the description field tells them apart; ~0.66M GB-s/month is first-tier volume")

# ---- Data pipeline, storage and transfer (all Glue lives here, once)
etl_dpuh = ETL_MEAN * SCALE / 3600
crawl_dpuh = CRAWL_DPUS * SCALE / 3600
c_etl = row("glue_etl_daily_pass", D, etl_dpuh * DAYS, "DPU-hr", 0.44, PL + " (USE1-ETL-DPU-Hour)",
            f"measured {ETL_DPUS} DPU-s per pass (mean {ETL_MEAN:.0f}) x scale {SCALE:.1f} = {etl_dpuh:.2f} DPU-hr/day; daily full recompute; linear scaling is conservative (fixed Spark start-up)")
c_crawl = row("glue_crawler_daily", D, crawl_dpuh * DAYS, "DPU-hr", 0.44, PL + " (USE1-Crawler-DPU-Hour)",
              f"measured 0.118944 DPU-hr ({CRAWL_DPUS:.0f} DPU-s) for one crawler run (Nov CE) x scale {SCALE:.1f}, run daily")
row("feature_store_writes", D, PRED, "write RU", 0.00000125, PL + " (FeatureStore:WriteRequestUnits)",
    "1 write RU per customer per day (measured 9,999 WRU for 9,999 customers, Nov CE)")
c_fsr = row("feature_store_reads_churn", D, PRED, "read RU", 0.00000025, PL + " (FeatureStore:ReadRequestUnits)",
            "1 online read per churn prediction (record < 4 KB = 1 RU)")
row("feature_store_reads_offers", D, 210_000, "read RU", 0.00000025, PL + " (FeatureStore:ReadRequestUnits)",
    "1 profile read per Track B offer")
row("feature_store_online_storage", D, CUST * 2 / 1e6, "GB-month", 0.45, PL + " (FeatureStore:TimedAndPITRStorage)",
    "2.1M records x 2 KB (11 features + tier, risk score, label, event time)")
s3_gb = (TXN_YR * 2 * 83.5 + TXN_15MO * 24.5) / 1e9 + CUST * DAYS * 1e3 / 1e9 + CUST * 365 * 300 / 1e9
row("s3_standard_storage", D, s3_gb, "GB-month", 0.023, PL + " (TimedStorage-ByteHrs first 50 TB)",
    "raw 24-month retention at 83.5 B/txn (measured 13.0 MiB / 163,255 rows) + processed parquet 24.5 B/row + 30 days of data capture at 1 KB/record + 12 months of daily offline-store snapshots at 300 B/record")
row("s3_put_requests", D, 337 * SCALE * DAYS + 2 * 1440 * DAYS, "requests", 0.000005, PL + " (Requests-Tier1)",
    f"337 PUT/LIST per measured pipeline cycle (Nov CE) x scale {SCALE:.1f} x daily, plus data-capture files (2 instances x 1/min)")
row("s3_get_requests", D, 332 * SCALE * DAYS, "requests", 0.0000004, PL + " (Requests-Tier2)",
    f"332 GET per measured pipeline cycle (Nov CE) x scale {SCALE:.1f} x daily")
row("nat_gateway_hours", D, HRS, "hours", 0.045, PL + " (NatGateway-Hours)", "one NAT gateway for the private subnet, 24x7")
row("nat_gateway_data", D, 0.1809 * SCALE * DAYS, "GB", 0.045, PL + " (NatGateway-Bytes)",
    f"0.1809 GB per measured pipeline cycle (Nov CE NatGateway-Bytes) x scale {SCALE:.1f} x daily")

# ---- Bedrock (Claude Haiku 4.5 rate: pricing page, not the Price List)
HK = "Claude Haiku 4.5 list price $1.00/$5.00 per 1M tokens (Anthropic price table; Bedrock page tables would not render), read 2026-12-02"
OFFERS = 210_000
GEN_IN, GEN_OUT = 2350, 256
J_IN, J_OUT = 30951 / 4 - GEN_IN, 5060 / 4 - GEN_OUT
row("offer_generation_input_tokens", B, OFFERS * GEN_IN / 1e6, "1M tokens", 1.00, HK,
    "210,000 offers/month (top decile, one offer per contacted customer per month) x 2,350 input tokens (measured prompt: 5,464 template chars + ~2,600 retrieved + ~930 user prompt + profile, at 4 chars/token)")
row("offer_generation_output_tokens", B, OFFERS * GEN_OUT / 1e6, "1M tokens", 5.00, HK,
    "256 output tokens per offer (maxTokens cap in rag_offer_system.py; upper bound)")
row("offer_quality_judge_input_tokens", B, OFFERS * 0.10 * J_IN / 1e6, "1M tokens", 1.00, HK,
    f"10% of offers scored by an LLM judge; {J_IN:.0f} input tokens per judged offer = measured Lab 3 Haiku run (30,951 in / 4 cases, CE Oct) minus generation")
row("offer_quality_judge_output_tokens", B, OFFERS * 0.10 * J_OUT / 1e6, "1M tokens", 5.00, HK,
    f"{J_OUT:.0f} output tokens per judged offer (5,060 / 4 measured minus 256 generation)")
row("offer_query_embeddings", B, OFFERS * 40 / 1e6, "1M tokens", 0.02, PL + " (TitanEmbeddingV2-Text-input-tokens $0.00002/1K)",
    "one ~40-token retrieval query embedding per offer")
row("agent_input_tokens", B, agent_calls * 10_000 / 1e6, "1M tokens", 1.00, HK,
    "Track C (not deployed): 8,680 contacts/day x 4 model calls x 2,500 input tokens (prompt size of the measured offer prompt); no caching")
row("agent_output_tokens", B, agent_calls * 1_024 / 1e6, "1M tokens", 5.00, HK,
    "4 model calls x 256 output tokens per contact")

# ---- Human labor at $80/hr
for item, hrs, why in [
    ("labor_ml_engineer_churn_ops", 60, "retraining review, promotion approvals, Runbook A drift triage, weekly quality and fairness checks"),
    ("labor_data_engineer_pipeline", 60, "Glue and Feature Store upkeep, data-contract changes, failed-run reruns"),
    ("labor_llm_engineer_offer_and_agent", 120, "prompt and guardrail maintenance, evaluation runs and judge review for Track B and Track C"),
    ("labor_on_call_incident_response", 20, "Lab 6 Runbook A/B incidents and P1/P2 pages across three systems"),
    ("labor_privacy_fairness_review", 20, "CPO-office review of offer content (FCRA/ECOA) and quarterly fairness reports"),
    ("labor_data_science_experiments", 20, "local feature/model experiments: the training cost moved off the AWS bill by training locally (Lab 3)"),
]:
    row(item, H, hrs, "hours", 80.0, "course-stated labor rate $80/hr", why)

# ---- Platform and tooling
row("cloudwatch_metric_alarms", P, 30, "alarm-month", 0.10, PL + " (CW:AlarmMonitorUsage)", "Lab 6 set of 10 alarms x 3 systems")
row("cloudwatch_composite_alarms", P, 6, "alarm-month", 0.50, PL + " (CW:CompositeAlarmMonitorUsage)", "2 suppression composites x 3 systems")
row("cloudwatch_custom_metrics", P, 18, "metric-month", 0.30, PL + " (CW:MetricMonitorUsage, first-10,000 tier)",
    "6 NorthStar/ChurnModel-style metrics x 3 systems; the API also returns $0.02 (over-1M tier), which is not ours")
row("cloudwatch_api_requests", P, 100_000, "requests", 0.00001, PL + " (CW:Requests)", "metric publishing, dashboards and get-metric-statistics")
row("codebuild_minutes", P, 300, "build-minute", 0.01, PL + " (Build-Min:Linux:g1.medium)", "3 systems x 20 builds x 5 min (measured 17-23 build-min/month in Labs 3-4)")
row("kms_customer_keys", P, 3, "key-month", 1.00, PL + " (KMS-Keys)", "one customer-managed key per system")
row("drift_job_evidently", P, 52 / 12, "instance-hr", 0.115, PL + " (Processing:ml.m5.large)",
    "weekly Evidently run on a 100,000-row capture sample: 0.5 hr + 100% allowance for failed runs (failed jobs bill); ml.m5.large because t3.medium OOMs at scale")
row("mlflow_app_serverless", P, HRS, "hours", 0.0, "AWS: SageMaker MLflow App has no additional charge",
    "the MLflow Tracking Server alternative bills $0.60/hr = $438.00/month for the same job")

TOTAL = round(sum(float(r[5]) for r in rows), 2)

# ---- 2d scenario rows (category marks them; NOT part of TOTAL)
batch_hrs_day = CUST * 0.0092 / 3600 + 453 / 3600
S = "2d scenario (excluded from total)"
c_batch = row("2d_after_churn_batch_transform_ml.m5.large", S, batch_hrs_day * DAYS, "instance-hr", 0.115, PL + " (USE1-Tsform:ml.m5.large)",
              f"daily batch: 2.1M rows x 9.2 ms (upper p95 measured per request in Lab 6) = {CUST*0.0092/3600:.2f} hr + 453 s start-up (measured) = {batch_hrs_day:.2f} hr/day")
row("2d_before_churn_realtime_endpoint", S, 2 * HRS, "instance-hr", 0.115, PL + " (USE1-Host:ml.m5.large)", "same as churn_realtime_endpoint_2x_ml.m5.large")

with open(OUT, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["line_item", "category", "usage_quantity", "unit", "rate_usd", "monthly_cost_usd", "source", "assumption"])
    w.writerows(rows)

cat = {}
for r in rows:
    cat[r[1]] = round(cat.get(r[1], 0) + float(r[5]), 2)
print(f"TXN_YR={TXN_YR:,.0f} TXN_15MO={TXN_15MO:,.0f} SCALE={SCALE:.2f} SCALE_CUST={SCALE_CUST:.2f} PRED/mo={PRED:,.0f}")
print(f"etl DPU-hr/day={etl_dpuh:.3f} crawl DPU-hr/day={crawl_dpuh:.3f} train hr/job={train_hrs_job:.3f} batch hr/day={batch_hrs_day:.3f}")
for k, v in cat.items(): print(f"  {k:45s} {v:12,.2f}")
print("TOTAL", TOTAL, " AWS-only (excl labor, Bedrock)", round(TOTAL - cat[H] - cat[B], 2), " % budget", round(100 * TOTAL / 85000, 1))
k = PRED / 1000
pipe = 0.5 * (c_etl + c_crawl)
comp = dict(inference=c_endpoint / k, training=c_train / k, fs_reads=c_fsr / k, pipeline=pipe / k)
for n, v in comp.items(): print(f"  per1000 {n:10s} {v:.6f}")
print("  per1000 TOTAL", round(sum(comp.values()), 6), " after 2d:", round(sum(comp.values()) - comp['inference'] + c_batch / k, 6))
print(f"2d before {c_endpoint} after {c_batch} save {c_endpoint-c_batch:.2f} pct {100*(c_endpoint-c_batch)/c_endpoint:.1f}")
# sensitivity of pipeline per 1000
for lab, dps, sc in [("ref low 380 DPU-s, cust scale", 380, SCALE_CUST), ("ours mean", ETL_MEAN, SCALE), ("ours max 588", 588, SCALE), ("ref high 502, txn scale", 502, SCALE)]:
    e = dps * sc / 3600 * DAYS * 0.44; c = CRAWL_DPUS * sc / 3600 * DAYS * 0.44
    print(f"  sens {lab:32s} pipeline/1000={0.5*(e+c)/k:.6f} total/1000={(0.5*(e+c)+c_endpoint+c_train+c_fsr)/k:.6f}")
print("rows", len(rows))
