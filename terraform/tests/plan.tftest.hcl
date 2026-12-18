# Plans the whole configuration against a simulated AWS: no account, no credentials, nothing is created.
#   terraform init -backend=false && terraform test

variables {
  api_base_url                        = "https://heliox.company.com"
  domain_name                         = "heliox.company.com"
  db_password                         = "CHANGE_ME_STRONG_PASSWORD_HERE"
  s3_bucket_name                      = "heliox-artifacts-prod-123456"
  acm_certificate_arn                 = "arn:aws:acm:us-east-1:123456789012:certificate/abcd1234-..."
  secret_key_ssm_arn                  = "arn:aws:ssm:us-east-1:123456789012:parameter/heliox/production/SECRET_KEY"
  admin_api_key_ssm_arn               = "arn:aws:ssm:us-east-1:123456789012:parameter/heliox/production/ADMIN_API_KEY"
  integrations_encryption_key_ssm_arn = "arn:aws:ssm:us-east-1:123456789012:parameter/heliox/production/INTEGRATIONS_ENCRYPTION_KEY"
}

mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b", "us-east-1c"] }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{}" }
  }
}

run "plan" {
  command = plan
}

run "redis_is_encrypted" {
  command = plan

  module {
    source = "./modules/redis"
  }
  variables {
    environment             = "test"
    vpc_id                  = "vpc-1"
    private_subnet_ids      = ["subnet-1", "subnet-2"]
    node_type               = "cache.t3.medium"
    num_cache_nodes         = 2
    allowed_security_groups = []
  }
  assert {
    condition = (
      aws_elasticache_replication_group.redis.transit_encryption_enabled &&
      tobool(aws_elasticache_replication_group.redis.at_rest_encryption_enabled) &&
      aws_elasticache_replication_group.redis.automatic_failover_enabled
    )
    error_message = "Redis must be encrypted, and fail over when it has more than one node"
  }
}
