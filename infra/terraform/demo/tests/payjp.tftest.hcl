# PAY.JP test mode on the Demo (payjp.tf, docs/payjp-demo-activation.md), planned and
# applied against mock providers only: no AWS call, no credential, no state.
#
#   terraform init -backend=false -input=false -lockfile=readonly
#   terraform test -filter=tests/payjp.tftest.hcl
#
# Every value below is a MOCK. The keys only have the shape of PAY.JP test keys.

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

override_resource {
  target = aws_ssm_parameter.runtime_payment_provider
  values = { arn = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/runtime/payment-provider" }
}

override_resource {
  target = aws_ssm_parameter.runtime_payjp_public_key
  values = { arn = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/runtime/payjp-public-key" }
}

override_resource {
  target = aws_ssm_parameter.runtime_payjp_new_checkouts_enabled
  values = { arn = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/runtime/payjp-new-checkouts-enabled" }
}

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

variables {
  owner                          = "MOCK-owner"
  alert_email                    = "alerts@example.invalid"
  db_master_password             = "MOCK-db-password-0000000000000000"
  auth_jwt_secret                = "MOCK-jwt-secret-000000000000000000000000"
  route53_public_hosted_zone_id  = "Z0000000000000000000"
  origin_verify_token            = "MOCK-origin-token-00000000000000000000"
  cloudfront_origin_verify_token = "MOCK-origin-token-00000000000000000000"

  # The settings of today's Demo, before PAY.JP, that every stage compares with.
  expected_headers     = ["Accept", "Access-Control-Request-Headers", "Access-Control-Request-Method", "Authorization", "Content-Type", "Idempotency-Key", "Origin", "X-Correlation-ID"]
  expected_environment = ["APP_CORS_ALLOWED_ORIGINS", "APP_OPENAPI_ENABLED", "DB_HOST", "DB_NAME", "DB_PORT", "DB_USERNAME", "JAVA_TOOL_OPTIONS", "REDIS_HOST", "REDIS_PORT", "SERVER_ADDRESS", "SPRING_PROFILES_ACTIVE"]
  expected_secrets     = ["APP_AUTH_JWT_SECRET", "DB_PASSWORD"]

  # The ARNs payjp.tf builds from the parameter names (mock account).
  secret_arns  = ["arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/payjp/secret-key", "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/payjp/webhook-token"]
  runtime_arns = ["arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/runtime/payment-provider", "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/runtime/payjp-public-key", "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/runtime/payjp-new-checkouts-enabled"]
}

# Off (the default): nothing PAY.JP, and every list and map it would extend is today's.
run "off_changes_nothing" {
  command = apply

  assert {
    condition = (length(aws_ssm_parameter.payjp_secret_key) + length(aws_ssm_parameter.payjp_webhook_token) +
      length(aws_ssm_parameter.runtime_payment_provider) + length(aws_ssm_parameter.runtime_payjp_public_key) +
    length(aws_ssm_parameter.runtime_payjp_new_checkouts_enabled)) == 0
    error_message = "Off must create no PAY.JP parameter."
  }
  assert {
    condition     = toset(one(one(aws_cloudfront_origin_request_policy.api.headers_config).headers).items) == toset(var.expected_headers)
    error_message = "Off must forward exactly today's API headers."
  }
  assert {
    condition     = length(one([for statement in jsondecode(aws_iam_role_policy.ecs_task_execution_runtime_secrets.policy).Statement : statement if statement.Sid == "ReadApiRuntimeSecrets"]).Resource) == 2
    error_message = "Off must grant the execution role exactly today's two secrets."
  }
  assert {
    condition     = length(one([for statement in jsondecode(aws_iam_role_policy.ec2_runtime_deployment.policy).Statement : statement if statement.Sid == "ReadDemoApplicationSecrets"]).Resource) == 2
    error_message = "Off must grant the host role exactly today's two secrets."
  }
  assert {
    condition     = length(one([for statement in jsondecode(aws_iam_role_policy.ec2_deployment_state.policy).Statement : statement if statement.Sid == "ReadDeploymentState"]).Resource) == 7
    error_message = "Off must grant the host role exactly today's seven deployment parameters."
  }
  assert {
    condition     = [for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment : item.name] == var.expected_environment
    error_message = "Off must keep the task environment exactly today's (the mock provider)."
  }
  assert {
    condition     = [for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).secrets : item.name] == var.expected_secrets
    error_message = "Off must keep the task secrets exactly today's."
  }
}

# Parameters: the two SecureStrings, the execution role's grant, the webhook header, and the standby's provider,
# an explicit mock its host role may read. The API is unchanged.
run "parameters_store_the_secrets_and_the_mock" {
  command = apply

  variables {
    payjp_demo_stage    = "parameters"
    payjp_secret_key    = "sk_test_MOCK0000000000000000"
    payjp_webhook_token = "MOCK-webhook-token-0000"
  }

  assert {
    condition = alltrue([for parameter in [aws_ssm_parameter.payjp_secret_key[0], aws_ssm_parameter.payjp_webhook_token[0]] :
    parameter.type == "SecureString" && parameter.key_id == "alias/aws/ssm" && parameter.tier == "Standard"])
    error_message = "The PAY.JP secrets must be Standard SecureStrings with the AWS managed key."
  }
  assert {
    condition     = [aws_ssm_parameter.payjp_secret_key[0].name, aws_ssm_parameter.payjp_webhook_token[0].name] == ["/ec-portfolio/demo/payjp/secret-key", "/ec-portfolio/demo/payjp/webhook-token"]
    error_message = "The PAY.JP parameters must have the reviewed names."
  }
  assert {
    condition     = length(aws_ssm_parameter.runtime_payjp_public_key) + length(aws_ssm_parameter.runtime_payjp_new_checkouts_enabled) == 0
    error_message = "Parameters must not give the standby a PAY.JP setting yet."
  }
  assert {
    condition = ([aws_ssm_parameter.runtime_payment_provider[0].name, aws_ssm_parameter.runtime_payment_provider[0].type, aws_ssm_parameter.runtime_payment_provider[0].value,
    aws_ssm_parameter.runtime_payment_provider[0].allowed_pattern] == ["/ec-portfolio/demo/runtime/payment-provider", "String", "mock", "^(mock|payjp)$"])
    error_message = "Parameters must tell the standby the mock provider."
  }
  assert {
    condition     = toset(one(one(aws_cloudfront_origin_request_policy.api.headers_config).headers).items) == toset(concat(var.expected_headers, ["X-Payjp-Webhook-Token"]))
    error_message = "Parameters must forward the webhook token header and nothing else new."
  }
  assert {
    condition = one([for statement in jsondecode(aws_iam_role_policy.ecs_task_execution_runtime_secrets.policy).Statement : statement if statement.Sid == "ReadApiRuntimeSecrets"]).Resource == [
      aws_ssm_parameter.db_master_password.arn, aws_ssm_parameter.auth_jwt_secret.arn, var.secret_arns[0], var.secret_arns[1],
    ]
    error_message = "The execution role must read exactly the two PAY.JP parameters more."
  }
  assert {
    condition     = one([for statement in jsondecode(aws_iam_role_policy.ecs_task_execution_runtime_secrets.policy).Statement : statement if statement.Sid == "ReadApiRuntimeSecrets"]).Action == "ssm:GetParameters"
    error_message = "The execution role keeps its one action."
  }
  assert {
    condition     = length(one([for statement in jsondecode(aws_iam_role_policy.ec2_runtime_deployment.policy).Statement : statement if statement.Sid == "ReadDemoApplicationSecrets"]).Resource) == 2
    error_message = "Parameters must not let the host role read a PAY.JP secret."
  }
  assert {
    condition     = slice(one([for statement in jsondecode(aws_iam_role_policy.ec2_deployment_state.policy).Statement : statement if statement.Sid == "ReadDeploymentState"]).Resource, 7, 8) == slice(var.runtime_arns, 0, 1) && length(one([for statement in jsondecode(aws_iam_role_policy.ec2_deployment_state.policy).Statement : statement if statement.Sid == "ReadDeploymentState"]).Resource) == 8
    error_message = "Parameters must let the host role read the provider parameter and nothing else new."
  }
  assert {
    condition = ([for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment : item.name] == var.expected_environment &&
    [for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).secrets : item.name] == var.expected_secrets)
    error_message = "Parameters must not change the task."
  }
}

# On: both serving paths get the same settings; the secrets stay references.
run "on_configures_both_paths" {
  command = apply

  variables {
    payjp_demo_stage    = "on"
    payjp_public_key    = "pk_test_MOCK0000000000000000"
    payjp_secret_key    = "sk_test_MOCK0000000000000000"
    payjp_webhook_token = "MOCK-webhook-token-0000"
  }

  assert {
    condition = {
      for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment : item.name => item.value if startswith(item.name, "APP_PAYMENT_")
      } == {
      APP_PAYMENT_PROVIDER                  = "payjp"
      APP_PAYMENT_PAYJP_MODE                = "test"
      APP_PAYMENT_PAYJP_DEMOTESTENABLED     = "true"
      APP_PAYMENT_PAYJP_PUBLICKEY           = "pk_test_MOCK0000000000000000"
      APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED = "true"
    }
    error_message = "On must give the task exactly the PAY.JP test-mode environment."
  }
  assert {
    condition     = [for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment : item.name if !startswith(item.name, "APP_PAYMENT_")] == var.expected_environment
    error_message = "On must keep every other environment value."
  }
  assert {
    condition = {
      for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).secrets : item.name => item.valueFrom
      } == {
      APP_AUTH_JWT_SECRET            = aws_ssm_parameter.auth_jwt_secret.arn
      DB_PASSWORD                    = aws_ssm_parameter.db_master_password.arn
      APP_PAYMENT_PAYJP_SECRETKEY    = var.secret_arns[0]
      APP_PAYMENT_PAYJP_WEBHOOKTOKEN = var.secret_arns[1]
    }
    error_message = "On must give the task the two PAY.JP secrets as parameter references."
  }
  assert {
    condition = [aws_ssm_parameter.runtime_payment_provider[0].value, aws_ssm_parameter.runtime_payjp_public_key[0].value,
    aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0].value] == ["payjp", "pk_test_MOCK0000000000000000", "true"]
    error_message = "On must give the standby the same non-secret settings."
  }
  assert {
    condition = one([for statement in jsondecode(aws_iam_role_policy.ec2_runtime_deployment.policy).Statement : statement if statement.Sid == "ReadDemoApplicationSecrets"]).Resource == [
      aws_ssm_parameter.db_master_password.arn, aws_ssm_parameter.auth_jwt_secret.arn, var.secret_arns[0], var.secret_arns[1],
    ]
    error_message = "On must let the host role read exactly the two PAY.JP secrets more."
  }
  assert {
    condition     = slice(one([for statement in jsondecode(aws_iam_role_policy.ec2_deployment_state.policy).Statement : statement if statement.Sid == "ReadDeploymentState"]).Resource, 7, 10) == var.runtime_arns && length(one([for statement in jsondecode(aws_iam_role_policy.ec2_deployment_state.policy).Statement : statement if statement.Sid == "ReadDeploymentState"]).Resource) == 10
    error_message = "On must let the host role read exactly the three PAY.JP runtime parameters more."
  }
}

# The drain: new checkouts off on both paths, nothing else.
run "drain_turns_new_checkouts_off" {
  command = apply

  variables {
    payjp_demo_stage            = "on"
    payjp_public_key            = "pk_test_MOCK0000000000000000"
    payjp_secret_key            = "sk_test_MOCK0000000000000000"
    payjp_webhook_token         = "MOCK-webhook-token-0000"
    payjp_new_checkouts_enabled = false
  }

  assert {
    condition = (one([for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment : item.value if item.name == "APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED"]) == "false" &&
    aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0].value == "false")
    error_message = "The drain must turn new checkouts off on the task and the standby."
  }
}

# Back to parameters: the standby is told the mock again, and its two PAY.JP settings and their grants are gone.
run "back_to_parameters_returns_the_standby_to_the_mock" {
  command = apply

  variables {
    payjp_demo_stage    = "parameters"
    payjp_secret_key    = "sk_test_MOCK0000000000000000"
    payjp_webhook_token = "MOCK-webhook-token-0000"
  }

  assert {
    condition     = aws_ssm_parameter.runtime_payment_provider[0].value == "mock"
    error_message = "Going back must set the standby's provider to mock, not delete it."
  }
  assert {
    condition     = length(aws_ssm_parameter.runtime_payjp_public_key) + length(aws_ssm_parameter.runtime_payjp_new_checkouts_enabled) == 0
    error_message = "Going back must delete the standby's two PAY.JP settings."
  }
  assert {
    condition     = length(one([for statement in jsondecode(aws_iam_role_policy.ec2_runtime_deployment.policy).Statement : statement if statement.Sid == "ReadDemoApplicationSecrets"]).Resource) == 2 && length(one([for statement in jsondecode(aws_iam_role_policy.ec2_deployment_state.policy).Statement : statement if statement.Sid == "ReadDeploymentState"]).Resource) == 8
    error_message = "Going back must leave the host role only the provider parameter."
  }
  assert {
    condition     = [for item in one([for container in jsondecode(aws_ecs_task_definition.api.container_definitions) : container if container.name == "api"]).environment : item.name] == var.expected_environment
    error_message = "Going back must return the task to the mock provider."
  }
}

# Refused before any plan: an unknown stage, live or missing keys, a misplaced token.
run "unknown_stage" {
  command = plan
  variables { payjp_demo_stage = "live" }
  expect_failures = [var.payjp_demo_stage]
}

run "on_without_public_key" {
  command = plan
  variables {
    payjp_demo_stage    = "on"
    payjp_secret_key    = "sk_test_MOCK0000000000000000"
    payjp_webhook_token = "MOCK-webhook-token-0000"
  }
  expect_failures = [var.payjp_public_key]
}

run "live_public_key" {
  command = plan
  variables {
    payjp_demo_stage    = "on"
    payjp_public_key    = "pk_live_MOCK0000000000000000"
    payjp_secret_key    = "sk_test_MOCK0000000000000000"
    payjp_webhook_token = "MOCK-webhook-token-0000"
  }
  expect_failures = [var.payjp_public_key]
}

run "live_secret_key" {
  command = plan
  variables {
    payjp_demo_stage    = "parameters"
    payjp_secret_key    = "sk_live_MOCK0000000000000000"
    payjp_webhook_token = "MOCK-webhook-token-0000"
  }
  expect_failures = [var.payjp_secret_key]
}

run "parameters_without_secret_key" {
  command = plan
  variables {
    payjp_demo_stage    = "parameters"
    payjp_webhook_token = "MOCK-webhook-token-0000"
  }
  expect_failures = [var.payjp_secret_key]
}

run "secret_key_while_off" {
  command = plan
  variables { payjp_secret_key = "sk_test_MOCK0000000000000000" }
  expect_failures = [var.payjp_secret_key]
}

run "api_key_as_webhook_token" {
  command = plan
  variables {
    payjp_demo_stage    = "parameters"
    payjp_secret_key    = "sk_test_MOCK0000000000000000"
    payjp_webhook_token = "sk_test_MOCK0000000000000000"
  }
  expect_failures = [var.payjp_webhook_token]
}

run "short_webhook_token" {
  command = plan
  variables {
    payjp_demo_stage    = "parameters"
    payjp_secret_key    = "sk_test_MOCK0000000000000000"
    payjp_webhook_token = "MOCK-short"
  }
  expect_failures = [var.payjp_webhook_token]
}

# An ARN other than the one built from the name stops the apply at the parameter.
run "parameter_arn_differs" {
  # Its own state: in the shared one the parameter exists already and is not applied again.
  state_key = "parameter_arn_differs"
  command   = apply
  variables {
    payjp_demo_stage    = "parameters"
    payjp_secret_key    = "sk_test_MOCK0000000000000000"
    payjp_webhook_token = "MOCK-webhook-token-0000"
  }
  override_resource {
    target = aws_ssm_parameter.payjp_secret_key
    values = { arn = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/payjp/other" }
  }
  expect_failures = [aws_ssm_parameter.payjp_secret_key]
}
