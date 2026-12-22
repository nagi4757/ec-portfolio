variable "owner" {
  description = "Repository owner or team responsible for the Demo resources. Do not use personal data or secrets."
  type        = string

  validation {
    condition     = length(trimspace(var.owner)) > 0
    error_message = "owner must not be blank."
  }
}

variable "alert_email" {
  description = "Email endpoint for Demo Scheduler and Budget alerts. The address is stored in Terraform state and requires SNS confirmation."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$", var.alert_email))
    error_message = "alert_email must be a non-blank email address."
  }
}

variable "availability_zones" {
  description = "Tokyo Availability Zones selected for the app and two distinct private DB subnets. Confirm availability in the target AWS account before apply."
  type = object({
    public_app   = string
    private_db_a = string
    private_db_b = string
  })

  default = {
    public_app   = "ap-northeast-1a"
    private_db_a = "ap-northeast-1a"
    private_db_b = "ap-northeast-1c"
  }

  validation {
    condition = alltrue([
      for availability_zone in values(var.availability_zones) : can(regex("^ap-northeast-1[a-z]$", availability_zone))
    ])
    error_message = "All availability zones must belong to ap-northeast-1."
  }

  validation {
    condition     = var.availability_zones.private_db_a != var.availability_zones.private_db_b
    error_message = "private_db_a and private_db_b must use different Availability Zones."
  }
}

variable "db_master_password" {
  description = "Ephemeral MariaDB master password supplied only for an approved plan/apply operation. Never commit or output this value."
  type        = string
  sensitive   = true
  ephemeral   = true

  validation {
    condition = (
      can(regex("^[!-~]{16,41}$", var.db_master_password)) &&
      !can(regex("[/@\"']", var.db_master_password))
    )
    error_message = "db_master_password must be 16-41 printable ASCII characters without whitespace, slash, at sign, double quotes, or single quotes."
  }
}

variable "db_master_password_version" {
  description = "Non-secret rotation version shared by the RDS and SSM write-only password arguments. Increment only with a new password."
  type        = number
  default     = 1

  validation {
    condition     = var.db_master_password_version >= 1 && floor(var.db_master_password_version) == var.db_master_password_version
    error_message = "db_master_password_version must be a positive integer."
  }
}

variable "auth_jwt_secret" {
  description = "Ephemeral JWT signing secret supplied only for an approved apply operation. Use at least 32 high-entropy characters and never commit or output this value."
  type        = string
  sensitive   = true
  ephemeral   = true

  validation {
    condition     = length(var.auth_jwt_secret) >= 32
    error_message = "auth_jwt_secret must contain at least 32 characters."
  }
}

variable "auth_jwt_secret_version" {
  description = "Non-secret rotation version for the JWT signing secret write-only argument. Increment only with a new secret."
  type        = number
  default     = 1

  validation {
    condition     = var.auth_jwt_secret_version >= 1 && floor(var.auth_jwt_secret_version) == var.auth_jwt_secret_version
    error_message = "auth_jwt_secret_version must be a positive integer."
  }
}

# PAY.JP test mode on the Demo (docs/payjp-demo-activation.md). Off by default:
# nothing PAY.JP exists and the plan of a merged build has no change. Live mode is
# never accepted: only sk_test_ and pk_test_ keys pass the validations below.
variable "payjp_demo_stage" {
  description = "PAY.JP test mode on the Demo: off (default, the mock provider), parameters (the two SecureString parameters, the ECS execution role's read grant, the webhook header at CloudFront and the standby's provider parameter set to mock), or on (also the API settings on the Spot task and on the On-Demand standby)."
  type        = string
  default     = "off"

  validation {
    condition     = contains(["off", "parameters", "on"], var.payjp_demo_stage)
    error_message = "payjp_demo_stage must be off, parameters or on."
  }
}

variable "payjp_public_key" {
  description = "PAY.JP test public key (pk_test_) given to the API when payjp_demo_stage is on. Public; never a live key."
  type        = string
  default     = ""

  validation {
    condition     = var.payjp_public_key == "" ? var.payjp_demo_stage != "on" : can(regex("^pk_test_[A-Za-z0-9]+$", var.payjp_public_key))
    error_message = "payjp_public_key must be a PAY.JP test public key (pk_test_), and is required when payjp_demo_stage is on."
  }
}

variable "payjp_new_checkouts_enabled" {
  description = "Off drains PAY.JP: new checkouts are refused while open orders keep every other path. Used only when payjp_demo_stage is on."
  type        = bool
  default     = true
}

variable "payjp_secret_key" {
  description = "Ephemeral PAY.JP test secret key (sk_test_), supplied from a protected local source for an approved plan or apply while payjp_demo_stage is not off. Never commit, print or output this value."
  type        = string
  default     = null
  nullable    = true
  sensitive   = true
  ephemeral   = true

  validation {
    condition     = var.payjp_demo_stage == "off" ? var.payjp_secret_key == null : can(regex("^sk_test_[A-Za-z0-9]+$", var.payjp_secret_key))
    error_message = "payjp_secret_key must be a PAY.JP test secret key while payjp_demo_stage is not off, and unset while it is off."
  }
}

variable "payjp_secret_key_version" {
  description = "Non-secret version of the PAY.JP secret key write-only argument. Increment only with a new key."
  type        = number
  default     = 1

  validation {
    condition     = var.payjp_secret_key_version >= 1 && floor(var.payjp_secret_key_version) == var.payjp_secret_key_version
    error_message = "payjp_secret_key_version must be a positive integer."
  }
}

variable "payjp_webhook_token" {
  description = "Ephemeral PAY.JP webhook token (test mode, from the PAY.JP dashboard), supplied from a protected local source while payjp_demo_stage is not off. Never commit, print or output this value."
  type        = string
  default     = null
  nullable    = true
  sensitive   = true
  ephemeral   = true

  validation {
    condition = var.payjp_demo_stage == "off" ? var.payjp_webhook_token == null : (
      can(regex("^[^[:space:]]{16,}$", var.payjp_webhook_token)) && !can(regex("^(sk|pk)_", var.payjp_webhook_token))
    )
    error_message = "payjp_webhook_token must be the webhook token (at least 16 characters, no API key) while payjp_demo_stage is not off, and unset while it is off."
  }
}

variable "payjp_webhook_token_version" {
  description = "Non-secret version of the PAY.JP webhook token write-only argument. Increment only with a new token."
  type        = number
  default     = 1

  validation {
    condition     = var.payjp_webhook_token_version >= 1 && floor(var.payjp_webhook_token_version) == var.payjp_webhook_token_version
    error_message = "payjp_webhook_token_version must be a positive integer."
  }
}

variable "route53_public_hosted_zone_id" {
  description = "ID of the existing public Route 53 hosted zone for yoonec.dev. Supply this at runtime and never hardcode an account-specific value."
  type        = string

  validation {
    condition     = can(regex("^Z[A-Z0-9]+$", var.route53_public_hosted_zone_id))
    error_message = "route53_public_hosted_zone_id must be a non-blank Route 53 hosted zone ID beginning with Z."
  }
}

variable "origin_verify_token" {
  description = "High-entropy defense-in-depth token for the future CloudFront X-Origin-Verify header. Supply 32-128 URL-safe characters at runtime."
  type        = string
  sensitive   = true
  ephemeral   = true

  validation {
    condition     = can(regex("^[A-Za-z0-9_-]{32,128}$", var.origin_verify_token))
    error_message = "origin_verify_token must contain 32-128 URL-safe characters using only letters, digits, underscore, and hyphen."
  }
}

variable "origin_verify_token_version" {
  description = "Non-secret rotation version for the origin verification token write-only argument. Increment only with a new token."
  type        = number
  default     = 1

  validation {
    condition     = var.origin_verify_token_version >= 1 && floor(var.origin_verify_token_version) == var.origin_verify_token_version
    error_message = "origin_verify_token_version must be a positive integer."
  }
}

variable "cloudfront_origin_verify_token" {
  description = "Existing origin verification token supplied for the CloudFront header. Unlike the SSM write-only input, this sensitive value is persisted in saved plans and encrypted remote state."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[A-Za-z0-9_-]{32,128}$", var.cloudfront_origin_verify_token))
    error_message = "cloudfront_origin_verify_token must contain 32-128 URL-safe characters using only letters, digits, underscore, and hyphen."
  }
}
