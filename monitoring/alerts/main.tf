locals {
  p          = "${var.project}-${var.environment}"
  ns         = "NorthStar/ChurnModel"
  endpoint   = [{ name = "EndpointName", value = var.endpoint_name }]
  tier_names = ["p1", "p2", "p3", "p4"]
  tier_description = {
    p1 = "P1 critical: page on-call ML engineer AND the engineering manager immediately"
    p2 = "P2 high: page the on-call ML engineer"
    p3 = "P3 medium: post to the team Slack channel and open a ticket"
    p4 = "P4 low: open a ticket for the next working day"
  }
}

# ── Escalation targets: one SNS topic per tier ───────────────────────────────
# Each topic is where that tier's escalation integration subscribes (see
# README.md): PagerDuty high-urgency for P1, PagerDuty for P2, AWS Chatbot to
# Slack plus email-to-ticket for P3, email-to-ticket for P4.
resource "aws_sns_topic" "tier" {
  for_each     = toset(local.tier_names)
  name         = "${local.p}-alerts-${each.key}"
  display_name = upper(each.key)
}

resource "aws_sns_topic_subscription" "email" {
  for_each  = var.alert_email == "" ? toset([]) : toset(local.tier_names)
  topic_arn = aws_sns_topic.tier[each.key].arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# EventBridge must be allowed to publish the Glue failure event to the P3 topic.
resource "aws_sns_topic_policy" "p3_allow_events" {
  arn = aws_sns_topic.tier["p3"].arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "AllowEventBridgePublish"
      Effect    = "Allow"
      Principal = { Service = "events.amazonaws.com" }
      Action    = "sns:Publish"
      Resource  = aws_sns_topic.tier["p3"].arn
    }]
  })
}

# ── Application layer ────────────────────────────────────────────────────────
# ModelLatency is MICROSECONDS: 500 ms = 500000, 200 ms = 200000.
resource "aws_cloudwatch_metric_alarm" "latency_500ms" {
  alarm_name          = "${local.p}-p1-latency-p95-500ms"
  alarm_description   = "P1. Champion p95 ModelLatency above 500 ms (500000 us) for 5 consecutive minutes. Runbook B."
  namespace           = "AWS/SageMaker"
  metric_name         = "ModelLatency"
  dimensions          = { EndpointName = var.endpoint_name, VariantName = var.variant_name }
  extended_statistic  = "p95"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 5
  threshold           = 500000
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p1"].arn]
  ok_actions          = [aws_sns_topic.tier["p1"].arn]
}

# No actions of its own: it notifies through the composite below, which mutes
# it while the P1 latency alarm is already paging (alert-storm suppression).
resource "aws_cloudwatch_metric_alarm" "latency_200ms" {
  alarm_name          = "${local.p}-p2-latency-p95-200ms"
  alarm_description   = "P2. Champion p95 ModelLatency above 200 ms (200000 us) for 3 consecutive minutes. Task 1 application-layer threshold."
  namespace           = "AWS/SageMaker"
  metric_name         = "ModelLatency"
  dimensions          = { EndpointName = var.endpoint_name, VariantName = var.variant_name }
  extended_statistic  = "p95"
  period              = 60
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 200000
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_composite_alarm" "latency_200ms_routed" {
  alarm_name        = "${local.p}-p2-latency-p95-200ms-routed"
  alarm_description = "P2 routing for the 200 ms latency alarm. Suppressed while the P1 500 ms latency alarm is in ALARM, so one incident pages once."
  alarm_rule        = "ALARM(\"${aws_cloudwatch_metric_alarm.latency_200ms.alarm_name}\")"
  alarm_actions     = [aws_sns_topic.tier["p2"].arn]
  ok_actions        = [aws_sns_topic.tier["p2"].arn]
  actions_suppressor {
    alarm            = aws_cloudwatch_metric_alarm.latency_500ms.alarm_name
    extension_period = 300
    wait_period      = 60
  }
}

resource "aws_cloudwatch_metric_alarm" "endpoint_5xx" {
  alarm_name          = "${local.p}-p1-endpoint-5xx-errors"
  alarm_description   = "P1. More than 5 server errors per minute on the champion in 3 of 5 minutes: scores are failing for customers (availability SLO)."
  namespace           = "AWS/SageMaker"
  metric_name         = "Invocation5XXErrors"
  dimensions          = { EndpointName = var.endpoint_name, VariantName = var.variant_name }
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 3
  threshold           = 5
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p1"].arn]
  ok_actions          = [aws_sns_topic.tier["p1"].arn]
}

# ── Infrastructure layer ─────────────────────────────────────────────────────
# CPUUtilization is the SUM over vCPUs (0-200% on 2 vCPUs). 80 is the Task 1
# threshold read literally: 40% of the whole 2-vCPU machine, a conservative
# early warning. 3 x 5-minute periods so the junk first datapoint after
# InService (measured 1,101%) cannot trip it alone.
resource "aws_cloudwatch_metric_alarm" "cpu_high" {
  alarm_name          = "${local.p}-p3-endpoint-cpu-high"
  alarm_description   = "P3. Champion CPUUtilization (per-core sum, 0-200%) above 80 for 3 consecutive 5-minute periods."
  namespace           = "/aws/sagemaker/Endpoints"
  metric_name         = "CPUUtilization"
  dimensions          = { EndpointName = var.endpoint_name, VariantName = var.variant_name }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 80
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p3"].arn]
}

resource "aws_cloudwatch_metric_alarm" "memory_high" {
  alarm_name          = "${local.p}-p4-endpoint-memory-high"
  alarm_description   = "P4. Champion MemoryUtilization above 85% for 3 consecutive 5-minute periods: capacity planning, not an outage."
  namespace           = "/aws/sagemaker/Endpoints"
  metric_name         = "MemoryUtilization"
  dimensions          = { EndpointName = var.endpoint_name, VariantName = var.variant_name }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 85
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p4"].arn]
}

# ── Model layer ──────────────────────────────────────────────────────────────
# DriftDetected is published by monitoring/publish_metrics.py after each drift
# job. No actions here: it notifies through the composite, which is muted
# during a scheduled retraining window.
resource "aws_cloudwatch_metric_alarm" "drift" {
  alarm_name          = "${local.p}-p3-model-drift-detected"
  alarm_description   = "P3. The Evidently drift job flagged at least one feature (DriftDetected >= 1). Runbook A."
  namespace           = local.ns
  metric_name         = "DriftDetected"
  dimensions          = { EndpointName = var.endpoint_name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

# Retraining window marker: the training pipeline publishes
# RetrainingInProgress = 1 when it starts and 0 when it registers the model.
resource "aws_cloudwatch_metric_alarm" "retraining_window" {
  alarm_name          = "${local.p}-maint-retraining-window"
  alarm_description   = "Maintenance marker, not paged. In ALARM while a scheduled retraining runs; used only to suppress drift alerts."
  namespace           = local.ns
  metric_name         = "RetrainingInProgress"
  dimensions          = { EndpointName = var.endpoint_name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_composite_alarm" "drift_routed" {
  alarm_name        = "${local.p}-p3-model-drift-routed"
  alarm_description = "P3 routing for drift. Suppressed while the retraining window marker is in ALARM: retraining deliberately shifts the reference data and should not page."
  alarm_rule        = "ALARM(\"${aws_cloudwatch_metric_alarm.drift.alarm_name}\")"
  alarm_actions     = [aws_sns_topic.tier["p3"].arn]
  actions_suppressor {
    alarm            = aws_cloudwatch_metric_alarm.retraining_window.alarm_name
    extension_period = 3600
    wait_period      = 300
  }
}

# ── Business layer ───────────────────────────────────────────────────────────
resource "aws_cloudwatch_metric_alarm" "alert_volume_drop" {
  alarm_name          = "${local.p}-p4-churn-alert-volume-drop"
  alarm_description   = "P4. Customers flagged for retention today fell more than 30% below the 7-day average (ChurnAlertVolumeChangePct < -30)."
  namespace           = local.ns
  metric_name         = "ChurnAlertVolumeChangePct"
  dimensions          = { EndpointName = var.endpoint_name }
  statistic           = "Minimum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = -30
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p4"].arn]
}

# ── Pipeline layer ───────────────────────────────────────────────────────────
# Glue task metrics miss driver failures (a run that died on AccessDenied
# reported numFailedTasks = 0), so the alert is the job's own state-change event.
resource "aws_cloudwatch_event_rule" "glue_failed" {
  name        = "${local.p}-p3-glue-job-failed"
  description = "P3. Any NorthStar Glue job run ends FAILED, ERROR or TIMEOUT."
  event_pattern = jsonencode({
    source      = ["aws.glue"]
    detail-type = ["Glue Job State Change"]
    detail = {
      state   = ["FAILED", "ERROR", "TIMEOUT"]
      jobName = [{ prefix = "${local.p}-" }]
    }
  })
}

resource "aws_cloudwatch_event_target" "glue_failed_p3" {
  rule      = aws_cloudwatch_event_rule.glue_failed.name
  target_id = "p3-topic"
  arn       = aws_sns_topic.tier["p3"].arn
}

# ── Offer generation system (Track B, Bedrock) ───────────────────────────────
resource "aws_cloudwatch_metric_alarm" "offer_bedrock_throttles" {
  alarm_name          = "${local.p}-p3-offer-bedrock-throttles"
  alarm_description   = "P3. The offer generator's Bedrock model is throttling (InvocationThrottles > 0 in 2 of 3 five-minute periods): offers fall back to the policy template."
  namespace           = "AWS/Bedrock"
  metric_name         = "InvocationThrottles"
  dimensions          = { ModelId = var.offer_model_id }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p3"].arn]
}
