package com.nagi4757.ec.api.integration

import com.fasterxml.jackson.databind.ObjectMapper
import com.fasterxml.jackson.databind.node.ObjectNode
import org.assertj.core.api.Assertions.assertThat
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
import org.springframework.test.web.servlet.post
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.MariaDBContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import java.util.UUID

/**
 * The legacy sign-in and sign-up do not tell an unauthenticated caller whether
 * an address is registered (#146): the answers below are the same, apart from
 * the time stamp and the correlation ID, with legacy sign-up closed.
 */
@Tag("integration")
@Testcontainers
@SpringBootTest
@ActiveProfiles("integration-test")
@AutoConfigureMockMvc
class LegacyAuthEnumerationIntegrationTest @Autowired constructor(
    private val mockMvc: MockMvc,
    private val jdbcTemplate: JdbcTemplate,
    private val objectMapper: ObjectMapper
) {
    private val emails = mutableListOf<String>()

    @AfterEach
    fun cleanup() {
        emails.forEach { jdbcTemplate.update("DELETE FROM users WHERE email = ?", it) }
        emails.clear()
    }

    @Test
    fun `an unknown address, a member without a password and a wrong password get the same answer`() {
        val legacy = user(PASSWORD_HASH)
        val cognitoOnly = user(passwordHash = null)
        val unknown = "unknown-${UUID.randomUUID()}@example.test".also { emails += it }

        val answers = listOf(unknown to PASSWORD, cognitoOnly to PASSWORD, legacy to "wrong password!")
            .map { (email, password) -> refusal(login(email, password), 401) }

        assertThat(answers.map { it.get("code").asText() }).containsOnly("INVALID_CREDENTIALS")
        assertThat(answers.distinct()).hasSize(1)
        // The right password still signs in.
        login(legacy, PASSWORD).andExpect { status { isOk() } }
    }

    @Test
    fun `closed sign-up gives a registered and a new address the same answer and creates nothing`() {
        val registered = user(PASSWORD_HASH)
        val fresh = "new-${UUID.randomUUID()}@example.test".also { emails += it }

        val answers = listOf(registered, fresh).map { refusal(signUp(it), 403) }

        assertThat(answers.map { it.get("code").asText() }).containsOnly("SIGN_UP_CLOSED")
        assertThat(answers.distinct()).hasSize(1)
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM users WHERE email = ?", Int::class.java, fresh))
            .isZero()
    }

    private fun refusal(result: org.springframework.test.web.servlet.ResultActionsDsl, status: Int): ObjectNode {
        val response = result.andExpect { status { isEqualTo(status) } }.andReturn().response
        return (objectMapper.readTree(response.contentAsString) as ObjectNode).apply {
            remove("timestamp")
            remove("correlationId")
        }
    }

    private fun login(email: String, password: String) = mockMvc.post("/api/public/auth/login") {
        contentType = MediaType.APPLICATION_JSON
        content = objectMapper.writeValueAsString(mapOf("email" to email, "password" to password))
    }

    private fun signUp(email: String) = mockMvc.post("/api/public/auth/signup") {
        contentType = MediaType.APPLICATION_JSON
        content = objectMapper.writeValueAsString(mapOf("email" to email, "password" to PASSWORD, "name" to "New"))
    }

    private fun user(passwordHash: String?): String {
        val email = "member-${UUID.randomUUID()}@example.test".also { emails += it }
        jdbcTemplate.update(
            "INSERT INTO users (email, password_hash, name, role) VALUES (?, ?, 'Member', 'USER')", email, passwordHash
        )
        return email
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

        @JvmStatic
        @DynamicPropertySource
        fun legacySignUpClosed(registry: DynamicPropertyRegistry) {
            registry.add("app.auth.legacy.signup-enabled") { "false" }
        }
    }
}
