package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.common.config.SecurityConfigPolicyTest
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ADMIN_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.context.ApplicationContext
import org.springframework.context.annotation.Import
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.get
import kotlin.test.assertNull

/**
 * The flag off (the default): no Cognito path exists, a Cognito token is just
 * an invalid legacy token, and the legacy tokens work as before. Only the flag
 * is off; the rest of the Cognito settings are present, as they may be in an
 * environment prepared ahead of the switch.
 */
@ActiveProfiles("test")
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.MOCK)
@AutoConfigureMockMvc
@Import(SecurityConfigPolicyTest.TestApiConfig::class)
class CognitoDisabledSecurityTest(
    @Autowired private val mockMvc: MockMvc,
    @Autowired private val jwtTokenProvider: JwtTokenProvider,
    @Autowired private val context: ApplicationContext
) {
    @Test
    fun `no Cognito authenticator exists with the flag off`() {
        assertNull(context.getBeanProvider(CognitoAuthenticator::class.java).ifAvailable)
    }

    @Test
    fun `a valid Cognito access token is unauthorized with the flag off`() {
        val token = tokens.sign(tokens.claims(clientId = ADMIN_CLIENT_ID, groups = listOf("admin")))

        mockMvc.get("/api/user/ping") { header("Authorization", "Bearer $token") }.andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("UNAUTHORIZED") }
        }
    }

    @Test
    fun `legacy tokens work as before with the flag off`() {
        mockMvc.get("/api/admin/ping") {
            header("Authorization", "Bearer ${jwtTokenProvider.createAccessToken(1L, "admin@example.test", "ADMIN")}")
        }.andExpect {
            status { isOk() }
            content { string("admin-ok") }
        }
    }

    companion object {
        private val tokens = CognitoTestTokens()

        @JvmStatic
        @DynamicPropertySource
        fun cognito(registry: DynamicPropertyRegistry) {
            registry.add("app.auth.cognito.enabled") { "false" }
            registry.add("app.auth.cognito.issuer") { ISSUER }
            registry.add("app.auth.cognito.jwk-set-uri") { tokens.jwkSetUri }
        }

        @JvmStatic
        @AfterAll
        fun stopJwks() = tokens.close()
    }
}
