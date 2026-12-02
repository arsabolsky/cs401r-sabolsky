output "tier_topic_arns" {
  description = "SNS topic per severity tier (the escalation targets)"
  value       = { for k, t in aws_sns_topic.tier : k => t.arn }
}

output "alarm_names" {
  description = "Every CloudWatch alarm this stack creates (metric and composite)"
  value = concat(
    [for a in [aws_cloudwatch_metric_alarm.latency_500ms, aws_cloudwatch_metric_alarm.latency_200ms,
      aws_cloudwatch_metric_alarm.endpoint_5xx, aws_cloudwatch_metric_alarm.cpu_high,
      aws_cloudwatch_metric_alarm.memory_high, aws_cloudwatch_metric_alarm.drift,
      aws_cloudwatch_metric_alarm.retraining_window, aws_cloudwatch_metric_alarm.alert_volume_drop,
    aws_cloudwatch_metric_alarm.offer_bedrock_throttles] : a.alarm_name],
    [aws_cloudwatch_composite_alarm.latency_200ms_routed.alarm_name,
    aws_cloudwatch_composite_alarm.drift_routed.alarm_name]
  )
}
