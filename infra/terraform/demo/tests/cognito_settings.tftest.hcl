# The stage of the API's Cognito settings that cognito_settings.tf names, applied
# against mock providers only: no AWS call, no credential, no state. The stage is a
# line of the source, so CI sets it to each value in turn and runs this file again.
#
#   terraform init -backend=false -input=false -lockfile=readonly
#   terraform test -filter=tests/cognito_settings.tftest.hcl
#
# Every value is a MOCK with the shape of a Demo user pool's settings.

# The provider validates the shape of ARNs, IDs and JSON documents, and a few
# postconditions compare ARNs; the mocks give those values a valid shape.
mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "000000000000" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::000000000000:role/MOCK" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:ap-northeast-1:000000000000:MOCK" }
  }
  mock_resource "aws_launch_template" {
    defaults = { id = "lt-0123456789abcdef0" }
  }
  mock_resource "aws_dynamodb_table" {
    defaults = { arn = "arn:aws:dynamodb:ap-northeast-1:000000000000:table/ec-portfolio-demo-runtime-control" }
  }
  mock_resource "aws_cloudfront_function" {
    defaults = { arn = "arn:aws:cloudfront::000000000000:function/MOCK" }
  }
  mock_resource "aws_autoscaling_group" {
    defaults = { arn = "arn:aws:autoscaling:ap-northeast-1:000000000000:autoScalingGroup:MOCK:autoScalingGroupName/MOCK" }
  }
}
mock_provider "aws" {
  alias = "us_east_1"
  mock_resource "aws_acm_certificate" {
    defaults = {
      arn                       = "arn:aws:acm:us-east-1:000000000000:certificate/MOCK"
      domain_validation_options = [{ domain_name = "MOCK.yoonec.dev", resource_record_name = "_MOCK.yoonec.dev.", resource_record_type = "CNAME", resource_record_value = "_MOCK.acm-validations.aws." }]
    }
  }
}
mock_provider "archive" {}

# The ARNs AWS would return; payjp.tf checks them against the ARNs it builds from the names.
override_resource {
  target = aws_ssm_parameter.payjp_secret_key
  values = { arn = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/payjp/secret-key" }
}

override_resource {
  target = aws_ssm_parameter.payjp_webhook_token
  values = { arn = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/payjp/webhook-token" }
}

# Postconditions compare these ARNs with the ones built from their names.
override_resource {
  target = aws_sfn_state_machine.api_release
  values = { arn = "arn:aws:states:ap-northeast-1:000000000000:stateMachine:ec-portfolio-demo-api-release" }
}

override_resource {
  target = aws_ssm_parameter.runtime_origin_bundle
  values = { arn = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/runtime/origin-bundle" }
}

override_resource {
  target = aws_iam_role.api_task
  values = { arn = "arn:aws:iam::000000000000:role/ec-portfolio-demo-api-task" }
}

override_resource {
  target = aws_dynamodb_table.cart
  values = { arn = "arn:aws:dynamodb:ap-northeast-1:000000000000:table/ec-portfolio-demo-cart" }
}

override_resource {
  target = aws_s3_bucket.receipts
  values = { arn = "arn:aws:s3:::ec-portfolio-demo-receipts-e404b47e" }
}

override_resource {
  target = aws_sfn_state_machine.runtime["day_open"]
  values = { arn = "arn:aws:states:ap-northeast-1:000000000000:stateMachine:ec-portfolio-demo-day-open" }
}

override_resource {
  target = aws_sfn_state_machine.runtime["ready_check"]
  values = { arn = "arn:aws:states:ap-northeast-1:000000000000:stateMachine:ec-portfolio-demo-ready-check" }
}

override_resource {
  target = aws_sfn_state_machine.runtime["day_close"]
  values = { arn = "arn:aws:states:ap-northeast-1:000000000000:stateMachine:ec-portfolio-demo-day-close" }
}

override_resource {
  target = aws_sfn_state_machine.runtime["origin_guard"]
  values = { arn = "arn:aws:states:ap-northeast-1:000000000000:stateMachine:ec-portfolio-demo-origin-guard" }
}

override_resource {
  target = aws_sfn_state_machine.runtime["od_standby"]
  values = { arn = "arn:aws:states:ap-northeast-1:000000000000:stateMachine:ec-portfolio-demo-od-standby" }
}

override_resource {
  target = aws_cloudwatch_event_rule.origin_guard_signals
  values = { arn = "arn:aws:events:ap-northeast-1:000000000000:rule/ec-portfolio-demo-origin-guard-signals" }
}

# The pool's values as AWS would return them.
override_resource {
  target = aws_cognito_user_pool.demo
  values = {
    id       = "ap-northeast-1_MOCK0000"
    endpoint = "cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_MOCK0000"
  }
}

override_resource {
  target = aws_cognito_user_pool_client.app["store"]
  values = { id = "mockstoreclient0000000000a" }
}

override_resource {
  target = aws_cognito_user_pool_client.app["admin"]
  values = { id = "mockadminclient0000000000a" }
}

override_data {
  target = data.aws_route53_zone.demo_public
  values = {
    zone_id      = "Z0000000000000000000"
    name         = "yoonec.dev"
    private_zone = false
  }
}

variables {
  owner                          = "MOCK-owner"
  alert_email                    = "alerts@example.invalid"
  db_master_password             = "MOCK-db-password-0000000000000000"
  auth_jwt_secret                = "MOCK-jwt-secret-000000000000000000000000"
  route53_public_hosted_zone_id  = "Z0000000000000000000"
  origin_verify_token            = "MOCK-origin-token-00000000000000000000"
  cloudfront_origin_verify_token = "MOCK-origin-token-00000000000000000000"

  # What each stage adds to the one before it.
  cognito = {
    APP_AUTH_COGNITO_ADMIN_CLIENT_ID   = "mockadminclient0000000000a"
    APP_AUTH_COGNITO_ENABLED           = "true"
    APP_AUTH_COGNITO_ISSUER            = "https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_MOCK0000"
    APP_AUTH_COGNITO_MANAGED_LOGIN_URL = "https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com"
    APP_AUTH_COGNITO_STORE_CLIENT_ID   = "mockstoreclient0000000000a"
  }
  no_admin  = { APP_AUTH_LEGACY_ADMIN_ENABLED = "false" }
  no_signup = { APP_AUTH_LEGACY_SIGNUP_ENABLED = "false" }
}

run "the_stage_of_the_source" {
  command = apply

  # As JSON: an object and a map with the same content are not equal.
  assert {
    condition = jsonencode({
      for item in one([for container in jsondecode(aws_ecs_task_definition.api_template.container_definitions) : container if container.name == "api"]).environment :
      item.name => item.value if startswith(item.name, "APP_AUTH_")
      }) == jsonencode({
      "off"               = {}
      "on"                = var.cognito
      "legacy-admin-off"  = merge(var.cognito, var.no_admin)
      "legacy-signup-off" = merge(var.cognito, var.no_admin, var.no_signup)
    }[local.cognito_stage])
    error_message = "The template must have exactly the settings of the stage."
  }
  assert {
    condition     = length([for container in jsondecode(aws_ecs_task_definition.measurement[0].container_definitions) : container if length([for item in try(container.environment, []) : item if startswith(item.name, "APP_AUTH_")]) > 0]) == 0
    error_message = "The measurement task must have no Cognito setting."
  }
  # No grant and no parameter comes with a stage: the standby reads the revision the service runs.
  assert {
    condition     = length(one([for statement in jsondecode(aws_iam_role_policy.ec2_deployment_state.policy).Statement : statement if statement.Sid == "ReadDeploymentState"]).Resource) == 7
    error_message = "A stage must grant the host role no parameter."
  }
}
