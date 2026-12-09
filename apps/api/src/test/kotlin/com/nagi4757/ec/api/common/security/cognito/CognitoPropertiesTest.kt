package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ADMIN_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.STORE_CLIENT_ID
import com.nagi4757.ec.api.auth.application.UserIdentityService
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.mockito.Mockito.mock
import org.springframework.boot.test.context.runner.ApplicationContextRunner
import org.springframework.web.client.RestClient
import org.junit.jupiter.api.assertDoesNotThrow
import org.junit.jupiter.api.assertThrows
import kotlin.test.assertEquals

class CognitoPropertiesTest {
    private val contextRunner = ApplicationContextRunner()
        .withUserConfiguration(CognitoSecurityConfig::class.java)
        .withBean(UserIdentityService::class.java, { mock(UserIdentityService::class.java) })
        .withBean(RestClient.Builder::class.java, { RestClient.builder() })
        .withPropertyValues(
            "app.auth.cognito.enabled=true",
            "app.auth.cognito.issuer=$ISSUER",
            "app.auth.cognito.managed-login-url=${CognitoTestTokens.MANAGED_LOGIN_URL}",
            "app.auth.cognito.store-client-id=$STORE_CLIENT_ID",
            "app.auth.cognito.admin-client-id=$ADMIN_CLIENT_ID",
            "app.auth.cognito.jwk-set-uri=http://127.0.0.1:8099/jwks.json"
        )

    private val valid = CognitoProperties(
        enabled = true,
        issuer = ISSUER,
        managedLoginUrl = CognitoTestTokens.MANAGED_LOGIN_URL,
        storeClientId = STORE_CLIENT_ID,
        adminClientId = ADMIN_CLIENT_ID
    )

    @Test
    fun `a complete configuration is valid and reads the pool's own JWKS`() {
        assertDoesNotThrow { valid.validate(deployed = false) }
        assertEquals("$ISSUER/.well-known/jwks.json", valid.resolvedJwkSetUri)
        assertEquals("${CognitoTestTokens.MANAGED_LOGIN_URL}/oauth2/userInfo", valid.resolvedUserInfoUri)
    }

    @Test
    fun `UserInfo is called only on the pool's managed login domain in the issuer's region`() {
        listOf(
            "",
            "http://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com",
            "https://ec-portfolio-demo.auth.us-east-1.amazoncognito.com",
            "https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com/",
            "https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com.evil.example",
            "https://login.example.com",
            "https://-bad.auth.ap-northeast-1.amazoncognito.com"
        ).forEach { url ->
            assertThrows<IllegalStateException>(url) { valid.copy(managedLoginUrl = url).validate(deployed = false) }
        }
    }

    @Test
    fun `a test UserInfo override follows the JWKS override rules`() {
        val override = valid.copy(managedLoginUrl = "", userInfoUri = "http://127.0.0.1:8099/oauth2/userInfo")

        assertDoesNotThrow { override.validate(deployed = false) }
        assertEquals("http://127.0.0.1:8099/oauth2/userInfo", override.resolvedUserInfoUri)
        assertThrows<IllegalStateException> { override.validate(deployed = true) }
        assertThrows<IllegalStateException> { override.copy(userInfoUri = "https://userinfo.example/oauth2/userInfo").validate(deployed = false) }
    }

    @Test
    fun `the pool ID must belong to the issuer's region`() {
        assertThrows<IllegalStateException> {
            valid.copy(issuer = "https://cognito-idp.ap-northeast-1.amazonaws.com/us-east-1_TestPool1").validate(deployed = false)
        }
    }

    @Test
    fun `the start-up fails on a missing or malformed issuer`() {
        listOf(
            "",
            "http://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_TestPool1",
            "https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_TestPool1/",
            "https://evil.example/ap-northeast-1_TestPool1"
        ).forEach { issuer ->
            assertThrows<IllegalStateException>(issuer) { valid.copy(issuer = issuer).validate(deployed = false) }
        }
    }

    @Test
    fun `the start-up fails on missing or equal client IDs`() {
        assertThrows<IllegalStateException> { valid.copy(storeClientId = "").validate(deployed = false) }
        assertThrows<IllegalStateException> { valid.copy(adminClientId = "").validate(deployed = false) }
        assertThrows<IllegalStateException> { valid.copy(adminClientId = STORE_CLIENT_ID).validate(deployed = false) }
    }

    @Test
    fun `a deployed profile reads the pool's own JWKS and nothing else`() {
        assertDoesNotThrow { valid.validate(deployed = true) }
        assertThrows<IllegalStateException> { valid.copy(jwkSetUri = "http://127.0.0.1:8099/jwks.json").validate(deployed = true) }
        assertThrows<IllegalStateException> { valid.copy(jwkSetUri = "$ISSUER/.well-known/jwks.json").validate(deployed = true) }
    }

    @Test
    fun `a test JWKS override is accepted on the loopback address only`() {
        listOf("http://127.0.0.1:8099/jwks.json", "https://localhost:8443/jwks.json", "http://[::1]:8099/jwks.json")
            .forEach { uri -> assertDoesNotThrow(uri) { valid.copy(jwkSetUri = uri).validate(deployed = false) } }
        listOf(
            "https://jwks.example/jwks.json",
            "https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_OtherPool/.well-known/jwks.json",
            "http://127.0.0.1.example/jwks.json",
            "http://user@127.0.0.1:8099/jwks.json",
            "file:///tmp/jwks.json",
            "not a uri"
        ).forEach { uri ->
            assertThrows<IllegalStateException>(uri) { valid.copy(jwkSetUri = uri).validate(deployed = false) }
        }
    }

    @Test
    fun `the API does not start with a JWKS override under the demo or prod profile`() {
        listOf("demo", "prod").forEach { profile ->
            contextRunner.withInitializer { it.environment.setActiveProfiles(profile) }.run { context ->
                assertThat(context).hasFailed()
                assertThat(context.startupFailure).rootCause().hasMessageContaining("must not be set in a deployed profile")
            }
        }
        contextRunner.withInitializer { it.environment.setActiveProfiles("local") }.run { context ->
            assertThat(context).hasNotFailed().hasSingleBean(CognitoAuthenticator::class.java)
        }
    }
}
