package com.nagi4757.ec.api.common.security.cognito

import org.springframework.boot.web.client.RestTemplateBuilder
import org.springframework.security.oauth2.core.DelegatingOAuth2TokenValidator
import org.springframework.security.oauth2.core.OAuth2Error
import org.springframework.security.oauth2.core.OAuth2TokenValidator
import org.springframework.security.oauth2.core.OAuth2TokenValidatorResult
import org.springframework.security.oauth2.jose.jws.SignatureAlgorithm
import org.springframework.security.oauth2.jwt.Jwt
import org.springframework.security.oauth2.jwt.JwtDecoder
import org.springframework.security.oauth2.jwt.JwtIssuerValidator
import org.springframework.security.oauth2.jwt.JwtTimestampValidator
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder
import java.time.Duration

/**
 * Builds the decoder for Cognito access tokens (ADR-002, "Token validation").
 *
 * - Signature: RS256 only, with keys from the pool's JWKS. A token signed with
 *   any other algorithm, HS256 and `none` included, is rejected before its
 *   claims are read.
 * - `iss` equal to the pool's issuer; `exp` required; `exp` and `nbf` with at
 *   most 60 seconds of clock skew.
 * - `token_use = access`: ID tokens are rejected.
 * - `client_id` is the Store or the Admin app client.
 * - `scope` contains `openid`: tokens from the OAuth authorization code grant
 *   carry it; tokens from the SDK path (InitiateAuth) carry only
 *   `aws.cognito.signin.user.admin` and are rejected.
 * - `aud`: absent, or exactly the configured audience.
 */
object CognitoAccessTokenDecoder {
    const val CLIENT_ID_CLAIM = "client_id"
    const val GROUPS_CLAIM = "cognito:groups"
    const val ADMIN_GROUP = "admin"
    private const val TOKEN_USE_CLAIM = "token_use"
    private const val SCOPE_CLAIM = "scope"
    private const val REQUIRED_SCOPE = "openid"
    private val CLOCK_SKEW: Duration = Duration.ofSeconds(60)
    private val JWKS_TIMEOUT: Duration = Duration.ofSeconds(3)

    fun create(properties: CognitoProperties): JwtDecoder {
        val restOperations = RestTemplateBuilder()
            .connectTimeout(JWKS_TIMEOUT)
            .readTimeout(JWKS_TIMEOUT)
            .build()
        val decoder = NimbusJwtDecoder.withJwkSetUri(properties.resolvedJwkSetUri)
            .jwsAlgorithm(SignatureAlgorithm.RS256)
            .restOperations(restOperations)
            .build()
        decoder.setJwtValidator(validator(properties))
        return decoder
    }

    fun validator(properties: CognitoProperties): OAuth2TokenValidator<Jwt> {
        val clientIds = setOf(properties.storeClientId, properties.adminClientId)
        return DelegatingOAuth2TokenValidator(
            listOf(
                rule("exp is required") { it.expiresAt != null },
                JwtTimestampValidator(CLOCK_SKEW),
                JwtIssuerValidator(properties.issuer),
                rule("sub is required") { !it.subject.isNullOrBlank() },
                rule("token_use must be access") { it.getClaimAsString(TOKEN_USE_CLAIM) == "access" },
                rule("client_id is not a configured app client") {
                    it.getClaimAsString(CLIENT_ID_CLAIM) in clientIds
                },
                rule("scope must contain $REQUIRED_SCOPE") { jwt ->
                    jwt.getClaimAsString(SCOPE_CLAIM)?.split(' ')?.contains(REQUIRED_SCOPE) == true
                },
                rule("aud is not accepted") { jwt ->
                    val audience = jwt.audience.orEmpty()
                    audience.isEmpty() || (properties.audience.isNotBlank() && audience == listOf(properties.audience))
                }
            )
        )
    }

    private fun rule(description: String, accepts: (Jwt) -> Boolean) =
        OAuth2TokenValidator<Jwt> { jwt ->
            if (accepts(jwt)) {
                OAuth2TokenValidatorResult.success()
            } else {
                OAuth2TokenValidatorResult.failure(OAuth2Error("invalid_token", description, null))
            }
        }
}
