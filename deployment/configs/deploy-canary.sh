#!/usr/bin/env bash
# Deploy the NorthStar churn canary: two variants on one endpoint at 9:1
# (champion = the incumbent approved version, canary = the new approved
# version), data capture on, target-tracking auto-scaling on the champion, and
# the rollback alarm. Every resource is defined by a file in this directory.
#
# Usage (from the repo root, as your own AWS identity in us-east-1):
#   CHAMPION_VERSION=1 CANARY_VERSION=2 bash deployment/configs/deploy-canary.sh
#
# Both versions must be Approved in northstar-churn-models first.
# Reference timing: endpoint creation ~7 minutes.
set -euo pipefail

: "${CHAMPION_VERSION:?set CHAMPION_VERSION (model package version number)}"
: "${CANARY_VERSION:?set CANARY_VERSION (model package version number)}"
export AWS_REGION="${AWS_REGION:-us-east-1}"
CFG=deployment/configs
EP=northstar-churn-prod
GROUP=northstar-churn-models
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
ROLE_ARN=$(aws iam get-role --role-name northstar-dev-MLEngineer --query Role.Arn --output text)

pkg_arn () { echo "arn:aws:sagemaker:${AWS_REGION}:${ACCOUNT}:model-package/${GROUP}/$1"; }

for v in "$CHAMPION_VERSION" "$CANARY_VERSION"; do
  status=$(aws sagemaker describe-model-package --model-package-name "$(pkg_arn "$v")" \
             --query ModelApprovalStatus --output text)
  [ "$status" = "Approved" ] || { echo "version $v is $status, not Approved - stopping"; exit 1; }
done

echo "Creating models from the approved packages"
aws sagemaker create-model --model-name northstar-churn-champion \
  --execution-role-arn "$ROLE_ARN" \
  --primary-container ModelPackageName="$(pkg_arn "$CHAMPION_VERSION")" >/dev/null
aws sagemaker create-model --model-name northstar-churn-canary \
  --execution-role-arn "$ROLE_ARN" \
  --primary-container ModelPackageName="$(pkg_arn "$CANARY_VERSION")" >/dev/null

echo "Creating the canary endpoint config and endpoint $EP"
aws sagemaker create-endpoint-config --cli-input-json "file://$CFG/endpoint-config-canary.json" >/dev/null
aws sagemaker create-endpoint --endpoint-name "$EP" \
  --endpoint-config-name northstar-churn-canary-config >/dev/null
aws sagemaker wait endpoint-in-service --endpoint-name "$EP"

echo "Attaching auto-scaling and the rollback alarm"
aws application-autoscaling register-scalable-target --cli-input-json "file://$CFG/scalable-target.json"
aws application-autoscaling put-scaling-policy --cli-input-json "file://$CFG/scaling-policy.json" >/dev/null
aws cloudwatch put-metric-alarm --cli-input-json "file://$CFG/rollback-alarm.json"

aws sagemaker describe-endpoint --endpoint-name "$EP" \
  --query 'ProductionVariants[].[VariantName,CurrentWeight,CurrentInstanceCount]' --output text
