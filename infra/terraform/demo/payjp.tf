# PAY.JP test mode on the Demo (docs/payjp-demo-activation.md, ADR-004).
#
# payjp_demo_stage moves in reviewed steps, each its own plan and apply:
#   off        nothing below exists; every list and map elsewhere is unchanged.
#   parameters the two SecureString parameters, the grants of the ECS execution
#              role and of the On-Demand host's role for them, and the webhook
#              token header at the API distribution.
#   on         the settings of the API, in the task template alone.
#
# An apply never changes what a customer gets. api-release puts the template on
# the service, and the standby starts with the settings of the revision the
# service runs (deploy-api-from-ssm.sh). So between an apply and its release, and
# after a release that was taken back, a failover keeps the payment provider.
# The values of the secrets are write-only: never in the state or a plan file.
locals {
  payjp_parameters_enabled = var.payjp_demo_stage != "off"
  payjp_enabled            = var.payjp_demo_stage == "on"

  payjp_secret_key_name    = "/ec-portfolio/demo/payjp/secret-key"
  payjp_webhook_token_name = "/ec-portfolio/demo/payjp/webhook-token"

  # Built from the names, so the policies and the task definition that name the
  # parameters are known at plan time and payjp-plan-gate.py reads them in full.
  # Postconditions check each against the ARN AWS returns.
  payjp_parameter_arn_prefix = "arn:${data.aws_partition.current.partition}:ssm:${local.aws_region}:${data.aws_caller_identity.current.account_id}:parameter"
  payjp_secret_key_arn       = "${local.payjp_parameter_arn_prefix}${local.payjp_secret_key_name}"
  payjp_webhook_token_arn    = "${local.payjp_parameter_arn_prefix}${local.payjp_webhook_token_name}"

  # The execution role and the host role read the secrets from the parameters
  # stage on. The service may still run PAY.JP after the apply that leaves stage
  # on, until the release: a host without the grant could not take a failover.
  payjp_secret_arns = local.payjp_parameters_enabled ? [local.payjp_secret_key_arn, local.payjp_webhook_token_arn] : []

  # For the template. Both hosts get them from the revision a release makes of it.
  ecs_api_payjp_environment = local.payjp_enabled ? {
    APP_PAYMENT_PROVIDER                  = "payjp"
    APP_PAYMENT_PAYJP_MODE                = "test"
    APP_PAYMENT_PAYJP_DEMOTESTENABLED     = "true"
    APP_PAYMENT_PAYJP_PUBLICKEY           = var.payjp_public_key
    APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED = tostring(var.payjp_new_checkouts_enabled)
  } : {}

  ecs_api_payjp_secrets = local.payjp_enabled ? {
    APP_PAYMENT_PAYJP_SECRETKEY    = local.payjp_secret_key_arn
    APP_PAYMENT_PAYJP_WEBHOOKTOKEN = local.payjp_webhook_token_arn
  } : {}
}

resource "aws_ssm_parameter" "payjp_secret_key" {
  count = local.payjp_parameters_enabled ? 1 : 0

  name        = local.payjp_secret_key_name
  description = "PAY.JP test-mode secret key (sk_test_) of the Demo API. Never a live key."
  type        = "SecureString"
  tier        = "Standard"
  key_id      = "alias/aws/ssm"

  value_wo         = var.payjp_secret_key
  value_wo_version = var.payjp_secret_key_version

  tags = {
    Name = "${local.name_prefix}-payjp-secret-key"
  }

  lifecycle {
    postcondition {
      condition     = self.arn == "${local.payjp_parameter_arn_prefix}${self.name}"
      error_message = "The parameter ARN differs from the one the policies and the task definition name."
    }
  }
}

resource "aws_ssm_parameter" "payjp_webhook_token" {
  count = local.payjp_parameters_enabled ? 1 : 0

  name        = local.payjp_webhook_token_name
  description = "PAY.JP test-mode webhook token (X-Payjp-Webhook-Token) of the Demo API."
  type        = "SecureString"
  tier        = "Standard"
  key_id      = "alias/aws/ssm"

  value_wo         = var.payjp_webhook_token
  value_wo_version = var.payjp_webhook_token_version

  tags = {
    Name = "${local.name_prefix}-payjp-webhook-token"
  }

  lifecycle {
    postcondition {
      condition     = self.arn == "${local.payjp_parameter_arn_prefix}${self.name}"
      error_message = "The parameter ARN differs from the one the policies and the task definition name."
    }
  }
}
