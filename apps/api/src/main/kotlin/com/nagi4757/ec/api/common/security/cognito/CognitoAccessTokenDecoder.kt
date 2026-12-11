package com.nagi4757.ec.api.common.security.cognito

import com.nimbusds.jose.JOSEObjectType
import com.nimbusds.jose.JWSAlgorithm
import com.nimbusds.jose.jwk.source.JWKSource
import com.nimbusds.jose.jwk.source.JWKSourceBuilder
import com.nimbusds.jose.proc.DefaultJOSEObjectTypeVerifier
import com.nimbusds.jose.proc.JWSVerificationKeySelector
import com.nimbusds.jose.proc.SecurityContext
import com.nimbusds.jose.util.DefaultResourceRetriever
import com.nimbusds.jwt.proc.DefaultJWTProcessor
import org.springframework.core.convert.converter.Converter
import org.springframework.security.oauth2.core.DelegatingOAuth2TokenValidator
import org.springframework.security.oauth2.core.OAuth2Error
import org.springframework.security.oauth2.core.OAuth2TokenValidator
import org.springframework.security.oauth2.core.OAuth2TokenValidatorResult
import org.springframework.security.oauth2.jwt.Jwt
import org.springframework.security.oauth2.jwt.JwtClaimNames
import org.springframework.security.oauth2.jwt.JwtDecoder
import org.springframework.security.oauth2.jwt.JwtIssuerValidator
import org.springframework.security.oauth2.jwt.JwtTimestampValidator
import org.springframework.security.oauth2.jwt.MappedJwtClaimSetConverter
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder
import java.net.URI
import java.time.Duration

/**
 * Builds the decoder for Cognito access tokens (ADR-002, "Token validation").
 *
 * - Signature: RS256 only, with keys from the pool's JWKS. A token signed with
 *   any other algorithm, HS256 and `none` included, is rejected before its
 *   claims are read.
 * - Claim types as Cognito issues them: `iss`, `sub`, `token_use`,
 *   `client_id` and `scope` are strings and `cognito:groups` a list of
 *   strings. Anything else is rejected rather than converted.
 * - `iss` equal to the pool's issuer; `exp` required; `exp` and `nbf` with at
 *   most 60 seconds of clock skew.
 * - `token_use = access`: ID tokens are rejected.
 * - `client_id` is the Store or the Admin app client.
 * - `scope` contains `openid`. Tokens from the SDK path (InitiateAuth, and the
 *   refresh of such a session) carry only `aws.cognito.signin.user.admin`, so
 *   this check refuses them. It does not prove that the authorization code was
 *   exchanged with PKCE: that is enforced by the app client and the frontend.
 * - `aud`: absent, or exactly the configured audience.
 *
 * Signing keys come from the JWKS through Nimbus' JWK source, configured here
 * rather than through `NimbusJwtDecoder.withJwkSetUri`, which turns its rate
 * limit off (Spring Security 6.5): there, every token with an unknown `kid`
 * fetches the JWKS again.
 * - The key set is cached for [JWKS_CACHE_TTL].
 * - A token whose `kid` is not in the cache fetches the set again, at most
 *   twice per [JWKS_MIN_REFRESH_INTERVAL]. A Cognito key rotation is therefore
 *   picked up on its first token, or within that interval if unknown key IDs
 *   used the allowance first. Beyond it, tokens with unknown key IDs are
 *   refused without any request, and the cached keys keep working.
 * - Each fetch has connect and read timeouts and a size limit. A failed fetch
 *   is not retried, and a key set is never used past its lifetime: when the
 *   JWKS cannot be read, every token that needs it is rejected (401).
 */
object CognitoAccessTokenDecoder {
    const val CLIENT_ID_CLAIM = "client_id"
    const val GROUPS_CLAIM = "cognito:groups"
    const val ADMIN_GROUP = "admin"
    private const val TOKEN_USE_CLAIM = "token_use"
    private const val SCOPE_CLAIM = "scope"
    private const val REQUIRED_SCOPE = "openid"
    private val STRING_CLAIMS = listOf(JwtClaimNames.ISS, JwtClaimNames.SUB, TOKEN_USE_CLAIM, CLIENT_ID_CLAIM, SCOPE_CLAIM)
    private val CLOCK_SKEW: Duration = Duration.ofSeconds(60)

    val JWKS_TIMEOUT: Duration = Duration.ofSeconds(3)
    val JWKS_CACHE_TTL: Duration = Duration.ofMinutes(5)
    val JWKS_MIN_REFRESH_INTERVAL: Duration = Duration.ofSeconds(30)
    private val JWKS_CACHE_REFRESH_TIMEOUT: Duration = Duration.ofSeconds(10)
    private const val JWKS_SIZE_LIMIT_BYTES = 50 * 1024

    fun create(properties: CognitoProperties): JwtDecoder {
        val processor = DefaultJWTProcessor<SecurityContext>().apply {
            // As Spring Security's default: `typ` absent or JWT.
            jwsTypeVerifier = DefaultJOSEObjectTypeVerifier(JOSEObjectType.JWT, null)
            jwsKeySelector = JWSVerificationKeySelector(JWSAlgorithm.RS256, jwkSource(properties.resolvedJwkSetUri))
            // The claims are validated by Spring Security (validator below).
            setJWTClaimsSetVerifier { _, _ -> }
        }
        return NimbusJwtDecoder(processor).apply {
            setClaimSetConverter(strictClaimTypes())
            setJwtValidator(validator(properties))
        }
    }

    private fun jwkSource(jwkSetUri: String): JWKSource<SecurityContext> {
        val timeout = JWKS_TIMEOUT.toMillis().toInt()
        return JWKSourceBuilder
            .create<SecurityContext>(URI(jwkSetUri).toURL(), DefaultResourceRetriever(timeout, timeout, JWKS_SIZE_LIMIT_BYTES))
            .cache(JWKS_CACHE_TTL.toMillis(), JWKS_CACHE_REFRESH_TIMEOUT.toMillis())
            .refreshAheadCache(false)
            .rateLimited(JWKS_MIN_REFRESH_INTERVAL.toMillis())
            .retrying(false)
            .outageTolerant(false)
            .build()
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

    /**
     * Spring Security's claim conversion turns a number into a string and a
     * single string into a one-element list. A signed token whose claims do not
     * have Cognito's types is rejected instead of being read that way. (Nimbus
     * itself already reads a numeric `sub` as text; `sub` is an opaque value
     * compared byte for byte, so that changes nothing.)
     */
    private fun strictClaimTypes(): Converter<Map<String, Any>, Map<String, Any>> {
        val defaults = MappedJwtClaimSetConverter.withDefaults(emptyMap())
        return Converter { claims ->
            STRING_CLAIMS.forEach { name ->
                require(claims[name].let { it == null || it is String }) { "$name must be a string" }
            }
            require(claims[GROUPS_CLAIM].let { it == null || (it is List<*> && it.all { group -> group is String }) }) {
                "$GROUPS_CLAIM must be a list of strings"
            }
            defaults.convert(claims)
        }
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
