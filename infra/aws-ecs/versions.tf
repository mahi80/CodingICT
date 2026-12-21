terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  # State holds generated passwords: keep it in an encrypted, versioned S3 bucket of the same account.
  # terraform init -backend-config=backend.hcl   (backend.hcl is not committed; see README.md)
  backend "s3" {}
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      app         = "codingict"
      environment = var.environment
      managed_by  = "terraform"
    }
  }
}
