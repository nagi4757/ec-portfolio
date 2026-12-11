package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ADMIN_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.STORE_CLIENT_ID
import com.nagi4757.ec.api.auth.application.UserIdentityService
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.mockito.Mockito.mock
import org.springframework.boot.test.context.runner.ApplicationContextRunner
import org.junit.jupiter.api.assertDoesNotThrow
import org.junit.jupiter.api.assertThrows
import kotlin.test.assertEquals

class CognitoPropertiesTest {
    private val contextRunner = ApplicationContextRunner()
        .withUserConfiguration(CognitoSecurityConfig::class.java)
        .withBean(UserIdentityService::class.java, { mock(UserIdentityService::class.java) })
        .withPropertyValues(
            "app.auth.cognito.enabled=true",
            "app.auth.cognito.issuer=$ISSUER",
            "app.auth.cognito.store-client-id=$STORE_CLIENT_ID",
            "app.auth.cognito.admin-client-id=$ADMIN_CLIENT_ID",
            "app.auth.cognito.jwk-set-uri=http://127.0.0.1:8099/jwks.json"
        )

    private val valid = CognitoProperties(
        enabled = true,
        issuer = ISSUER,
        storeClientId = STORE_CLIENT_ID,
        adminClientId = ADMIN_CLIENT_ID
    )

    @Test
    fun `a complete configuration is valid and reads the pool's own JWKS`() {
        assertDoesNotThrow { valid.validate(deployed = false) }
        assertEquals("$ISSUER/.well-known/jwks.json", valid.resolvedJwkSetUri)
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
