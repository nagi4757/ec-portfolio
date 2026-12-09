package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.auth.application.UserIdentityService
import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import com.nagi4757.ec.api.common.security.cognito.CognitoAccessTokenDecoder.ADMIN_GROUP
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ADMIN_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.STORE_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestUserInfo
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.Tag
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.testcontainers.service.connection.ServiceConnection
import org.springframework.http.MediaType
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.get
import org.springframework.test.web.servlet.post
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.MariaDBContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import java.util.UUID

/**
 * The Admin API with the Admin frontend on Cognito and legacy ADMIN off
 * (ADR-002, P2): a Cognito administrator needs the `ADMIN` role in the
 * database, the `admin` group and the Admin app client; a legacy `ADMIN`
 * sign-in or token is refused; legacy `USER` sign-in is unchanged. A local
 * JWKS stands in for Cognito.
 */
@Tag("integration")
@Testcontainers
@SpringBootTest
@ActiveProfiles("integration-test")
@AutoConfigureMockMvc
class CognitoAdminAccessIntegrationTest @Autowired constructor(
    private val mockMvc: MockMvc,
    private val jdbcTemplate: JdbcTemplate,
    private val userIdentityService: UserIdentityService,
    private val jwtTokenProvider: JwtTokenProvider
) {
    private val userIds = mutableListOf<Long>()

    @AfterEach
    fun cleanup() {
        userIds.forEach {
            jdbcTemplate.update("DELETE FROM user_identities WHERE user_id = ?", it)
            jdbcTemplate.update("DELETE FROM users WHERE id = ?", it)
        }
        userIds.clear()
    }

    @Test
    fun `a Cognito administrator reaches the Admin API through the Admin client and the admin group only`() {
        val subject = linkedUser(role = "ADMIN")

        adminOrders(cognito(subject, ADMIN_CLIENT_ID, listOf(ADMIN_GROUP))).andExpect { status { isOk() } }
        me(cognito(subject, ADMIN_CLIENT_ID, listOf(ADMIN_GROUP))).andExpect { jsonPath("$.role") { value("ADMIN") } }

        // The same person through the Store client, or without the group, is a USER.
        adminOrders(cognito(subject, STORE_CLIENT_ID, listOf(ADMIN_GROUP))).andExpect { status { isForbidden() } }
        adminOrders(cognito(subject, ADMIN_CLIENT_ID, groups = null)).andExpect { status { isForbidden() } }
        me(cognito(subject, STORE_CLIENT_ID, listOf(ADMIN_GROUP))).andExpect { jsonPath("$.role") { value("USER") } }
    }

    @Test
    fun `the admin group and the Admin client without the ADMIN role in the database are refused`() {
        val subject = linkedUser(role = "USER")

        adminOrders(cognito(subject, ADMIN_CLIENT_ID, listOf(ADMIN_GROUP))).andExpect { status { isForbidden() } }
    }

    @Test
    fun `with legacy ADMIN off, a legacy ADMIN token authenticates nothing and the legacy sign-in refuses it`() {
        val (adminId, adminEmail) = legacyUser(role = "ADMIN")
        val issuedBefore = jwtTokenProvider.createAccessToken(adminId, adminEmail, "ADMIN")

        adminOrders(issuedBefore).andExpect { status { isUnauthorized() } }
        mockMvc.get("/api/user/orders") { bearer(issuedBefore) }.andExpect { status { isUnauthorized() } }
        login(adminEmail).andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("INVALID_CREDENTIALS") }
        }
    }

    @Test
    fun `a legacy USER still signs in and uses the Store, and stays out of the Admin API`() {
        val (_, email) = legacyUser(role = "USER")
        val token = Regex("\"accessToken\"\\s*:\\s*\"([^\"]+)\"")
            .find(login(email).andExpect { status { isOk() } }.andReturn().response.contentAsString)!!
            .groupValues[1]

        mockMvc.get("/api/user/orders") { bearer(token) }.andExpect { status { isOk() } }
        adminOrders(token).andExpect { status { isForbidden() } }
    }

    private fun adminOrders(token: String) = mockMvc.get("/api/admin/orders") { bearer(token) }

    private fun me(token: String) = mockMvc.get("/api/user/auth/me") { bearer(token) }

    private fun login(email: String) = mockMvc.post("/api/public/auth/login") {
        contentType = MediaType.APPLICATION_JSON
        content = """{"email":"$email","password":"$PASSWORD"}"""
    }

    private fun org.springframework.test.web.servlet.MockHttpServletRequestDsl.bearer(token: String) {
        header("Authorization", "Bearer $token")
    }

    private fun cognito(subject: String, clientId: String, groups: List<String>?): String =
        tokens.sign(tokens.claims(subject = subject, clientId = clientId, groups = groups))

    private fun legacyUser(role: String): Pair<Long, String> {
        val email = "legacy-${UUID.randomUUID()}@example.test"
        jdbcTemplate.update(
            "INSERT INTO users (email, password_hash, name, role) VALUES (?, ?, 'Legacy', ?)", email, PASSWORD_HASH, role
        )
        val id = requireNotNull(jdbcTemplate.queryForObject("SELECT id FROM users WHERE email = ?", Long::class.java, email))
        userIds += id
        return id to email
    }

    private fun linkedUser(role: String): String {
        val (id, _) = legacyUser(role)
        val subject = UUID.randomUUID().toString()
        userIdentityService.link(id, ExternalIdentity(ISSUER, subject))
        return subject
    }

    companion object {
        private const val PASSWORD = "correct horse battery"
        private val PASSWORD_HASH: String = BCryptPasswordEncoder(4).encode(PASSWORD)

        @Container
        @ServiceConnection
        @JvmField
        val mariaDb = MariaDBContainer<Nothing>("mariadb:10.11")

        @Container
        @ServiceConnection(name = "redis")
        @JvmField
        val redis = GenericContainer<Nothing>("redis:7").apply {
            withExposedPorts(6379)
        }

        private val tokens = CognitoTestTokens()
        private val userInfo = CognitoTestUserInfo()

        @JvmStatic
        @DynamicPropertySource
        fun cognito(registry: DynamicPropertyRegistry) {
            registry.add("app.auth.cognito.enabled") { "true" }
            registry.add("app.auth.cognito.issuer") { ISSUER }
            registry.add("app.auth.cognito.jwk-set-uri") { tokens.jwkSetUri }
            registry.add("app.auth.cognito.user-info-uri") { userInfo.uri }
            registry.add("app.auth.cognito.store-client-id") { STORE_CLIENT_ID }
            registry.add("app.auth.cognito.admin-client-id") { ADMIN_CLIENT_ID }
            registry.add("app.auth.legacy.admin-enabled") { "false" }
        }

        @JvmStatic
        @AfterAll
        fun stopStandIns() {
            userInfo.close()
            tokens.close()
        }
    }
}
