# Not secret: the pool ID, the issuer and the IDs of public clients appear in
# every token and in the frontends' sign-in redirects. The backend and the
# frontends read them in later changes.
output "cognito_user_pool_id" {
  description = "ID of the Demo Cognito user pool."
  value       = aws_cognito_user_pool.demo.id
}

output "cognito_issuer" {
  description = "Issuer of the Demo Cognito user pool's tokens: the exact iss the API accepts."
  value       = "https://${aws_cognito_user_pool.demo.endpoint}"
}

output "cognito_managed_login_url" {
  description = "Base URL of the managed login pages (prefix domain)."
  value       = "https://${aws_cognito_user_pool_domain.demo.domain}.auth.${local.aws_region}.amazoncognito.com"
}

output "cognito_app_client_ids" {
  description = "IDs of the Store and Admin public app clients."
  value = {
    for key, client in aws_cognito_user_pool_client.app : key => client.id
  }
}
