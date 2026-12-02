# Lab 6 Task 3 - NorthStar alert architecture. Its own Terraform root with local
# state (terraform.tfstate is gitignored). Destroy it BEFORE scripts/teardown-lab6.sh:
# that script cannot delete composite alarms, and a metric alarm that a composite
# references cannot be deleted while the composite exists.
terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project     = var.project
      Environment = var.environment
      ManagedBy   = "terraform"
      Component   = "alerts"
    }
  }
}
