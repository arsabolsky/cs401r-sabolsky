variable "project" {
  description = "Project name, used as the first element of every resource name"
  type        = string
  default     = "northstar"
}

variable "environment" {
  description = "Deployment environment (dev, staging, prod)"
  type        = string
  default     = "dev"
}

variable "aws_region" {
  description = "AWS region for every alert resource"
  type        = string
  default     = "us-east-1"
}

variable "endpoint_name" {
  description = "SageMaker endpoint the churn alerts watch"
  type        = string
  default     = "northstar-churn-prod"
}

variable "variant_name" {
  description = "Production variant the latency, error and instance alerts watch (the one taking most traffic)"
  type        = string
  default     = "champion"
}

variable "offer_model_id" {
  description = "Bedrock model (inference profile) used by the Track B offer generator"
  type        = string
  default     = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
}

variable "alert_email" {
  description = "Optional email subscribed to every tier topic for testing; empty means no subscription"
  type        = string
  default     = ""
}
