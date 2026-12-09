package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ADMIN_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.STORE_CLIENT_ID
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertDoesNotThrow
import org.junit.jupiter.api.assertThrows
import kotlin.test.assertEquals

class CognitoPropertiesTest {
    private val valid = CognitoProperties(
        enabled = true,
        issuer = ISSUER,
        storeClientId = STORE_CLIENT_ID,
        adminClientId = ADMIN_CLIENT_ID
    )

    @Test
    fun `a complete configuration is valid and reads the pool's own JWKS`() {
        assertDoesNotThrow { valid.validate() }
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
            assertThrows<IllegalStateException>(issuer) { valid.copy(issuer = issuer).validate() }
        }
    }

    @Test
    fun `the start-up fails on missing or equal client IDs`() {
        assertThrows<IllegalStateException> { valid.copy(storeClientId = "").validate() }
        assertThrows<IllegalStateException> { valid.copy(adminClientId = "").validate() }
        assertThrows<IllegalStateException> { valid.copy(adminClientId = STORE_CLIENT_ID).validate() }
    }

    @Test
    fun `the JWKS is read over https, or over http on the loopback address only`() {
        assertDoesNotThrow { valid.copy(jwkSetUri = "http://127.0.0.1:8099/jwks.json").validate() }
        assertThrows<IllegalStateException> { valid.copy(jwkSetUri = "http://jwks.example/jwks.json").validate() }
        assertThrows<IllegalStateException> { valid.copy(jwkSetUri = "file:///tmp/jwks.json").validate() }
    }
}
