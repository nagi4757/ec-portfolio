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
 * @property jwkSetUri where the signing keys are read. Empty, as in every
 *   deployment, means the pool's own `<issuer>/.well-known/jwks.json`. Only
 *   tests set it: [validate] accepts it on the loopback address only, and never
 *   in a deployed profile.
 * @property managedLoginUrl the pool's managed login base URL,
 *   `https://<prefix>.auth.<region>.amazoncognito.com` (the Terraform output
 *   `cognito_managed_login_url`), in the issuer's region. The API calls only
 *   its `/oauth2/userInfo`.
 * @property userInfoUri a test override for that endpoint, with the same rules
 *   as [jwkSetUri].
 * @property audience the only `aud` value accepted when a token carries one;
 *   empty means a token with `aud` is rejected (Cognito access tokens carry none
 *   unless resource binding is used, which ADR-002 does not use).
 */
@ConfigurationProperties("app.auth.cognito")
data class CognitoProperties(
    val enabled: Boolean = false,
    val issuer: String = "",
    val jwkSetUri: String = "",
    val managedLoginUrl: String = "",
    val userInfoUri: String = "",
    val storeClientId: String = "",
    val adminClientId: String = "",
    val audience: String = ""
) {
    val resolvedJwkSetUri: String
        get() = jwkSetUri.ifBlank { "$issuer/.well-known/jwks.json" }

    val resolvedUserInfoUri: String
        get() = userInfoUri.ifBlank { "$managedLoginUrl/oauth2/userInfo" }

    /** @param deployed whether a deployed profile (`demo`, `prod`) is active. */
    fun validate(deployed: Boolean) {
        check(enabled) { "app.auth.cognito.enabled is false" }
        val region = ISSUER.matchEntire(issuer)?.groupValues?.get(1)
        check(region != null) {
            "app.auth.cognito.issuer must be https://cognito-idp.<region>.amazonaws.com/<user pool ID>"
        }
        check(CLIENT_ID.matches(storeClientId) && CLIENT_ID.matches(adminClientId)) {
            "app.auth.cognito.store-client-id and admin-client-id must be app client IDs"
        }
        check(storeClientId != adminClientId) {
            "the Store and Admin app client IDs must differ"
        }
        checkTestOverride("jwk-set-uri", jwkSetUri, deployed)
        if (userInfoUri.isBlank()) {
            check(MANAGED_LOGIN_URL.matchEntire(managedLoginUrl)?.groupValues?.get(1) == region) {
                "app.auth.cognito.managed-login-url must be https://<prefix>.auth.<issuer's region>.amazoncognito.com"
            }
        }
        checkTestOverride("user-info-uri", userInfoUri, deployed)
    }

    private fun checkTestOverride(name: String, value: String, deployed: Boolean) {
        if (value.isNotBlank()) {
            check(!deployed) { "app.auth.cognito.$name is for tests and must not be set in a deployed profile" }
            check(isLoopbackHttpUri(value)) { "app.auth.cognito.$name must be on the loopback address" }
        }
    }

    companion object {
        /** A test override: http or https on the loopback address, nothing else. */
        fun isLoopbackHttpUri(value: String): Boolean {
            val uri = runCatching { URI(value) }.getOrNull() ?: return false
            return uri.scheme in setOf("http", "https") && uri.host in LOOPBACK_HOSTS && uri.userInfo == null
        }

        /** The pool ID starts with the region of the endpoint (group 1). */
        private val ISSUER = Regex("""https://cognito-idp\.([a-z]{2}(?:-[a-z]+)+-\d)\.amazonaws\.com/\1_[A-Za-z0-9]+""")
        private val MANAGED_LOGIN_URL =
            Regex("""https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.auth\.([a-z]{2}(?:-[a-z]+)+-\d)\.amazoncognito\.com""")
        private val CLIENT_ID = Regex("""[A-Za-z0-9]{1,128}""")
        private val LOOPBACK_HOSTS = setOf("127.0.0.1", "localhost", "[::1]")
    }
}
