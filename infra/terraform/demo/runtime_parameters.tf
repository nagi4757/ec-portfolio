locals {
  runtime_parameter_prefix   = "/ec-portfolio/demo/runtime"
  runtime_origin_bundle_name = "${local.runtime_parameter_prefix}/origin-bundle"

  # Built from the name, so the On-Demand role's policy that names the parameter
  # is known at plan time. The parameter's postcondition checks it against the
  # ARN AWS returns.
  runtime_origin_bundle_arn = "arn:${data.aws_partition.current.partition}:ssm:${local.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${local.runtime_origin_bundle_name}"

  # Phase 5C CORS contract. The two loopback origins are the Store and Admin Vite
  # dev servers; the two CloudFront origins are derived from the applied Phase 5A
  # distributions so a domain can never drift out of this allowlist. Reducing this
  # list to the CloudFront origins alone would break the Phase 5C contract. The
  # two custom domain origins come from the same map as the distributions'
  # aliases (domain.tf); the CloudFront origins stay so existing links keep
  # working.
  runtime_cors_allowed_origins = [
    "http://127.0.0.1:5174",
    "http://127.0.0.1:5173",
    "https://${aws_cloudfront_distribution.frontend["store"].domain_name}",
    "https://${aws_cloudfront_distribution.frontend["admin"].domain_name}",
    "https://${local.custom_domain_hostnames.store}",
    "https://${local.custom_domain_hostnames.admin}",
  ]
}

resource "aws_ssm_parameter" "runtime_db_host" {
  name            = "${local.runtime_parameter_prefix}/db-host"
  description     = "Private endpoint of the Demo MariaDB instance. Not a secret."
  type            = "String"
  tier            = "Standard"
  allowed_pattern = "^[A-Za-z0-9.-]{1,255}$"
  value           = aws_db_instance.demo.address

  tags = {
    Name = "${local.name_prefix}-runtime-db-host"
  }
}

resource "aws_ssm_parameter" "runtime_db_port" {
  name            = "${local.runtime_parameter_prefix}/db-port"
  description     = "TCP port of the Demo MariaDB instance. Not a secret."
  type            = "String"
  tier            = "Standard"
  allowed_pattern = "^[0-9]{1,5}$"
  value           = tostring(aws_db_instance.demo.port)

  tags = {
    Name = "${local.name_prefix}-runtime-db-port"
  }
}

resource "aws_ssm_parameter" "runtime_db_name" {
  name            = "${local.runtime_parameter_prefix}/db-name"
  description     = "Database name used by the Demo API runtime. Not a secret."
  type            = "String"
  tier            = "Standard"
  allowed_pattern = "^[A-Za-z0-9_]{1,64}$"
  value           = aws_db_instance.demo.db_name

  tags = {
    Name = "${local.name_prefix}-runtime-db-name"
  }
}

resource "aws_ssm_parameter" "runtime_db_username" {
  name            = "${local.runtime_parameter_prefix}/db-username"
  description     = "Database username used by the Demo API runtime. The password stays a SecureString."
  type            = "String"
  tier            = "Standard"
  allowed_pattern = "^[A-Za-z0-9_]{1,64}$"
  value           = aws_db_instance.demo.username

  tags = {
    Name = "${local.name_prefix}-runtime-db-username"
  }
}

resource "aws_ssm_parameter" "runtime_cors_allowed_origins" {
  name            = "${local.runtime_parameter_prefix}/cors-allowed-origins"
  description     = "Comma separated Phase 5C CORS allowlist for the Demo API runtime. Not a secret."
  type            = "String"
  tier            = "Standard"
  allowed_pattern = "^https?://[A-Za-z0-9.:-]+(,https?://[A-Za-z0-9.:-]+)*$"
  value           = join(",", local.runtime_cors_allowed_origins)

  tags = {
    Name = "${local.name_prefix}-runtime-cors-allowed-origins"
  }
}

# The approved runtime bundle, for the On-Demand standby (#187). A Spot host gets
# the same three values from its launch template; both come from the same
# resources, so the two hosts cannot be told different bundles.
# converge-origin-runtime.sh reads it at boot and accepts exactly this form.
resource "aws_ssm_parameter" "runtime_origin_bundle" {
  name            = local.runtime_origin_bundle_name
  description     = "Approved runtime bundle of the On-Demand origin: bucket, S3 version ID, SHA-256. Not a secret."
  type            = "String"
  tier            = "Standard"
  allowed_pattern = "^ec-portfolio-demo-runtime-artifacts-[0-9a-z]+ [A-Za-z0-9._-]+ [0-9a-f]{64}$"
  value = join(" ", [
    aws_s3_bucket.runtime_artifacts.bucket,
    aws_s3_object.spot_runtime_bundle.version_id,
    data.archive_file.spot_runtime_bundle.output_sha256,
  ])

  tags = {
    Name = "${local.name_prefix}-runtime-origin-bundle"
  }

  lifecycle {
    postcondition {
      condition     = self.arn == local.runtime_origin_bundle_arn
      error_message = "The parameter ARN differs from the one the On-Demand role's policy names."
    }
  }
}
