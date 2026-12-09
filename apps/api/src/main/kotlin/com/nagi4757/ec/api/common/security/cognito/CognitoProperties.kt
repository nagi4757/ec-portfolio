package com.nagi4757.ec.api.common.security.cognito

import org.springframework.boot.context.properties.ConfigurationProperties
import java.net.URI

/**
 * Amazon Cognito sign-in settings (ADR-002). Bound only when
 * `app.auth.cognito.enabled=true`; [validate] then fails the start-up on any
 * missing or malformed value, so the API never runs with a half-configured
 * Cognito path.
 *
 * @property issuer the user pool's issuer, compared exactly with `iss`.
 * @property jwkSetUri where the signing keys are read; empty means the pool's
 *   own `<issuer>/.well-known/jwks.json`. Only local tests set it.
 * @property audience the only `aud` value accepted when a token carries one;
 *   empty means a token with `aud` is rejected (Cognito access tokens carry none
 *   unless resource binding is used, which ADR-002 does not use).
 */
@ConfigurationProperties("app.auth.cognito")
data class CognitoProperties(
    val enabled: Boolean = false,
    val issuer: String = "",
    val jwkSetUri: String = "",
    val storeClientId: String = "",
    val adminClientId: String = "",
    val audience: String = ""
) {
    val resolvedJwkSetUri: String
        get() = jwkSetUri.ifBlank { "$issuer/.well-known/jwks.json" }

    fun validate() {
        check(enabled) { "app.auth.cognito.enabled is false" }
        check(ISSUER.matches(issuer)) {
            "app.auth.cognito.issuer must be https://cognito-idp.<region>.amazonaws.com/<user pool ID>"
        }
        check(CLIENT_ID.matches(storeClientId) && CLIENT_ID.matches(adminClientId)) {
            "app.auth.cognito.store-client-id and admin-client-id must be app client IDs"
        }
        check(storeClientId != adminClientId) {
            "the Store and Admin app client IDs must differ"
        }
        check(isAllowedJwkSetUri(resolvedJwkSetUri)) {
            "app.auth.cognito.jwk-set-uri must be https (http only on the loopback address, for tests)"
        }
    }

    private fun isAllowedJwkSetUri(value: String): Boolean {
        val uri = runCatching { URI(value) }.getOrNull() ?: return false
        return when (uri.scheme) {
            "https" -> !uri.host.isNullOrBlank()
            "http" -> uri.host in LOOPBACK_HOSTS
            else -> false
        }
    }

    private companion object {
        val ISSUER = Regex("""https://cognito-idp\.[a-z]{2}(-[a-z]+)+-\d\.amazonaws\.com/[a-z]{2}(-[a-z]+)+-\d_[A-Za-z0-9]+""")
        val CLIENT_ID = Regex("""[A-Za-z0-9]{1,128}""")
        val LOOPBACK_HOSTS = setOf("127.0.0.1", "localhost")
    }
}
