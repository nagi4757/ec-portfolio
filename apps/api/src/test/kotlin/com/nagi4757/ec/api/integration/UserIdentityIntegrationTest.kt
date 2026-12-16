package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.auth.application.UserIdentityService
import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.IdentityAlreadyLinkedException
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ADMIN_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.STORE_CLIENT_ID
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.Tag
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.testcontainers.service.connection.ServiceConnection
import org.springframework.dao.DataIntegrityViolationException
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.get
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.MariaDBContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * user_identities on MariaDB (V14) and the Cognito path end to end, with the
 * flag on and a local JWKS. Real Cognito tokens are checked only after the
 * user pool exists.
 */
@Tag("integration")
@Testcontainers
@SpringBootTest
@ActiveProfiles("integration-test")
@AutoConfigureMockMvc
class UserIdentityIntegrationTest @Autowired constructor(
    private val userIdentityService: UserIdentityService,
    private val jdbcTemplate: JdbcTemplate,
    private val mockMvc: MockMvc
) {
    private val createdUsers = mutableListOf<Long>()

    @AfterEach
    fun cleanup() {
        createdUsers.forEach { userId ->
            jdbcTemplate.update("DELETE FROM user_identities WHERE user_id = ?", userId)
            jdbcTemplate.update("DELETE FROM orders WHERE user_id = ?", userId)
            jdbcTemplate.update("DELETE FROM users WHERE id = ?", userId)
        }
        createdUsers.clear()
    }

    @Test
    fun `V14 keys identities by issuer and subject, byte for byte, with a user foreign key`() {
        val uniqueKeys = jdbcTemplate.queryForList(
            """
            SELECT CONCAT(index_name, ':', GROUP_CONCAT(column_name ORDER BY seq_in_index))
            FROM information_schema.statistics
            WHERE table_schema = DATABASE() AND table_name = 'user_identities' AND non_unique = 0
            GROUP BY index_name
            ORDER BY index_name
            """.trimIndent(),
            String::class.java
        )
        assertThat(uniqueKeys).containsExactly(
            "PRIMARY:id",
            "uk_user_identities_issuer_subject:issuer,subject",
            "uk_user_identities_user_issuer:user_id,issuer"
        )
        val collations = jdbcTemplate.queryForList(
            """
            SELECT CONCAT(column_name, ':', collation_name)
            FROM information_schema.columns
            WHERE table_schema = DATABASE() AND table_name = 'user_identities' AND column_name IN ('issuer', 'subject')
            ORDER BY column_name
            """.trimIndent(),
            String::class.java
        )
        assertThat(collations).containsExactly("issuer:ascii_bin", "subject:ascii_bin")
        val foreignKey = jdbcTemplate.queryForObject(
            """
            SELECT CONCAT(column_name, '->', referenced_table_name, '.', referenced_column_name)
            FROM information_schema.key_column_usage
            WHERE table_schema = DATABASE() AND table_name = 'user_identities' AND referenced_table_name IS NOT NULL
            """.trimIndent(),
            String::class.java
        )
        assertThat(foreignKey).isEqualTo("user_id->users.id")
    }

    @Test
    fun `a linked identity resolves to the user as the database holds it`() {
        val userId = newUser(role = "ADMIN")
        val identity = identity()

        userIdentityService.link(userId, identity)

        val linked = requireNotNull(userIdentityService.findLinkedUser(identity))
        assertThat(linked.userId).isEqualTo(userId)
        assertThat(linked.role).isEqualTo(UserRole.ADMIN)
        assertThat(linked.email).isEqualTo(emailOf(userId))
    }

    @Test
    fun `an identity links to one user only and the first link stays`() {
        val first = newUser()
        val second = newUser()
        val identity = identity()
        userIdentityService.link(first, identity)

        assertThrows<IdentityAlreadyLinkedException> { userIdentityService.link(second, identity) }
        assertThrows<IdentityAlreadyLinkedException> { userIdentityService.link(first, identity) }

        assertThat(userIdentityService.findLinkedUser(identity)?.userId).isEqualTo(first)
        assertThat(identityCount(first) + identityCount(second)).isEqualTo(1)
    }

    @Test
    fun `a user has one identity per issuer and may have one at another issuer`() {
        val userId = newUser()
        userIdentityService.link(userId, identity())

        assertThrows<IdentityAlreadyLinkedException> { userIdentityService.link(userId, identity()) }
        userIdentityService.link(userId, identity(issuer = "https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_OtherPool"))

        assertThat(identityCount(userId)).isEqualTo(2)
    }

    @Test
    fun `subjects compare byte for byte`() {
        val userId = newUser()
        val subject = "4f1c2b7e-abcd-4000-8000-${UUID.randomUUID().toString().takeLast(12)}"
        userIdentityService.link(userId, ExternalIdentity(ISSUER, subject))

        assertThat(userIdentityService.findLinkedUser(ExternalIdentity(ISSUER, subject.uppercase()))).isNull()
        userIdentityService.link(newUser(), ExternalIdentity(ISSUER, subject.uppercase()))
    }

    @Test
    fun `a link to a missing user is USER_NOT_FOUND`() {
        val error = assertThrows<ResourceNotFoundException> { userIdentityService.link(Long.MAX_VALUE, identity()) }

        assertThat(error.errorCode).isEqualTo(ApiErrorCode.USER_NOT_FOUND)
    }

    @Test
    fun `the database refuses an identity of a user that does not exist`() {
        assertThrows<DataIntegrityViolationException> {
            jdbcTemplate.update(
                "INSERT INTO user_identities (user_id, issuer, subject) VALUES (?, ?, ?)",
                Long.MAX_VALUE, ISSUER, UUID.randomUUID().toString()
            )
        }
    }

    @Test
    fun `two concurrent links of one identity to two users, exactly one succeeds`() {
        val users = listOf(newUser(), newUser())
        val identity = identity()
        val start = CountDownLatch(1)
        val pool = Executors.newFixedThreadPool(2)
        try {
            val results = users.map { userId ->
                pool.submit<String> {
                    start.await()
                    try {
                        userIdentityService.link(userId, identity)
                        "linked"
                    } catch (e: IdentityAlreadyLinkedException) {
                        "refused"
                    }
                }
            }
            start.countDown()
            assertThat(results.map { it.get(30, TimeUnit.SECONDS) }).containsExactlyInAnyOrder("linked", "refused")
        } finally {
            pool.shutdownNow()
        }
        assertThat(users.sumOf { identityCount(it) }).isEqualTo(1)
    }

    @Test
    fun `a Cognito token of a linked identity signs in as that user`() {
        val userId = newUser()
        val subject = UUID.randomUUID().toString()
        userIdentityService.link(userId, ExternalIdentity(ISSUER, subject))

        mockMvc.get("/api/user/auth/me") {
            header("Authorization", "Bearer ${tokens.sign(tokens.claims(subject = subject))}")
        }.andExpect {
            status { isOk() }
            jsonPath("$.id") { value(userId) }
            jsonPath("$.email") { value(emailOf(userId)) }
        }
    }

    @Test
    fun `a matching email address never links or signs in an unlinked identity`() {
        val userId = newUser()
        val subject = UUID.randomUUID().toString()

        mockMvc.get("/api/user/auth/me") {
            header("Authorization", "Bearer ${tokens.sign(tokens.claims(subject = subject, email = emailOf(userId)))}")
        }.andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("IDENTITY_NOT_LINKED") }
        }
        assertThat(userIdentityService.findLinkedUser(ExternalIdentity(ISSUER, subject))).isNull()
        assertThat(identityCount(userId)).isZero()
    }

    @Test
    fun `a Cognito user cannot read another user's order and keeps their own`() {
        val owner = newUser()
        val other = newUser()
        val ownerSubject = UUID.randomUUID().toString()
        val otherSubject = UUID.randomUUID().toString()
        userIdentityService.link(owner, ExternalIdentity(ISSUER, ownerSubject))
        userIdentityService.link(other, ExternalIdentity(ISSUER, otherSubject))
        jdbcTemplate.update("INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'PENDING', 1000)", owner)
        val orderId = requireNotNull(
            jdbcTemplate.queryForObject("SELECT MAX(id) FROM orders WHERE user_id = ?", Long::class.java, owner)
        )

        mockMvc.get("/api/user/orders/$orderId") {
            header("Authorization", "Bearer ${tokens.sign(tokens.claims(subject = otherSubject))}")
        }.andExpect {
            status { isNotFound() }
            jsonPath("$.code") { value("ORDER_NOT_FOUND") }
        }
        mockMvc.get("/api/user/orders/$orderId") {
            header("Authorization", "Bearer ${tokens.sign(tokens.claims(subject = ownerSubject))}")
        }.andExpect {
            status { isOk() }
            jsonPath("$.id") { value(orderId) }
        }
    }

    private fun identity(issuer: String = ISSUER) = ExternalIdentity(issuer, UUID.randomUUID().toString())

    private fun newUser(role: String = "USER"): Long {
        val email = "identity-${UUID.randomUUID()}@example.test"
        jdbcTemplate.update(
            "INSERT INTO users (email, password_hash, name, role) VALUES (?, 'x', 'Test', ?)",
            email, role
        )
        val userId = requireNotNull(
            jdbcTemplate.queryForObject("SELECT id FROM users WHERE email = ?", Long::class.java, email)
        )
        createdUsers += userId
        return userId
    }

    private fun emailOf(userId: Long): String =
        requireNotNull(jdbcTemplate.queryForObject("SELECT email FROM users WHERE id = ?", String::class.java, userId))

    private fun identityCount(userId: Long): Int =
        requireNotNull(
            jdbcTemplate.queryForObject("SELECT COUNT(*) FROM user_identities WHERE user_id = ?", Int::class.java, userId)
        )

    companion object {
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

        @JvmStatic
        @DynamicPropertySource
        fun cognito(registry: DynamicPropertyRegistry) {
            registry.add("app.auth.cognito.enabled") { "true" }
            registry.add("app.auth.cognito.issuer") { ISSUER }
            registry.add("app.auth.cognito.jwk-set-uri") { tokens.jwkSetUri }
            registry.add("app.auth.cognito.managed-login-url") { CognitoTestTokens.MANAGED_LOGIN_URL }
            registry.add("app.auth.cognito.store-client-id") { STORE_CLIENT_ID }
            registry.add("app.auth.cognito.admin-client-id") { ADMIN_CLIENT_ID }
        }

        @JvmStatic
        @AfterAll
        fun stopJwks() = tokens.close()
    }
}
