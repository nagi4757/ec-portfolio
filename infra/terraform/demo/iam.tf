resource "aws_iam_role" "ec2" {
  name        = "${local.name_prefix}-ec2"
  description = "Demo EC2 role for Systems Manager managed-instance access"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Service = "ec2.amazonaws.com"
        }
        Action = "sts:AssumeRole"
      }
    ]
  })

  tags = {
    Name = "${local.name_prefix}-ec2"
  }
}

resource "aws_iam_role_policy" "ec2_session_manager" {
  name = "session-manager-core"
  role = aws_iam_role.ec2.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "RegisterManagedInstance"
        Effect   = "Allow"
        Action   = "ssm:UpdateInstanceInformation"
        Resource = "*"
      },
      {
        Sid    = "OpenSessionManagerChannels"
        Effect = "Allow"
        Action = [
          "ssmmessages:CreateControlChannel",
          "ssmmessages:CreateDataChannel",
          "ssmmessages:OpenControlChannel",
          "ssmmessages:OpenDataChannel",
        ]
        Resource = "*"
      },
    ]
  })
}

resource "aws_iam_role_policy" "ec2_runtime_deployment" {
  name = "runtime-deployment-read"
  role = aws_iam_role.ec2.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "GetEcrAuthorizationToken"
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*"
      },
      {
        Sid    = "PullDemoApiImage"
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:GetDownloadUrlForLayer",
          "ecr:BatchGetImage",
        ]
        Resource = aws_ecr_repository.demo_api.arn
      },
      {
        Sid    = "ReadDemoApplicationSecrets"
        Effect = "Allow"
        Action = "ssm:GetParameter"
        # The PAY.JP secrets while payjp_demo_stage is not off (payjp.tf).
        Resource = concat([
          aws_ssm_parameter.db_master_password.arn,
          aws_ssm_parameter.auth_jwt_secret.arn,
        ], local.payjp_secret_arns)
      },
    ]
  })
}

resource "aws_iam_role_policy" "ec2_deployment_state" {
  name = "deployment-state"
  role = aws_iam_role.ec2.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadDeploymentState"
        Effect = "Allow"
        Action = "ssm:GetParameter"
        # deploy-api-from-ssm.sh reads the last known good image on the already
        # converged path to decide whether the rollback reference still has to
        # be reconciled, so it needs read access alongside the write below.
        Resource = [
          aws_ssm_parameter.runtime_db_host.arn,
          aws_ssm_parameter.runtime_db_port.arn,
          aws_ssm_parameter.runtime_db_name.arn,
          aws_ssm_parameter.runtime_db_username.arn,
          aws_ssm_parameter.runtime_cors_allowed_origins.arn,
          aws_ssm_parameter.deploy_desired_image_sha.arn,
          aws_ssm_parameter.deploy_last_known_good_image_sha.arn,
        ]
      },
      # The payment, cart and receipt settings of the API are the ones of the
      # revision the service runs, so a failover changes none of them.
      # DescribeTaskDefinition takes no resource; a revision holds no secret.
      {
        Sid      = "ReadApiServiceRevision"
        Effect   = "Allow"
        Action   = "ecs:DescribeServices"
        Resource = local.ecs_api_service_arn
      },
      {
        Sid      = "ReadApiSettings"
        Effect   = "Allow"
        Action   = "ecs:DescribeTaskDefinition"
        Resource = "*"
      },
      {
        Sid      = "RecordLastKnownGoodImage"
        Effect   = "Allow"
        Action   = "ssm:PutParameter"
        Resource = aws_ssm_parameter.deploy_last_known_good_image_sha.arn
      },
    ]
  })
}

# Phase 6B: the host backs up and restores its own certbot state.
#
# Scoped to the single fixed object rather than a prefix, so a compromised host
# can neither enumerate the bucket nor reach any other key. s3:ListBucket is
# deliberately absent: the object path is fixed, so nothing needs to discover
# it. s3:DeleteObject is absent too, which together with bucket versioning means
# the host can replace the archive but never destroy the history an operator
# would recover from.
resource "aws_iam_role_policy" "ec2_origin_tls_backup" {
  name = "origin-tls-backup"
  role = aws_iam_role.ec2.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadWriteOriginTlsArchive"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
        ]
        Resource = "${aws_s3_bucket.origin_tls.arn}/origin-tls/letsencrypt.tar.gz"
      },
    ]
  })
}

# Read-only: which runtime bundle is approved, and that one object by version
# (#187). As for the Spot role (iam_ecs_spot.tf), s3:GetObject and s3:ListBucket
# are absent: the host always names the version the parameter gives it.
resource "aws_iam_role_policy" "ec2_origin_runtime_bundle" {
  name = "origin-runtime-bundle-read"
  role = aws_iam_role.ec2.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadApprovedRuntimeBundle"
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = local.runtime_origin_bundle_arn
      },
      {
        Sid      = "ReadPinnedRuntimeBundleVersion"
        Effect   = "Allow"
        Action   = "s3:GetObjectVersion"
        Resource = "${aws_s3_bucket.runtime_artifacts.arn}/${local.spot_runtime_object_key}"
      },
    ]
  })
}

resource "aws_iam_role_policy" "ec2_origin_verification" {
  name = "origin-verification-read"
  role = aws_iam_role.ec2.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadOriginVerificationToken"
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = aws_ssm_parameter.origin_verify_token.arn
      },
    ]
  })
}

resource "aws_iam_role_policy" "ec2_acme_dns_route53" {
  name = "acme-dns-route53"
  role = aws_iam_role.ec2.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "DiscoverHostedZones"
        Effect   = "Allow"
        Action   = "route53:ListHostedZones"
        Resource = "*"
      },
      {
        Sid      = "PollDnsChange"
        Effect   = "Allow"
        Action   = "route53:GetChange"
        Resource = "arn:${data.aws_partition.current.partition}:route53:::change/*"
      },
      {
        Sid      = "ManageExactAcmeChallenge"
        Effect   = "Allow"
        Action   = "route53:ChangeResourceRecordSets"
        Resource = "arn:${data.aws_partition.current.partition}:route53:::hostedzone/${data.aws_route53_zone.demo_public.zone_id}"
        Condition = {
          "ForAllValues:StringEquals" = {
            "route53:ChangeResourceRecordSetsActions"               = ["UPSERT", "DELETE"]
            "route53:ChangeResourceRecordSetsNormalizedRecordNames" = [local.origin_acme_challenge_record]
            "route53:ChangeResourceRecordSetsRecordTypes"           = ["TXT"]
          }
        }
      },
    ]
  })
}

resource "aws_iam_instance_profile" "ec2" {
  name = "${local.name_prefix}-ec2"
  role = aws_iam_role.ec2.name

  tags = {
    Name = "${local.name_prefix}-ec2"
  }
}
