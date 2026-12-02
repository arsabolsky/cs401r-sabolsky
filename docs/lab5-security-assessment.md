# Lab 5 — Security and Privacy Assessment: NorthStar Churn Model

Scope: the churn prediction system as deployed in Lab 5 — raw transactions in S3, the Glue
pipeline, the SageMaker Feature Store, model training and the Model Registry
(`northstar-churn-models`), and the real-time endpoint `northstar-churn-prod` with data
capture to `s3://northstar-dev-data-<account-id>/datacapture/`. Everything runs in one AWS
account in `us-east-1`; the data bucket is versioned and encrypted with SSE-S3 (AES-256).

The least-privilege boundary referenced throughout is the three IAM roles from Lab 2:

| Role | Can | Cannot |
|---|---|---|
| `northstar-dev-MLEngineer` | SageMaker training, endpoints, register model packages in `northstar-churn-models`; read/write `artifacts/` and `features/`; write `datacapture/` (Lab 5) | write `raw/` or `processed/`; Athena, Glue catalog, DescribeFeatureGroup; **approve** a model package (no `UpdateModelPackage`) |
| `northstar-dev-DataEngineer` | Glue crawlers/jobs; read/write `raw/`, `processed/`, `features/`; Feature Store `PutRecord`; read `artifacts/glue/` | write anywhere in `artifacts/`; train or deploy models; pass any role |
| `northstar-dev-ModelMonitor` | CloudWatch metrics/alarms; describe processing jobs; read `artifacts/` | any S3 write; invoke endpoints; start jobs; change models |

---

## Task 3a — STRIDE threat model

| # | Threat | STRIDE category | Likelihood | Impact | Mitigation | AWS control |
|---|---|---|---|---|---|---|
| 1 | An attacker with a leaked access key calls `InvokeEndpoint` on `northstar-churn-prod` and harvests churn scores for arbitrary customers | Spoofing | M | H | The endpoint has no public URL; every call needs a SigV4-signed IAM identity. Allow `sagemaker:InvokeEndpoint` only to the scoring service's role, on this endpoint's ARN, and only through the VPC. | **IAM** identity policy scoped to `arn:aws:sagemaker:us-east-1:<acct>:endpoint/northstar-churn-prod`; **AWS PrivateLink** interface endpoint for `sagemaker.runtime` plus an `aws:SourceVpce` condition; **IAM Access Analyzer** to flag unused keys |
| 2 | A compromised Glue job (or a poisoned upstream file) overwrites the model artifact or a registered package, so the endpoint serves an attacker's model | Tampering | L | H | **Contained by the Lab 2 roles:** the Glue jobs run as `northstar-dev-DataEngineer`, which has no write access anywhere in `artifacts/` and no SageMaker model or endpoint permissions, so a compromised pipeline cannot reach the model. Model packages are immutable once registered, and the endpoint can only be built from an **Approved** version. | **IAM** role separation (DataEngineer vs MLEngineer); **SageMaker Model Registry** approval status; **S3 Versioning** on the data bucket to restore any overwritten object |
| 3 | Training-data poisoning: injected or altered rows in `raw/customers/` shift the model (e.g. hide a segment's churn) | Tampering | M | M | Producer-side quality gates in `transform.py` and the Lab 4 CI data tests reject nulls, duplicates and out-of-range values before training; the canary compares the new model against the champion on live traffic before promotion. | **AWS CodeBuild** `pre_build` data tests; **S3 Versioning** + **AWS CloudTrail S3 data events** on `raw/` to show who wrote what |
| 4 | A model version is approved, or traffic weights are changed, and nobody can later prove who did it | Repudiation | M | M | Approval is a separate step from registration (MLEngineer cannot approve), and the approver's role and the metrics reviewed go in `--approval-description`. Weight changes go through `rollback-action.sh`, not the console. | **AWS CloudTrail** management events for `UpdateModelPackage` and `UpdateEndpointWeightsAndCapacities`, delivered to a **CloudTrail trail** with **S3 Object Lock** — *see gap below: no trail exists yet* |
| 5 | Membership-inference or model-inversion queries: many crafted calls reveal whether a customer was in the training set, or reconstruct their spend profile | Information disclosure | L | H | Only the scoring service may invoke (threat 1); return the score, not feature contributions; watch for invocation spikes from one principal. | **IAM** invoke restriction; **Amazon CloudWatch** alarm on `Invocations` per variant, owned by `northstar-dev-ModelMonitor` (it can read metrics but cannot invoke or change the endpoint) |
| 6 | **Gap the roles do not close:** the human operator identity (`cs401r-lab`, AdministratorAccess) and any principal with `s3:GetObject` can read every customer's data in plaintext — `raw/`, `features/`, and the full input and score of every captured request in `datacapture/` — because SSE-S3 decrypts transparently for anyone allowed to read the object | Information disclosure | M | H | The three roles separate *workloads*, not *people*. Move the Restricted and Confidential prefixes to SSE-KMS with a customer-managed key whose key policy grants `kms:Decrypt` only to the roles that need each prefix; give humans a read-only operator role instead of AdministratorAccess; capture only a sample of requests. | **AWS KMS** customer-managed key + key policy (a second, independent gate); **IAM Identity Center** permission sets for humans; **S3 bucket policy** denying non-KMS uploads; `DataCaptureConfig.InitialSamplingPercentage` |
| 7 | A flood of invocations (malicious or a runaway client) exhausts the endpoint or runs up cost | Denial of service | M | M | Target-tracking auto-scaling adds capacity up to `MaxCapacity` 2, which also caps the cost blast radius; the rollback alarm catches latency degradation on the canary. A public-facing caller would go through a throttled front door. | **Application Auto Scaling** (max 2 instances); **Amazon API Gateway** usage plans/throttling or **AWS WAF** rate rules in front of any public caller; **AWS Budgets** alert |
| 8 | Privilege escalation through role passing: a principal that can start SageMaker jobs passes a more powerful role to them | Elevation of privilege | L | H | MLEngineer's only `iam:PassRole` is for **its own ARN**, and only when passed to `sagemaker.amazonaws.com`; DataEngineer and ModelMonitor have no `PassRole` at all, so neither can launch compute as another role. | **IAM** `iam:PassRole` scoped by resource ARN and the `iam:PassedToService` condition key; **IAM Access Analyzer** policy validation |

STRIDE coverage: Spoofing (1), Tampering (2, 3), Repudiation (4), Information disclosure (5, 6),
Denial of service (7), Elevation of privilege (8) — 8 threats across all 6 categories.
Threat 2 names the Lab 2 role that contains the blast radius; threat 6 names the gap the roles
do not close. Threat 4 has a second, operational gap: this account has no CloudTrail **trail**,
only the 90-day event history, so approvals older than 90 days could not be proven.

---

## Task 3b — Data classification

Tiers: **Restricted** (identifies a person or exposes them to harm if leaked) · **Confidential**
(customer-level behavioral data, pseudonymized) · **Internal** (business-sensitive, no customer
data) · **Public**.

Encryption rule: **SSE-KMS** wherever a leak would expose individual customers, because a
customer-managed KMS key adds a second access gate (the key policy) that is independent of S3
permissions, logs every `Decrypt` to CloudTrail, and can be disabled to make data unreadable at
once. **SSE-S3** where data is not customer-level, since it is free, transparent and adequate
when read access through IAM alone is an acceptable control.

| Asset | Where it lives | Tier | Encryption (and why) | IAM access policy | Share with a third-party vendor? |
|---|---|---|---|---|---|
| Customer PII (name, email, address, payment instrument) | Source systems; **not ingested** into this platform — only the synthetic `customer_id` arrives | Restricted | **SSE-KMS** (CSE for payment data) — direct identifiers; key-policy gate + decrypt audit trail; card data also falls under PCI DSS | No platform role has access; re-identification mapping stays in the CRM system of record | **No** |
| Transaction history | `raw/customers/` (CSV), `processed/customers/` (Parquet) | Confidential | **SSE-KMS** — one row per purchase per customer; linkable back to a person through `customer_id` | DataEngineer read/write; MLEngineer **no** access to `raw/` or `processed/`; humans via an operator role | **No**, except a processor under a DPA, with only aggregated or further-pseudonymized extracts |
| Behavioral clickstream | Not collected by this platform (excluded by minimization; see Task 4) | Confidential | **SSE-KMS** if ever ingested — page-level behavior is more revealing than purchases | Would mirror transaction history: DataEngineer only | **No** |
| Product catalog | Product categories in the data; catalog is a business system | Public | **SSE-S3** — published on the storefront, no customer data | Read for all three roles; write by the catalog owner | **Yes** |
| Model weights | `artifacts/` (model tarballs), Model Registry `northstar-churn-models` | Internal | **SSE-S3** — no rows of customer data, but the model is business IP and a membership-inference target (STRIDE 5) | MLEngineer read/write; ModelMonitor read-only; DataEngineer **no write**; approval by a human reviewer role only | **No** (IP) — a vendor auditing the model gets access in NorthStar's account, not a copy |
| Inference logs (data capture: full input vector + churn score per request; CloudWatch metrics) | `datacapture/` (`.jsonl`), CloudWatch | Confidential | **SSE-KMS** — every captured record is one customer's features plus a prediction about them | Endpoint writes as MLEngineer (write-only on `datacapture/*`); ModelMonitor reads metrics; deleted by lifecycle at 7 days (+1 day for old versions) | **No** |
| Feature Store records | Online store (DynamoDB-backed), offline store under `features/offline-store/` | Confidential | **SSE-KMS** — keyed by `customer_id`, 13 behavioral features + `churn_label` per customer; the offline store is an append-only history | DataEngineer writes (`PutRecord`, the Feature Group execution role); MLEngineer reads `features/`; the Lab 3 Athena query runs under a human identity | **No** |

Current state vs target: the bucket uses SSE-S3 for every prefix today. The Confidential rows
above are the remediation list; the Feature Store additionally accepts a `KmsKeyId` in its
`OnlineStoreSecurityConfig` and offline `S3StorageConfig`.

---

## Task 4 — Privacy impact assessment

### Personal data inventory

| Pipeline stage | Personal data processed | Notes |
|---|---|---|
| Ingestion — `raw/customers/` | `customer_id`, timestamps, order values, item counts, payment **method** (category), channel, store, product category | No names, emails or card numbers in the lab extract; in production the source export carries direct identifiers until ETL drops them |
| Processing — `processed/customers/` | Same rows, cleaned (trimmed IDs, imputed values, duplicates removed) | Still one row per purchase per person |
| Feature Store — online + offline | 13 behavioral features + `churn_label` per `customer_id` | The offline store keeps every version ever written |
| Training data | Feature snapshots in `features/customers/`, Athena result files, model training channels | Copies that outlive the source if not tracked |
| Inference | Data capture of every request (features in, churn score out); the scores sent to the retention/marketing team | A score is new personal data **about** the customer |

The synthetic `customer_id` is **pseudonymized, not anonymized**: NorthStar's CRM can map it back
to a named person, so under GDPR (Recital 26) every stage above processes personal data.

### Lawful basis — legitimate interests (GDPR Art. 6(1)(f))

NorthStar relies on **legitimate interests**. The interest is real and specific: retaining
existing customers by offering them relevant retention offers before they lapse — ~22% of
customers churn in the 90-day outcome window, and the model's job is to find the ones still
saveable. The processing is necessary for that purpose: it uses only purchase behavior
NorthStar already holds from its own sales, and no less intrusive way identifies at-risk
customers early enough to act. The balancing test favors NorthStar because customers of a
retailer reasonably expect it to analyze their own purchase history to tailor offers; the
model uses no special-category data, makes no decision with a legal or similarly significant
effect (it only decides who receives a discount offer, so Art. 22 does not apply), and its
output stays inside NorthStar. The safeguards that keep the balance: a documented Legitimate
Interests Assessment, notice in the privacy policy, and an easy **right to object** (Art. 21)
that removes the customer from scoring.

Why not the alternatives: **contractual necessity** fails because a sale completes without any
churn prediction; **consent** would have to be freely given and withdrawable at any time, so
each withdrawal would force retraining on a model built from everyone's history.

### Data minimization

Considered and deliberately excluded from training:
- **Direct identifiers** — names, emails, postal addresses, phone numbers: dropped at ingestion;
  the model needs a join key, not an identity.
- **Payment instrument details** — card numbers, billing addresses: only the payment *method*
  category is kept, and the model does not use even that.
- **Store and transaction IDs, payment method** — present in the data but not in
  `FEATURE_COLUMNS`; they add re-identification risk without predictive value at this grain.
- **Raw clickstream** — not collected; purchase aggregates already carry the recency and
  engagement signal.
- **Demographics** (age, gender, location) — excluded: they raise fairness and
  special-category concerns and are not needed to predict churn from behavior.
- **Post-T data** — the temporal split keeps outcome-window behavior out of the features.

What remains is 11 aggregate behavioral features, each computed per customer as of the cutoff.

### Right to erasure — deleting `customer_id = C00123456` (Art. 17, one month to respond)

**(a) Raw S3 data (`raw/customers/`, `processed/customers/`)** — rewrite every file that contains
the customer without their rows, then delete **every prior object version** that still contains
them; the bucket is versioned, so an overwrite or delete alone leaves the old version readable.
```bash
aws s3api list-object-versions --bucket northstar-dev-data-<acct> --prefix raw/customers/ \
  --query 'Versions[].[Key,VersionId]' --output text
aws s3api delete-object --bucket northstar-dev-data-<acct> --key <key> --version-id <id>
```
Re-run the transform job so `processed/` is rebuilt from the cleaned raw data, and purge
`processed/` versions the same way.

**(b) Feature Store — two different operations:**
- **Online store:** `aws sagemaker-featurestore-runtime delete-record --feature-group-name
  northstar-dev-customer-features --record-identifier-value-as-string C00123456
  --event-time <now> --deletion-mode HardDelete` removes the current record immediately.
- **Offline store:** it is an append-only history in S3. `DeleteRecord` only **appends** a row
  marked `is_deleted = true`; every earlier row for the customer stays in the Parquet files.
  True erasure means rewriting the affected partitions under
  `features/offline-store/.../data/` without the customer (e.g. an Athena CTAS or a Glue job),
  replacing the files, and purging the old object versions as in (a).

**(c) Model training data** — remove the customer from every training snapshot: the feature
Parquet in `features/customers/`, Athena query results under `artifacts/athena-results/`, and
any copies stored with MLflow runs. Record the request ID against the dataset version so every
future training run provably excludes them.

**(d) Inference logs** — find the customer's captured requests in `datacapture/` (match by the
request's identifier or feature vector), rewrite or delete those `.jsonl` files and their old
versions, and purge them from any downstream copy of the scores held by marketing. The 7-day
capture expiry (plus permanent deletion of old versions after 1 day, added in Lab 5) bounds how
long anything survives here even if missed.

**Hardest step: the trained model.** A model does not contain the customer's rows, so there is
nothing to delete — their influence is spread across thousands of tree splits and leaf values
learned from all customers together, and no operation removes one person's contribution from
the weights. The only true erasure is to **retrain without the customer** (after (a)–(c)) and
promote the new model through the same approval and canary process, then delete the old model
version and its artifacts. NorthStar handles this by batching erasure requests into the next
scheduled retrain, which must complete within the one-month response window, and by recording
in the request log which model version first excluded the customer. The offline Feature Store
is the second-hardest step for the same reason in a different form: its history is built to be
immutable, so erasure is a rewrite of history, not a delete command.
