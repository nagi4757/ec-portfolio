# The API's Cognito settings on both serving paths (the rollout runbook
# docs/cognito-rollout.md of #164, section 3; ADR-002). None of them is a
# secret: the issuer and the client IDs are in every token, and the app
# clients are public clients with PKCE.
#
# cognito_api_stage moves in reviewed steps, each its own plan and apply,
# after the pool exists (cognito.tf, the create window of #120):
#   off      nothing; the API keeps its defaults (Cognito off, legacy on).
#   settings the issuer, the managed login URL and the two client IDs, with
#            APP_AUTH_COGNITO_ENABLED=false, to check that nothing changes.
#   on       APP_AUTH_COGNITO_ENABLED=true.
# The legacy flags turn legacy ADMIN sign-in and legacy sign-up off; each needs
# the stage on, so no one is left without a way to sign in.
#
# The Spot task gets them as environment. The On-Demand standby gets the same
# pairs from one runtime parameter, which deploy-api-from-ssm.sh reads and
# deploy-api.sh validates and writes to the env file.
locals {
  cognito_settings_delivered = var.cognito_api_stage != "off"

  api_auth_environment = merge(
    local.cognito_settings_delivered ? {
      APP_AUTH_COGNITO_ENABLED           = tostring(var.cognito_api_stage == "on")
      APP_AUTH_COGNITO_ISSUER            = "https://${aws_cognito_user_pool.demo.endpoint}"
      APP_AUTH_COGNITO_MANAGED_LOGIN_URL = "https://${aws_cognito_user_pool_domain.demo.domain}.auth.${local.aws_region}.amazoncognito.com"
      APP_AUTH_COGNITO_STORE_CLIENT_ID   = aws_cognito_user_pool_client.app["store"].id
      APP_AUTH_COGNITO_ADMIN_CLIENT_ID   = aws_cognito_user_pool_client.app["admin"].id
    } : {},
    var.legacy_admin_sign_in_enabled ? {} : { APP_AUTH_LEGACY_ADMIN_ENABLED = "false" },
    var.legacy_signup_enabled ? {} : { APP_AUTH_LEGACY_SIGNUP_ENABLED = "false" },
  )

  api_auth_settings_name = "${local.runtime_parameter_prefix}/api-auth-settings"
  # Built from the name, so the host role's policy is known at plan time; the
  # postcondition checks it against the ARN AWS returns.
  api_auth_settings_arn  = "arn:${data.aws_partition.current.partition}:ssm:${local.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${local.api_auth_settings_name}"
  api_auth_settings_arns = length(local.api_auth_environment) > 0 ? [local.api_auth_settings_arn] : []
}

resource "aws_ssm_parameter" "runtime_api_auth_settings" {
  count = length(local.api_auth_environment) > 0 ? 1 : 0

  name        = local.api_auth_settings_name
  description = "The API's Cognito and legacy sign-in settings on the On-Demand standby, as space-separated NAME=value pairs. Not a secret."
  type        = "String"
  tier        = "Standard"
  # deploy-api-from-ssm.sh and deploy-api.sh check every name and value again.
  allowed_pattern = "^APP_AUTH_[A-Z_]+=[^ ]+( APP_AUTH_[A-Z_]+=[^ ]+)*$"
  value           = join(" ", [for name in sort(keys(local.api_auth_environment)) : "${name}=${local.api_auth_environment[name]}"])

  tags = {
    Name = "${local.name_prefix}-runtime-api-auth-settings"
  }

  lifecycle {
    postcondition {
      condition     = self.arn == local.api_auth_settings_arn
      error_message = "The parameter ARN differs from the one the host role policy names."
    }
  }
}
