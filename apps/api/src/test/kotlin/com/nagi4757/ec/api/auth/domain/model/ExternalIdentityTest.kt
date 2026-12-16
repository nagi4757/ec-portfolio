package com.nagi4757.ec.api.auth.domain.model

import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertDoesNotThrow
import org.junit.jupiter.api.assertThrows

class ExternalIdentityTest {
    private val issuer = "https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_TestPool1"

    @Test
    fun `an identity is an issuer and a subject of visible ASCII up to 255 characters`() {
        assertDoesNotThrow { ExternalIdentity(issuer, "4f1c2b7e-0000-4000-8000-000000000001") }
        assertDoesNotThrow { ExternalIdentity(issuer, "s".repeat(255)) }
    }

    @Test
    fun `a blank, too long or non-ASCII value is refused`() {
        listOf("", " ", "s".repeat(256), "sübject", "with space").forEach { subject ->
            assertThrows<IllegalArgumentException>(subject) { ExternalIdentity(issuer, subject) }
        }
        assertThrows<IllegalArgumentException> { ExternalIdentity("", "subject") }
    }
}
