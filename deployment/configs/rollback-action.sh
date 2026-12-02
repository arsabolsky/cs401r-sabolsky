#!/usr/bin/env bash
# Canary rollback: send all traffic back to the champion by setting the canary
# variant's weight to 0. Run when northstar-churn-rollback-canary-latency is in
# ALARM (see rollback-alarm.json), or on the release owner's call.
#
# Takes about 90 seconds. The endpoint reports Updating but keeps serving with
# no dropped requests. It does NOT stop the canary instance billing - only
# deleting the endpoint does (scripts/teardown-lab5.sh).
#
# Usage: bash deployment/configs/rollback-action.sh   (from the repo root)
set -euo pipefail

EP="${EP:-northstar-churn-prod}"
export AWS_REGION="${AWS_REGION:-us-east-1}"

aws sagemaker update-endpoint-weights-and-capacities \
  --endpoint-name "$EP" \
  --desired-weights-and-capacities VariantName=canary,DesiredWeight=0

echo "Rollback requested for $EP; waiting for InService..."
aws sagemaker wait endpoint-in-service --endpoint-name "$EP"
aws sagemaker describe-endpoint --endpoint-name "$EP" \
  --query 'ProductionVariants[].[VariantName,CurrentWeight]' --output text
