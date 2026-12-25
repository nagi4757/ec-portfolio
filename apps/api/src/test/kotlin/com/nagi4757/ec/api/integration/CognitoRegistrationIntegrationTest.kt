package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.auth.application.UserIdentityService
import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.common.error.IdentityAlreadyLinkedException
import com.nagi4757.ec.api.common.security.cognito.CognitoAccountAccess
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ADMIN_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.STORE_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestUserInfo
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.Tag
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.junit.jupiter.api.extension.ExtendWith
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.test.system.CapturedOutput
import org.springframework.boot.test.system.OutputCaptureExtension
import org.springframework.boot.testcontainers.service.connection.ServiceConnection
import org.springframework.http.MediaType
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.get
import org.springframework.test.web.servlet.post
import org.springframework.transaction.support.TransactionTemplate
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.MariaDBContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Member registration and the email refresh end to end (V14, V15), with a
 * local JWKS and a local UserInfo endpoint standing in for Cognito. The real
 * Cognito answers are checked on the Demo once the user pool exists.
 */
@Tag("integration")
@Testcontainers
@SpringBootTest
@ActiveProfiles("integration-test")
@AutoConfigureMockMvc
@ExtendWith(OutputCaptureExtension::class)
class CognitoRegistrationIntegrationTest @Autowired constructor(
    private val mockMvc: MockMvc,
    private val jdbcTemplate: JdbcTemplate,
    private val userIdentityService: UserIdentityService,
    private val transactions: TransactionTemplate
) {
    private val emails = mutableListOf<String>()
    private val products = mutableListOf<Long>()

    @AfterEach
    fun cleanup() {
        emails.forEach { email ->
            jdbcTemplate.queryForList("SELECT id FROM users WHERE email = ?", Long::class.java, email).forEach { userId ->
                jdbcTemplate.update("DELETE FROM user_identities WHERE user_id = ?", userId)
                jdbcTemplate.update(
                    "DELETE FROM payment_attempts WHERE order_id IN (SELECT id FROM orders WHERE user_id = ?)", userId
                )
                jdbcTemplate.update(
                    "DELETE FROM order_items WHERE order_id IN (SELECT id FROM orders WHERE user_id = ?)", userId
                )
                jdbcTemplate.update("DELETE FROM orders WHERE user_id = ?", userId)
                jdbcTemplate.update("DELETE FROM users WHERE id = ?", userId)
            }
        }
        emails.clear()
        products.forEach { jdbcTemplate.update("DELETE FROM products WHERE id = ?", it) }
        products.clear()
    }

    @Test
    fun `a new member signs up, buys from the catalog and, signed in again, is the same member`() {
        val member = cognitoUser()
        val other = cognitoUser()
        val userId = register(member.token).andExpect { status { isCreated() } }.userId()
        register(other.token).andExpect { status { isCreated() } }
        val productId = newProduct(stock = 5)

        mockMvc.get("/api/public/products/$productId").andExpect { status { isOk() } }
        mockMvc.post("/api/user/cart/items") {
            header("Authorization", "Bearer ${member.token}")
            contentType = MediaType.APPLICATION_JSON
            content = """{"productId":$productId,"quantity":2}"""
        }.andExpect { status { is2xxSuccessful() } }
        val orderId = mockMvc.post("/api/user/checkout") {
            header("Authorization", "Bearer ${member.token}")
            header("Idempotency-Key", "journey-${UUID.randomUUID()}")
            contentType = MediaType.APPLICATION_JSON
            content = CHECKOUT_BODY
        }.andExpect {
            status { isCreated() }
            jsonPath("$.outcome") { value("PAID") }
        }.userId()

        assertThat(
            jdbcTemplate.queryForObject("SELECT user_id FROM orders WHERE id = ?", Long::class.java, orderId)
        ).isEqualTo(userId)
        assertThat(
            jdbcTemplate.queryForObject("SELECT stock_quantity FROM products WHERE id = ?", Int::class.java, productId)
        ).isEqualTo(3)
        mockMvc.get("/api/user/orders/$orderId") { header("Authorization", "Bearer ${member.token}") }
            .andExpect { status { isOk() } }
        mockMvc.get("/api/user/orders/$orderId") { header("Authorization", "Bearer ${other.token}") }
            .andExpect { status { isNotFound() } }

        // A later sign-in is a new token for the same identity: the same member, nothing registered twice.
        val again = tokens.sign(tokens.claims(subject = member.subject, clientId = STORE_CLIENT_ID))
        mockMvc.get("/api/user/auth/me") { header("Authorization", "Bearer $again") }
            .andExpect { status { isOk() } }
            .also { assertThat(it.userId()).isEqualTo(userId) }
        mockMvc.get("/api/user/orders/$orderId") { header("Authorization", "Bearer $again") }
            .andExpect { status { isOk() } }
        assertThat(identitiesOf(member.subject)).isEqualTo(1)
    }

    @Test
    fun `a verified Cognito user becomes a USER without a password, linked to its identity`() {
        val member = cognitoUser()

        val userId = register(member.token).andExpect {
            status { isCreated() }
            jsonPath("$.email") { value(member.email) }
            jsonPath("$.role") { value("USER") }
        }.userId()

        val row = jdbcTemplate.queryForMap("SELECT email, password_hash, name, role FROM users WHERE id = ?", userId)
        assertThat(row["email"]).isEqualTo(member.email)
        assertThat(row["password_hash"]).isNull()
        assertThat(row["name"]).isEqualTo("Member")
        assertThat(row["role"]).isEqualTo("USER")
        assertThat(userIdentityService.findLinkedUser(ExternalIdentity(ISSUER, member.subject))?.userId).isEqualTo(userId)
        mockMvc.get("/api/user/auth/me") { header("Authorization", "Bearer ${member.token}") }
            .andExpect { jsonPath("$.id") { value(userId) } }
    }

    @Test
    fun `the legacy sign-in refuses a member without a password`() {
        val member = cognitoUser()
        register(member.token).andExpect { status { isCreated() } }

        mockMvc.post("/api/public/auth/login") {
            contentType = MediaType.APPLICATION_JSON
            content = """{"email":"${member.email}","password":"any password at all"}"""
        }.andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("INVALID_CREDENTIALS") }
        }
    }

    @Test
    fun `registering again answers 200 with the same member`() {
        val member = cognitoUser()
        val first = register(member.token).andExpect { status { isCreated() } }.userId()

        val second = register(member.token).andExpect { status { isOk() } }.userId()

        assertThat(second).isEqualTo(first)
        assertThat(usersWithEmail(member.email)).isEqualTo(1)
    }

    @Test
    fun `concurrent registrations of one identity create exactly one member`() {
        val member = cognitoUser()
        val start = CountDownLatch(1)
        val pool = Executors.newFixedThreadPool(6)
        val results = try {
            (1..6).map {
                pool.submit<Pair<Int, Long>> {
                    start.await()
                    val result = register(member.token).andReturn()
                    result.response.status to result.userId()
                }
            }.also { start.countDown() }.map { it.get(30, TimeUnit.SECONDS) }
        } finally {
            pool.shutdownNow()
        }

        assertThat(results.count { it.first == 201 }).isEqualTo(1)
        assertThat(results.count { it.first == 200 }).isEqualTo(5)
        assertThat(results.map { it.second }.distinct()).hasSize(1)
        assertThat(usersWithEmail(member.email)).isEqualTo(1)
        assertThat(identitiesOf(member.subject)).isEqualTo(1)
    }

    @Test
    fun `the address of an existing member is refused and that member is neither linked nor changed`(output: CapturedOutput) {
        val legacyEmail = legacyUser()
        val before = jdbcTemplate.queryForMap("SELECT id, password_hash, name FROM users WHERE email = ?", legacyEmail)
        val member = cognitoUser(email = legacyEmail)

        register(member.token).andExpect {
            status { isConflict() }
            jsonPath("$.code") { value("EMAIL_ALREADY_EXISTS") }
        }

        assertThat(jdbcTemplate.queryForMap("SELECT id, password_hash, name FROM users WHERE email = ?", legacyEmail))
            .isEqualTo(before)
        assertThat(identitiesOf(member.subject)).isZero()
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM user_identities WHERE user_id = ?", Int::class.java, before["id"]))
            .isZero()
        assertThat(output).doesNotContain(legacyEmail)
    }

    @Test
    fun `a legacy sign-up that loses the race for an address is answered like one for a registered address`(output: CapturedOutput) {
        val email = "raced-${UUID.randomUUID()}@example.test".also { emails += it }

        val raced = transactions.loseInsertRace(
            jdbcTemplate,
            "users",
            first = {
                jdbcTemplate.update("INSERT INTO users (email, password_hash, name, role) VALUES (?, 'x', 'First', 'USER')", email)
            },
            second = { legacySignUp(email) }
        )

        assertThat(raced).isEqualTo(legacySignUp(email))
        assertThat(raced).startsWith("409 ").contains("EMAIL_ALREADY_EXISTS")
        assertThat(usersWithEmail(email)).isEqualTo(1)
        assertThat(output).doesNotContain(email)
    }

    @Test
    fun `an address that is not verified creates nothing`() {
        val member = cognitoUser(emailVerified = "false")

        register(member.token).andExpect {
            status { isForbidden() }
            jsonPath("$.code") { value("EMAIL_NOT_VERIFIED") }
        }

        assertThat(usersWithEmail(member.email)).isZero()
        assertThat(identitiesOf(member.subject)).isZero()
    }

    @Test
    fun `an Admin-client token cannot register`() {
        val member = cognitoUser(clientId = ADMIN_CLIENT_ID)

        register(member.token).andExpect { status { isUnauthorized() } }

        assertThat(usersWithEmail(member.email)).isZero()
    }

    @Test
    fun `a failed link rolls the new user back`() {
        val first = cognitoUser()
        register(first.token).andExpect { status { isCreated() } }
        val otherEmail = "rollback-${UUID.randomUUID()}@example.test".also { emails += it }

        assertThrows<IdentityAlreadyLinkedException> {
            userIdentityService.registerUser(otherEmail, "Other", ExternalIdentity(ISSUER, first.subject))
        }

        assertThat(usersWithEmail(otherEmail)).isZero()
    }

    @Test
    fun `a new member sees only its own orders`() {
        val owner = cognitoUser()
        val other = cognitoUser()
        val ownerId = register(owner.token).andExpect { status { isCreated() } }.userId()
        register(other.token).andExpect { status { isCreated() } }
        jdbcTemplate.update("INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'PENDING', 1000)", ownerId)
        val orderId = requireNotNull(
            jdbcTemplate.queryForObject("SELECT MAX(id) FROM orders WHERE user_id = ?", Long::class.java, ownerId)
        )

        mockMvc.get("/api/user/orders/$orderId") { header("Authorization", "Bearer ${other.token}") }
            .andExpect { status { isNotFound() } }
        mockMvc.get("/api/user/orders/$orderId") { header("Authorization", "Bearer ${owner.token}") }
            .andExpect { status { isOk() } }
    }

    @Test
    fun `the email refresh takes the new verified address and keeps the member, its identity and its orders`() {
        val member = cognitoUser()
        val userId = register(member.token).andExpect { status { isCreated() } }.userId()
        jdbcTemplate.update("INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'PENDING', 1000)", userId)
        val newEmail = "changed-${UUID.randomUUID()}@example.test".also { emails += it }
        userInfo.answer(member.subject, newEmail)

        emailSync(member.token).andExpect {
            status { isOk() }
            jsonPath("$.id") { value(userId) }
            jsonPath("$.email") { value(newEmail) }
        }

        assertThat(jdbcTemplate.queryForObject("SELECT email FROM users WHERE id = ?", String::class.java, userId)).isEqualTo(newEmail)
        assertThat(userIdentityService.findLinkedUser(ExternalIdentity(ISSUER, member.subject))?.userId).isEqualTo(userId)
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM orders WHERE user_id = ?", Int::class.java, userId)).isEqualTo(1)
    }

    @Test
    fun `the email refresh refuses an address of another member and changes nothing`() {
        val legacyEmail = legacyUser()
        val member = cognitoUser()
        val userId = register(member.token).andExpect { status { isCreated() } }.userId()
        userInfo.answer(member.subject, legacyEmail)

        emailSync(member.token).andExpect {
            status { isConflict() }
            jsonPath("$.code") { value("EMAIL_ALREADY_EXISTS") }
        }

        assertThat(jdbcTemplate.queryForObject("SELECT email FROM users WHERE id = ?", String::class.java, userId))
            .isEqualTo(member.email)
    }

    @Test
    fun `two members refreshing to the same address at once, one succeeds and the other is refused`() {
        val first = cognitoUser()
        val second = cognitoUser()
        register(first.token).andExpect { status { isCreated() } }
        register(second.token).andExpect { status { isCreated() } }
        val contested = "contested-${UUID.randomUUID()}@example.test".also { emails += it }
        userInfo.answer(first.subject, contested)
        userInfo.answer(second.subject, contested)
        val start = CountDownLatch(1)
        val pool = Executors.newFixedThreadPool(2)
        val statuses = try {
            listOf(first, second).map { member ->
                pool.submit<Int> {
                    start.await()
                    emailSync(member.token).andReturn().response.status
                }
            }.also { start.countDown() }.map { it.get(30, TimeUnit.SECONDS) }
        } finally {
            pool.shutdownNow()
        }

        assertThat(statuses).containsExactlyInAnyOrder(200, 409)
        assertThat(usersWithEmail(contested)).isEqualTo(1)
    }

    private data class CognitoUser(val subject: String, val email: String, val token: String)

    private fun cognitoUser(
        email: String = "member-${UUID.randomUUID()}@example.test",
        emailVerified: Any = "true",
        clientId: String = STORE_CLIENT_ID
    ): CognitoUser {
        val subject = UUID.randomUUID().toString()
        emails += email
        userInfo.answer(subject, email, emailVerified)
        return CognitoUser(subject, email, tokens.sign(tokens.claims(subject = subject, clientId = clientId)))
    }

    private fun legacyUser(): String {
        val email = "legacy-${UUID.randomUUID()}@example.test".also { emails += it }
        jdbcTemplate.update(
            "INSERT INTO users (email, password_hash, name, role) VALUES (?, '\$2a\$04\$test-only-hash', 'Legacy', 'USER')",
            email
        )
        return email
    }

    private fun register(token: String) =
        mockMvc.post(CognitoAccountAccess.REGISTRATION_PATH) {
            header("Authorization", "Bearer $token")
            contentType = MediaType.APPLICATION_JSON
            content = """{"name":"Member"}"""
        }

    /** The status and the body, without what differs between any two answers. */
    private fun legacySignUp(email: String): String =
        mockMvc.post("/api/public/auth/signup") {
            contentType = MediaType.APPLICATION_JSON
            content = """{"email":"$email","password":"any password at all","name":"Second"}"""
        }.andReturn().response.let { response ->
            "${response.status} " + response.contentAsString
                .replace(Regex("\"(timestamp|correlationId)\":\"[^\"]*\""), "")
        }

    private fun emailSync(token: String) =
        mockMvc.post(CognitoAccountAccess.EMAIL_SYNC_PATH) { header("Authorization", "Bearer $token") }

    private fun org.springframework.test.web.servlet.ResultActionsDsl.userId(): Long = andReturn().userId()

    private fun org.springframework.test.web.servlet.MvcResult.userId(): Long =
        Regex("\"id\"\\s*:\\s*(\\d+)").find(response.contentAsString)?.groupValues?.get(1)?.toLong() ?: -1

    private fun newProduct(stock: Int): Long {
        val name = "journey-${UUID.randomUUID()}"
        jdbcTemplate.update(
            "INSERT INTO products (name, price, stock_quantity, image_url, description) VALUES (?, 1000, ?, NULL, NULL)",
            name,
            stock
        )
        return requireNotNull(
            jdbcTemplate.queryForObject("SELECT id FROM products WHERE name = ?", Long::class.java, name)
        ).also { products += it }
    }

    private fun usersWithEmail(email: String): Int =
        requireNotNull(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM users WHERE email = ?", Int::class.java, email))

    private fun identitiesOf(subject: String): Int =
        requireNotNull(
            jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM user_identities WHERE issuer = ? AND subject = ?", Int::class.java, ISSUER, subject
            )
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

        private val CHECKOUT_BODY = """
            {"shippingAddress":{"recipientName":"山田 太郎","postalCode":"100-0001","prefecture":"東京都",
            "city":"千代田区","addressLine1":"千代田1-1","phoneNumber":"03-1234-5678"},"paymentMethodId":"mock:success"}
        """.trimIndent()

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
        }

        @JvmStatic
        @AfterAll
        fun stopStandIns() {
            userInfo.close()
            tokens.close()
        }
    }
}
