# Amazon Cognito user pool for Store and Admin sign-in (docs/adr/ADR-002).
#
# Defined here, and nothing else: the pool, its prefix domain with managed
# login, one public app client per frontend, the managed login branding of
# each client and the admin group. These are exactly the resources the Apply
# role may create and update ("Cognito user pool permissions" in
# infra/terraform/access/README.md). That role has no delete permission for
# any of them and no user action at all, so:
#   - every resource carries prevent_destroy: a replacement or a removal stops
#     at plan time instead of with an AccessDenied in the middle of an apply;
#   - users, passwords and admin group membership never pass through
#     Terraform. Administrator accounts are created by hand, each with its own
#     approval, so no credential reaches the state.
#
# The pool is created only through the reviewed create window of that README
# (its "Order after merge"). Until then this file is code only: no pool, no
# domain and no client exists in AWS.
locals {
  cognito_user_pool_name = "${local.name_prefix}-users"

  # Managed login is served at https://<prefix>.auth.<region>.amazoncognito.com.
  # The prefix must be free in the region; Cognito rejects "aws", "amazon"
  # and "cognito" in it.
  cognito_domain_prefix = local.name_prefix

  # Self sign-up stays closed until the first checks on the Demo pass
  # (ADR-002). Opening it is an in-place UpdateUserPool. Sign-up is pool wide:
  # once open, the Admin client's managed login offers it too, and a user who
  # signs up there still gets no administrator rights (ADR-002).
  cognito_self_sign_up_enabled = false

  # Token lifetimes, in minutes. Cognito accepts 5 minutes to 1 day for access
  # and ID tokens and 60 minutes to 10 years for refresh tokens.
  cognito_access_token_minutes = 60
  cognito_id_token_minutes     = 60

  # One public client per frontend. The callback and sign-out URLs are exact
  # HTTPS URLs on that frontend's custom domain (domain.tf); the precondition
  # on the client keeps them there.
  cognito_app_clients = {
    store = {
      callback_url          = "https://${local.custom_domain_hostnames.store}/auth/callback"
      logout_url            = "https://${local.custom_domain_hostnames.store}/"
      refresh_token_minutes = 480
    }
    admin = {
      callback_url          = "https://${local.custom_domain_hostnames.admin}/auth/callback"
      logout_url            = "https://${local.custom_domain_hostnames.admin}/"
      refresh_token_minutes = 60
    }
  }
}

resource "aws_cognito_user_pool" "demo" {
  name                = local.cognito_user_pool_name
  user_pool_tier      = "ESSENTIALS"
  deletion_protection = "ACTIVE"

  # The email address is the sign-in name. Both settings are fixed at create:
  # changing either replaces the pool, which prevent_destroy stops.
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  username_configuration {
    case_sensitive = false
  }

  admin_create_user_config {
    allow_admin_create_user_only = !local.cognito_self_sign_up_enabled
  }

  # A new email address takes effect only once it is verified, so an address
  # the user does not control never becomes the account's email.
  user_attribute_update_settings {
    attributes_require_verification_before_update = ["email"]
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = true
    temporary_password_validity_days = 3
  }

  # TOTP is the only factor: SMS and email MFA need SNS or SES, neither of
  # which the Apply role is granted. The MFA setting is pool wide, so it is
  # optional here; administrators are required to have TOTP by the API, not
  # by the pool (ADR-002).
  mfa_configuration = "OPTIONAL"

  software_token_mfa_configuration {
    enabled = true
  }

  # Cognito's own sender, within its daily quota. SES is not granted.
  email_configuration {
    email_sending_account = "COGNITO_DEFAULT"
  }

  # Together with default_tags this sends exactly the tag keys the Apply
  # role's tag conditions allow: Project, Environment, Owner and Name.
  tags = {
    Name = local.cognito_user_pool_name
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_cognito_user_pool_domain" "demo" {
  domain                = local.cognito_domain_prefix
  user_pool_id          = aws_cognito_user_pool.demo.id
  managed_login_version = 2

  lifecycle {
    prevent_destroy = true
  }
}

# Public clients: no secret, authorization code with PKCE only, no implicit
# grant. The scopes leave out aws.cognito.signin.user.admin, so a token from
# these clients cannot call the user pool's self-service APIs.
resource "aws_cognito_user_pool_client" "app" {
  for_each = local.cognito_app_clients

  name         = "${local.name_prefix}-${each.key}"
  user_pool_id = aws_cognito_user_pool.demo.id

  generate_secret                      = false
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["email", "openid"]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = [each.value.callback_url]
  logout_urls                          = [each.value.logout_url]

  # Sign-in happens on the managed login pages; the client itself only
  # refreshes. Not verified offline: that managed login signs in with a
  # password under this setting. If it does not, adding ALLOW_USER_AUTH is an
  # in-place UpdateUserPoolClient.
  explicit_auth_flows           = ["ALLOW_REFRESH_TOKEN_AUTH"]
  prevent_user_existence_errors = "ENABLED"
  enable_token_revocation       = true

  read_attributes  = ["email", "email_verified"]
  write_attributes = ["email"]

  access_token_validity  = local.cognito_access_token_minutes
  id_token_validity      = local.cognito_id_token_minutes
  refresh_token_validity = each.value.refresh_token_minutes

  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "minutes"
  }

  # Every refresh returns a new refresh token and invalidates the old one at
  # once, with no grace period for reuse.
  refresh_token_rotation {
    feature                    = "ENABLED"
    retry_grace_period_seconds = 0
  }

  lifecycle {
    prevent_destroy = true

    precondition {
      condition = alltrue([
        for url in [each.value.callback_url, each.value.logout_url] :
        can(regex("^https://${replace(local.custom_domain_hostnames[each.key], ".", "\\.")}/[a-z/]*$", url))
      ])
      error_message = "Cognito callback and sign-out URLs must be HTTPS URLs on the client's own frontend domain, with no wildcard, query or other host."
    }
  }
}

# Managed login needs a style per app client; Cognito's defaults are used.
resource "aws_cognito_managed_login_branding" "app" {
  for_each = aws_cognito_user_pool_client.app

  user_pool_id                = aws_cognito_user_pool.demo.id
  client_id                   = each.value.id
  use_cognito_provided_values = true

  lifecycle {
    prevent_destroy = true
  }
}

# Membership is one of the three conditions for administrator access, never
# enough on its own (ADR-002). Members are added by hand, with approval.
resource "aws_cognito_user_group" "admin" {
  name         = "admin"
  user_pool_id = aws_cognito_user_pool.demo.id
  description  = "Demo administrators. Membership alone grants nothing; the API also requires the Admin client and the ADMIN role in the database."
  precedence   = 0

  lifecycle {
    prevent_destroy = true
  }
}
