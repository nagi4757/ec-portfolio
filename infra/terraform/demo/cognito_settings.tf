# The API's Cognito settings (docs/cognito-rollout.md, ADR-002). None of them is
# a secret: the issuer and the client IDs are in every token, and the app clients
# are public clients with PKCE.
#
# As code rather than a variable, like the switches in api_storage.tf: main always
# says what runs. Each stage is its own reviewed plan (cold-standby-plan-gate.sh
# api-switch cognito=...) of the task template, and its own settings release. The
# On-Demand host starts with the settings of the revision the service runs
# (deploy-api-from-ssm.sh), so both hosts are always at the same stage.
#
#   off                nothing: the API keeps its own sign-in. The one stage
#                      that needs no user pool.
#   on                 the API accepts Cognito sign-in beside its own.
#   legacy-admin-off   and refuses its own sign-in to an ADMIN.
#   legacy-signup-off  and its own sign-up to everybody (#146).
#
# One list in this order, not three switches: legacy sign-in cannot be off while
# Cognito is, and the API would refuse to start if it were.
locals {
  cognito_stage  = "off"
  cognito_stages = ["off", "on", "legacy-admin-off", "legacy-signup-off"]
  # An unknown stage fails the plan here.
  cognito_step = index(local.cognito_stages, local.cognito_stage)

  # The production Spot task; the measurement task leaves them out
  # (ecs_measurement.tf).
  ecs_api_cognito_environment = merge(
    local.cognito_step < 1 ? {} : {
      APP_AUTH_COGNITO_ADMIN_CLIENT_ID   = aws_cognito_user_pool_client.app["admin"].id
      APP_AUTH_COGNITO_ENABLED           = "true"
      APP_AUTH_COGNITO_ISSUER            = "https://${aws_cognito_user_pool.demo.endpoint}"
      APP_AUTH_COGNITO_MANAGED_LOGIN_URL = "https://${aws_cognito_user_pool_domain.demo.domain}.auth.${local.aws_region}.amazoncognito.com"
      APP_AUTH_COGNITO_STORE_CLIENT_ID   = aws_cognito_user_pool_client.app["store"].id
    },
    local.cognito_step < 2 ? {} : { APP_AUTH_LEGACY_ADMIN_ENABLED = "false" },
    local.cognito_step < 3 ? {} : { APP_AUTH_LEGACY_SIGNUP_ENABLED = "false" },
  )
}
