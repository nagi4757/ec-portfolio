# The API's Cognito and legacy sign-in settings (cognito_settings.tf), planned
# and applied against mock providers only: no AWS call, no credential, no state.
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

# Postconditions compare these ARNs with the ones built from their names.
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

override_data {
  target = data.aws_route53_zone.demo_public
  values = {
    zone_id      = "Z0000000000000000000"
    name         = "yoonec.dev"
    private_zone = false
  }
}

# The pool's values as AWS would return them, and the runtime parameter's ARN.
override_resource {
  target = aws_cognito_user_pool.demo
  values = {
    id       = "ap-northeast-1_MOCK0000"
    endpoint = "cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_MOCK0000"
  }
}

override_resource {
  target = aws_cognito_user_pool_domain.demo
  values = { domain = "ec-portfolio-demo" }
}

override_resource {
  target = aws_cognito_user_pool_client.app["store"]
  values = { id = "mockstoreclient0000000000a" }
}

override_resource {
  target = aws_cognito_user_pool_client.app["admin"]
  values = { id = "mockadminclient0000000000a" }
}

override_resource {
  target = aws_ssm_parameter.runtime_api_auth_settings
  values = { arn = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/runtime/api-auth-settings" }
}

variables {
  owner                          = "MOCK-owner"
  alert_email                    = "alerts@example.invalid"
  db_master_password             = "MOCK-db-password-0000000000000000"
  auth_jwt_secret                = "MOCK-jwt-secret-000000000000000000000000"
  route53_public_hosted_zone_id  = "Z0000000000000000000"
  origin_verify_token            = "MOCK-origin-token-00000000000000000000"
  cloudfront_origin_verify_token = "MOCK-origin-token-00000000000000000000"

  expected_environment = ["APP_CORS_ALLOWED_ORIGINS", "APP_OPENAPI_ENABLED", "DB_HOST", "DB_NAME", "DB_PORT", "DB_USERNAME", "JAVA_TOOL_OPTIONS", "REDIS_HOST", "REDIS_PORT", "SERVER_ADDRESS", "SPRING_PROFILES_ACTIVE"]
  settings_arn         = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/runtime/api-auth-settings"
  cognito = {
    APP_AUTH_COGNITO_ADMIN_CLIENT_ID   = "mockadminclient0000000000a"
    APP_AUTH_COGNITO_ISSUER            = "https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_MOCK0000"
    APP_AUTH_COGNITO_MANAGED_LOGIN_URL = "https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com"
    APP_AUTH_COGNITO_STORE_CLIENT_ID   = "mockstoreclient0000000000a"
  }
}

# Off (the default): the API keeps its defaults on both paths.
run "off_changes_nothing" {
  command = apply

  assert {
    condition     = [for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment : item.name] == var.expected_environment
    error_message = "Off must keep the task environment exactly today's."
  }
  assert {
    condition     = length(aws_ssm_parameter.runtime_api_auth_settings) == 0
    error_message = "Off must create no auth settings parameter."
  }
  assert {
    condition     = length(one([for statement in jsondecode(aws_iam_role_policy.ec2_deployment_state.policy).Statement : statement if statement.Sid == "ReadDeploymentState"]).Resource) == 7
    error_message = "Off must grant the host role exactly today's seven deployment parameters."
  }
}

# Settings: the pool's values with Cognito still off, the same on both paths.
run "settings_deliver_the_values_with_cognito_off" {
  command = apply
  variables { cognito_api_stage = "settings" }

  assert {
    condition = {
      for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment :
      item.name => item.value if startswith(item.name, "APP_AUTH_")
    } == merge(var.cognito, { APP_AUTH_COGNITO_ENABLED = "false" })
    error_message = "Settings must give the task the pool's values with Cognito off."
  }
  assert {
    condition     = [for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment : item.name if !startswith(item.name, "APP_AUTH_")] == var.expected_environment
    error_message = "Settings must keep every other environment value."
  }
  assert {
    condition     = aws_ssm_parameter.runtime_api_auth_settings[0].value == join(" ", [for name in sort(keys(merge(var.cognito, { APP_AUTH_COGNITO_ENABLED = "false" }))) : "${name}=${merge(var.cognito, { APP_AUTH_COGNITO_ENABLED = "false" })[name]}"])
    error_message = "Settings must give the standby the same pairs, sorted by name."
  }
  assert {
    condition     = aws_ssm_parameter.runtime_api_auth_settings[0].type == "String" && aws_ssm_parameter.runtime_api_auth_settings[0].name == "/ec-portfolio/demo/runtime/api-auth-settings"
    error_message = "The auth settings are one String runtime parameter."
  }
  assert {
    condition     = slice(one([for statement in jsondecode(aws_iam_role_policy.ec2_deployment_state.policy).Statement : statement if statement.Sid == "ReadDeploymentState"]).Resource, 7, 8) == [var.settings_arn] && length(one([for statement in jsondecode(aws_iam_role_policy.ec2_deployment_state.policy).Statement : statement if statement.Sid == "ReadDeploymentState"]).Resource) == 8
    error_message = "Settings must let the host role read exactly the auth settings more."
  }
}

# On, then the legacy flags off, one at a time.
run "on_turns_cognito_on" {
  command = apply
  variables { cognito_api_stage = "on" }

  assert {
    condition     = strcontains(aws_ssm_parameter.runtime_api_auth_settings[0].value, "APP_AUTH_COGNITO_ENABLED=true") && one([for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment : item.value if item.name == "APP_AUTH_COGNITO_ENABLED"]) == "true"
    error_message = "On must turn Cognito on on both paths."
  }
}

run "legacy_admin_off" {
  command = apply
  variables {
    cognito_api_stage            = "on"
    legacy_admin_sign_in_enabled = false
  }

  assert {
    condition     = one([for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment : item.value if item.name == "APP_AUTH_LEGACY_ADMIN_ENABLED"]) == "false" && strcontains(aws_ssm_parameter.runtime_api_auth_settings[0].value, "APP_AUTH_LEGACY_ADMIN_ENABLED=false")
    error_message = "Legacy ADMIN off must reach both paths."
  }
  assert {
    condition     = !strcontains(aws_ssm_parameter.runtime_api_auth_settings[0].value, "APP_AUTH_LEGACY_SIGNUP_ENABLED")
    error_message = "Legacy sign-up stays at the API's default."
  }
}

# Refused before any plan: an unknown stage, a legacy flag off without Cognito on.
run "unknown_stage" {
  command = plan
  variables { cognito_api_stage = "true" }
  expect_failures = [var.cognito_api_stage]
}

run "legacy_admin_off_without_cognito" {
  command = plan
  variables {
    cognito_api_stage            = "settings"
    legacy_admin_sign_in_enabled = false
  }
  expect_failures = [var.legacy_admin_sign_in_enabled]
}

run "legacy_signup_off_without_cognito" {
  command = plan
  variables { legacy_signup_enabled = false }
  expect_failures = [var.legacy_signup_enabled]
}

# An ARN other than the one built from the name stops the apply at the parameter.
run "parameter_arn_differs" {
  state_key = "parameter_arn_differs"
  command   = apply
  variables { cognito_api_stage = "settings" }
  override_resource {
    target = aws_ssm_parameter.runtime_api_auth_settings
    values = { arn = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/runtime/other" }
  }
  expect_failures = [aws_ssm_parameter.runtime_api_auth_settings]
}
