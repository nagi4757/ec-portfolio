# Releasing an API image: the CI job builds it, a person approves it once, and
# the api-release workflow puts it on the serving Spot host. No pull request and
# no Terraform apply moves the image.
#
#   - Terraform owns every setting of the task and none of its image. The
#     template below (ecs_application.tf: ecs_api_container_definitions) is never
#     run: its tag names no image. A release registers the template with the
#     approved image alone set, in the family the service runs, and updates the
#     service. A release changes the image or the settings, never both: settings
#     that changed here are released first, with the image that already runs;
#   - the workflow holds the runtime lease from its first read to its last write,
#     checks the host end to end, and sets the previous revision again when the
#     new one is not healthy. It starts, stops and moves nothing else;
#   - it is armed like the others: ArmGate reads the control table's `mode` and
#     `maintenance`, and only `spot-active` in production releases anything.
#
# The definition is generated (scripts/runtime-asl-build.py, api_release).

locals {
  api_release_role_name           = "${local.name_prefix}-runtime-api-release"
  api_release_publish_role_name   = "${local.name_prefix}-github-api-publish"
  api_release_timeout_seconds     = 900
  api_release_smoke_document_arn  = "arn:${data.aws_partition.current.partition}:ssm:${local.aws_region}:${data.aws_caller_identity.current.account_id}:document/${local.name_prefix}-spot-smoke"
  api_release_execution_arn       = "arn:${data.aws_partition.current.partition}:states:${local.aws_region}:${data.aws_caller_identity.current.account_id}:execution:${local.api_release_name}:*"
  api_release_task_definition_arn = "arn:${data.aws_partition.current.partition}:ecs:${local.aws_region}:${data.aws_caller_identity.current.account_id}:task-definition/${local.ecs_api_family}:*"
}

resource "aws_iam_role" "runtime_api_release" {
  name        = local.api_release_role_name
  description = "Demo api-release: register an API revision and set it on the service"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Service = "states.amazonaws.com"
        }
        Action = "sts:AssumeRole"
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = data.aws_caller_identity.current.account_id
          }
          ArnEquals = {
            "aws:SourceArn" = local.api_release_arn
          }
        }
      }
    ]
  })

  tags = {
    Name = local.api_release_role_name
  }
}

# Exactly the calls of the definition (scripts/runtime-iam.test.py). No host, no
# database, no address, no mode: a release can only change which revision runs.
resource "aws_iam_role_policy" "runtime_api_release" {
  name = "api-release"
  role = aws_iam_role.runtime_api_release.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      local.runtime_describe, local.runtime_services, local.runtime_database_read, local.runtime_ssm_spot,
      {
        Sid      = "ReadReleaseState", Effect = "Allow"
        Action   = ["dynamodb:GetItem"]
        Resource = local.runtime_control_table_arn
        Condition = {
          "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["mode", "maintenance", "instance#*"] }
          Null                      = { "dynamodb:LeadingKeys" = "false" }
        }
      },
      {
        Sid      = "CheckReleaseFence", Effect = "Allow"
        Action   = ["dynamodb:ConditionCheckItem"]
        Resource = local.runtime_control_table_arn
        Condition = {
          "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["mode", "maintenance"] }
          Null                        = { "dynamodb:LeadingKeys" = "false" }
        }
      },
      {
        Sid      = "WriteReleaseRecords", Effect = "Allow"
        Action   = ["dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
        Resource = local.runtime_control_table_arn
        Condition = {
          "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["run#api-release#*", "lock#runtime", "ready#*", "instance#*"] }
          Null                      = { "dynamodb:LeadingKeys" = "false" }
        }
      },
      {
        Sid    = "FindImages", Effect = "Allow"
        Action = ["ecr:DescribeImages"], Resource = aws_ecr_repository.demo_api.arn
      },
      {
        Sid    = "RegisterApiRevision", Effect = "Allow"
        Action = ["ecs:RegisterTaskDefinition"], Resource = local.api_release_task_definition_arn
      },
      {
        Sid    = "SetApiRevision", Effect = "Allow"
        Action = ["ecs:UpdateService"], Resource = aws_ecs_service.api.id
        Condition = {
          ArnLike = { "ecs:task-definition" = local.api_release_task_definition_arn }
        }
      },
      {
        Sid    = "PassTaskRoles", Effect = "Allow"
        Action = ["iam:PassRole"], Resource = [aws_iam_role.ecs_task_execution.arn, local.api_task_role_arn]
        Condition = {
          StringEquals = { "iam:PassedToService" = "ecs-tasks.amazonaws.com" }
        }
      },
      {
        Sid    = "SendSpotSmoke", Effect = "Allow"
        Action = ["ssm:SendCommand"], Resource = local.api_release_smoke_document_arn
      },
      {
        Sid    = "ObserveSpotSmoke", Effect = "Allow"
        Action = ["ssm:GetCommandInvocation"], Resource = "*"
      },
      {
        Sid    = "RecordDesiredImage", Effect = "Allow"
        Action = ["ssm:GetParameter", "ssm:PutParameter"], Resource = aws_ssm_parameter.deploy_desired_image_sha.arn
      },
    ]
  })
}

# Beside aws_sfn_state_machine.runtime and not in it: that set is what the
# schedules, the signals and the parents start, and this one starts by itself.
# Logging, tracing and versions stay off for the same reasons.
resource "aws_sfn_state_machine" "api_release" {
  name     = local.api_release_name
  type     = "STANDARD"
  role_arn = aws_iam_role.runtime_api_release.arn

  definition = templatefile("${path.module}/state-machines/api-release.asl.json", {
    table_name                = local.runtime_control_table_name
    timeout_seconds           = local.api_release_timeout_seconds
    rehearsal_arming_max_ms   = local.runtime_rehearsal_arming_max_ms
    lease_ms                  = (local.api_release_timeout_seconds + local.runtime_lease_margin_seconds) * 1000
    write_window_ms           = local.api_release_timeout_seconds * 1000
    write_margin_ms           = 120000
    asg_name                  = local.ecs_spot_name
    db_instance_identifier    = aws_db_instance.demo.identifier
    od_instance_id            = aws_instance.demo.id
    od_eni_id                 = aws_instance.demo.primary_network_interface_id
    eip_allocation_id         = aws_eip.ec2_origin.allocation_id
    spot_instance_profile_arn = aws_iam_instance_profile.ecs_spot.arn
    od_instance_profile_arn   = aws_iam_instance_profile.ec2.arn
    ecs_cluster_arn           = aws_ecs_cluster.demo.arn
    ecs_service_name          = aws_ecs_service.api.name
    service_family            = local.ecs_api_family
    template_family           = local.ecs_api_template_family
    template_image_tag        = local.ecs_api_template_image_tag
    image_repository_name     = aws_ecr_repository.demo_api.name
    expected_image_repository = aws_ecr_repository.demo_api.repository_url
    desired_image_parameter   = aws_ssm_parameter.deploy_desired_image_sha.name
    spot_smoke_document_name  = "${local.name_prefix}-spot-smoke"
    cloudfront_domain         = aws_cloudfront_distribution.api.domain_name
  })

  tags = {
    Name = local.api_release_name
  }

  lifecycle {
    postcondition {
      condition     = self.arn == local.api_release_arn
      error_message = "The state machine ARN differs from the one its role trusts."
    }
  }

  depends_on = [
    aws_iam_role_policy.runtime_api_release,
    aws_ssm_document.spot_smoke,
  ]
}

# The build half of the CI job: a push to main may publish an image and read
# which one is live. It can start nothing. A pull request has another subject.
resource "aws_iam_role" "github_api_publish" {
  name                 = local.api_release_publish_role_name
  description          = "Publish API images from main; no release"
  max_session_duration = 3600

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "GitHubMainPublication"
        Effect = "Allow"
        Principal = {
          Federated = aws_iam_openid_connect_provider.github_actions.arn
        }
        Action = "sts:AssumeRoleWithWebIdentity"
        Condition = {
          StringEquals = {
            "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
            "token.actions.githubusercontent.com:sub" = "repo:nagi4757/ec-portfolio:ref:refs/heads/main"
          }
        }
      }
    ]
  })

  tags = {
    Name = local.api_release_publish_role_name
  }
}

resource "aws_iam_role_policy" "github_api_publish" {
  name = "api-image-publish"
  role = aws_iam_role.github_api_publish.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "GetEcrAuthorizationToken", Effect = "Allow"
        Action = ["ecr:GetAuthorizationToken"], Resource = "*"
      },
      {
        Sid    = "PublishImmutableApiImage", Effect = "Allow"
        Action = ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:CompleteLayerUpload", "ecr:DescribeImages", "ecr:InitiateLayerUpload", "ecr:PutImage", "ecr:UploadLayerPart"]
        # Tags are immutable in this repository: a published image never changes.
        Resource = aws_ecr_repository.demo_api.arn
      },
      {
        Sid    = "ReadLiveImage", Effect = "Allow"
        Action = ["ssm:GetParameter"], Resource = aws_ssm_parameter.deploy_desired_image_sha.arn
      },
    ]
  })
}

# The release half: the existing role of the approved demo-backend job may start
# this one workflow and read how its own executions end. The older grants of the
# role (github_actions_backend_deploy.tf) go when the older jobs do.
resource "aws_iam_role_policy" "github_backend_release" {
  name = "api-release"
  role = aws_iam_role.github_backend_deploy.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "StartApiRelease", Effect = "Allow"
        Action = ["states:StartExecution"], Resource = local.api_release_arn
      },
      {
        Sid    = "ReadApiRelease", Effect = "Allow"
        Action = ["states:DescribeExecution"], Resource = local.api_release_execution_arn
      },
    ]
  })
}
