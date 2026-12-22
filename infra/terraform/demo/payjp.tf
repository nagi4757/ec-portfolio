# PAY.JP test mode on the Demo (docs/payjp-demo-activation.md, ADR-004).
#
# payjp_demo_stage moves in reviewed steps, each its own plan and apply:
#   off        nothing below exists; every list and map elsewhere is unchanged.
#   parameters the two SecureString parameters, the ECS execution role's grant
#              for them, the webhook token header at the API distribution, and,
#              for the On-Demand standby (host deploy path), the payment
#              provider parameter with the value mock and its read grant.
#   on         also the API settings: the Spot task's environment and secrets,
#              and, for the standby, the provider payjp, the other two runtime
#              parameters and the host role's grants for them and the secrets.
# The values of the secrets are write-only: never in the state or a plan file.
locals {
  payjp_parameters_enabled = var.payjp_demo_stage != "off"
  payjp_enabled            = var.payjp_demo_stage == "on"

  payjp_secret_key_name                    = "/ec-portfolio/demo/payjp/secret-key"
  payjp_webhook_token_name                 = "/ec-portfolio/demo/payjp/webhook-token"
  runtime_payment_provider_name            = "${local.runtime_parameter_prefix}/payment-provider"
  runtime_payjp_public_key_name            = "${local.runtime_parameter_prefix}/payjp-public-key"
  runtime_payjp_new_checkouts_enabled_name = "${local.runtime_parameter_prefix}/payjp-new-checkouts-enabled"

  # Built from the names, so the policies and the task definition that name the
  # parameters are known at plan time and payjp-plan-gate.py reads them in full.
  # Postconditions check each against the ARN AWS returns.
  payjp_parameter_arn_prefix = "arn:${data.aws_partition.current.partition}:ssm:${local.aws_region}:${data.aws_caller_identity.current.account_id}:parameter"
  payjp_secret_key_arn       = "${local.payjp_parameter_arn_prefix}${local.payjp_secret_key_name}"
  payjp_webhook_token_arn    = "${local.payjp_parameter_arn_prefix}${local.payjp_webhook_token_name}"

  # The ECS execution role reads the secrets from the parameters stage; the
  # host role reads them only when PAY.JP is on. It reads the provider from the
  # parameters stage, so the standby can tell the mock from a failed read, and
  # the two PAY.JP settings only when PAY.JP is on.
  payjp_secret_arns      = local.payjp_parameters_enabled ? [local.payjp_secret_key_arn, local.payjp_webhook_token_arn] : []
  payjp_host_secret_arns = local.payjp_enabled ? [local.payjp_secret_key_arn, local.payjp_webhook_token_arn] : []
  payjp_runtime_parameter_arns = [
    for name in concat(
      local.payjp_parameters_enabled ? [local.runtime_payment_provider_name] : [],
      local.payjp_enabled ? [local.runtime_payjp_public_key_name, local.runtime_payjp_new_checkouts_enabled_name] : []
    ) : "${local.payjp_parameter_arn_prefix}${name}"
  ]

  # The Spot task; the standby gets the same settings from the runtime
  # parameters below through deploy-api-from-ssm.sh and deploy-api.sh.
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

# The standby's non-secret settings. The provider is explicit from the parameters
# stage: mock until PAY.JP is on, and mock again on the way back.
resource "aws_ssm_parameter" "runtime_payment_provider" {
  count = local.payjp_parameters_enabled ? 1 : 0

  name            = local.runtime_payment_provider_name
  description     = "Payment provider of the Demo API on the On-Demand standby. Not a secret."
  type            = "String"
  tier            = "Standard"
  allowed_pattern = "^(mock|payjp)$"
  value           = local.payjp_enabled ? "payjp" : "mock"

  tags = {
    Name = "${local.name_prefix}-runtime-payment-provider"
  }

  lifecycle {
    postcondition {
      condition     = self.arn == "${local.payjp_parameter_arn_prefix}${self.name}"
      error_message = "The parameter ARN differs from the one the policies and the task definition name."
    }
  }
}

resource "aws_ssm_parameter" "runtime_payjp_public_key" {
  count = local.payjp_enabled ? 1 : 0

  name            = local.runtime_payjp_public_key_name
  description     = "PAY.JP test public key (pk_test_) of the Demo API on the On-Demand standby. Public."
  type            = "String"
  tier            = "Standard"
  allowed_pattern = "^pk_test_[A-Za-z0-9]+$"
  value           = var.payjp_public_key

  tags = {
    Name = "${local.name_prefix}-runtime-payjp-public-key"
  }

  lifecycle {
    postcondition {
      condition     = self.arn == "${local.payjp_parameter_arn_prefix}${self.name}"
      error_message = "The parameter ARN differs from the one the policies and the task definition name."
    }
  }
}

resource "aws_ssm_parameter" "runtime_payjp_new_checkouts_enabled" {
  count = local.payjp_enabled ? 1 : 0

  name            = local.runtime_payjp_new_checkouts_enabled_name
  description     = "PAY.JP new-checkout switch of the Demo API on the On-Demand standby (false drains). Not a secret."
  type            = "String"
  tier            = "Standard"
  allowed_pattern = "^(true|false)$"
  value           = tostring(var.payjp_new_checkouts_enabled)

  tags = {
    Name = "${local.name_prefix}-runtime-payjp-new-checkouts-enabled"
  }

  lifecycle {
    postcondition {
      condition     = self.arn == "${local.payjp_parameter_arn_prefix}${self.name}"
      error_message = "The parameter ARN differs from the one the policies and the task definition name."
    }
  }
}
