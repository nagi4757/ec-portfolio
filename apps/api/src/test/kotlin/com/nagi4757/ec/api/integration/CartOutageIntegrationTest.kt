package com.nagi4757.ec.api.integration

import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.databind.ObjectMapper
import com.nagi4757.ec.api.cart.domain.model.CartItem
import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.cart.infra.dynamodb.DynamoDbCartRepository
import com.nagi4757.ec.api.checkout.application.CheckoutCommand
import com.nagi4757.ec.api.checkout.application.CheckoutCoordinator
import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.checkout.application.CheckoutReservationService
import com.nagi4757.ec.api.checkout.application.PaymentResultService
import com.nagi4757.ec.api.checkout.application.ReserveOutcome
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import com.nagi4757.ec.api.order.domain.model.ShippingAddress
import com.nagi4757.ec.api.payment.application.ChargePaymentResult
import com.nagi4757.ec.api.payment.application.ChargePaymentStatus
import com.nagi4757.ec.api.product.domain.model.Product
import com.nagi4757.ec.api.product.domain.repository.ProductRepository
import com.zaxxer.hikari.HikariDataSource
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.BeforeAll
import org.junit.jupiter.api.BeforeEach
import org.junit.jupiter.api.Tag
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.testcontainers.service.connection.ServiceConnection
import org.springframework.http.HttpMethod
import org.springframework.http.MediaType
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.mock.web.MockHttpServletResponse
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.request
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.MariaDBContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.StandardCopyOption
import java.time.Duration
import java.time.Instant
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlin.system.measureTimeMillis

/**
 * The API with its carts in DynamoDB, and what still works when the carts do not: the
 * credentials are missing or expired, or DynamoDB accepts connections and never answers.
 */
@Tag("integration")
@Testcontainers
@SpringBootTest(properties = ["app.cart.store=dynamodb", "app.aws.credentials=file"])
@AutoConfigureMockMvc
@ActiveProfiles("integration-test")
class CartOutageIntegrationTest @Autowired constructor(
    private val mockMvc: MockMvc,
    private val objectMapper: ObjectMapper,
    private val jdbcTemplate: JdbcTemplate,
    private val dataSource: HikariDataSource,
    private val productRepository: ProductRepository,
    private val cartRepository: CartRepository,
    private val checkoutCoordinator: CheckoutCoordinator,
    private val reservationService: CheckoutReservationService,
    private val paymentResultService: PaymentResultService,
    private val tokens: JwtTokenProvider
) {
    private data class Member(val id: Long, val email: String)

    @BeforeEach
    fun validCredentials() = writeCredentials()

    @Test
    fun `a member fills, changes and pays a cart in DynamoDB`() {
        assertThat(cartRepository).isInstanceOf(DynamoDbCartRepository::class.java)
        val member = newMember()
        val first = newProduct()
        val second = newProduct()

        assertThat(add(member, first, 2).status).isEqualTo(200)
        assertThat(json(add(member, second, 1))["totalQuantity"].intValue()).isEqualTo(3)
        call(HttpMethod.PATCH, "/api/user/cart/items/$first", member, """{"quantity":3}""")
        call(HttpMethod.DELETE, "/api/user/cart/items/$second", member)
        val cart = json(cart(member))
        assertThat(cart["items"].map { it["productId"].longValue() to it["quantity"].intValue() }).containsExactly(first to 3)

        assertThat(checkoutCoordinator.checkout(command(member)).outcome).isEqualTo(CheckoutOutcome.PAID)

        assertThat(json(cart(member))["items"]).isEmpty()
        assertThat(productRepository.findById(first)?.stockQuantity).isEqualTo(STOCK - 3)
    }

    @Test
    fun `without valid credentials only the cart fails, and a new file works without a restart`() {
        val member = newMember()
        val product = newProduct()
        add(member, product, 1)

        Files.delete(credentialsFile)
        assertCartUnavailable(cart(member))
        assertCartUnavailable(add(member, product, 1))
        assertOthersWork(member)
        writeCredentials(expiration = Instant.now().minusSeconds(1))
        assertCartUnavailable(cart(member))
        writeCredentials()

        assertThat(json(cart(member))["totalQuantity"].intValue()).isEqualTo(1)
    }

    @Test
    fun `while DynamoDB does not answer, more cart requests than database connections stop nothing else`() {
        val members = List(dataSource.maximumPoolSize * 3) { newMember() }
        val threads = Executors.newFixedThreadPool(members.size)
        withoutAnswersFromDynamoDb {
            val carts = members.map { member ->
                threads.submit<Long> { measureTimeMillis { assertCartUnavailable(cart(member)) } }
            }
            repeat(3) {
                assertThat(measureTimeMillis { assertOthersWork(members.first()) }).isLessThan(1_500)
            }
            assertThat(carts.count { !it.isDone }).describedAs("carts that waited during the checks above").isPositive()
            assertThat(carts.maxOf { it.get(20, TimeUnit.SECONDS) }).isLessThan(4_000)
        }
        threads.shutdownNow()

        assertThat(cart(members.first()).status).isEqualTo(200)
    }

    @Test
    fun `a checkout that cannot read the cart reserves nothing`() {
        val member = newMember()
        val product = newProduct()
        cartRepository.setQuantity(member.id, product, 2)
        val body = objectMapper.writeValueAsString(mapOf("shippingAddress" to ADDRESS, "paymentMethodId" to "mock:success"))

        withoutAnswersFromDynamoDb {
            assertCartUnavailable(call(HttpMethod.POST, "/api/user/checkout", member, body, "key-${UUID.randomUUID()}"))
        }

        assertThat(productRepository.findById(product)?.stockQuantity).isEqualTo(STOCK)
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM orders WHERE user_id = ?", Int::class.java, member.id)).isZero()
        assertThat(cartRepository.findAll(member.id)).containsExactly(CartItem(product, 2))
    }

    @Test
    fun `a paid order is confirmed although its cart lines cannot be removed`() {
        val member = newMember()
        val products = List(5) { newProduct() }
        products.forEach { cartRepository.setQuantity(member.id, it, 1) }
        val command = command(member)
        val reserved = reservationService.reserve(command) as ReserveOutcome.Reserved
        paymentResultService.record(
            reserved.reservation.paymentAttemptId, ChargePaymentResult(ChargePaymentStatus.SUCCESS, "external-${UUID.randomUUID()}")
        )

        val millis = withoutAnswersFromDynamoDb {
            measureTimeMillis { assertThat(checkoutCoordinator.checkout(command).outcome).isEqualTo(CheckoutOutcome.PAID) }
        }

        // One line waited for the storage; the other four did not.
        assertThat(millis).isLessThan(4_000)
        assertThat(cartRepository.findAll(member.id)).hasSize(5)
    }

    /** Signing in, the products, the orders and the readiness of the API. */
    private fun assertOthersWork(member: Member) {
        val signIn = """{"email":"${member.email}","password":"$PASSWORD"}"""
        assertThat(call(HttpMethod.POST, "/api/public/auth/login", null, signIn).status).isEqualTo(200)
        listOf("/api/public/products", "/actuator/health/readiness").forEach { assertThat(call(HttpMethod.GET, it, null).status).isEqualTo(200) }
        assertThat(call(HttpMethod.GET, "/api/user/orders", member).status).isEqualTo(200)
    }

    private fun assertCartUnavailable(response: MockHttpServletResponse) {
        assertThat(response.status to json(response)["code"].textValue()).isEqualTo(503 to "CART_UNAVAILABLE")
    }

    /** The container keeps its port open and answers nothing, like a network that drops packets after the connect. */
    private fun <T> withoutAnswersFromDynamoDb(action: () -> T): T {
        dynamoDb.dockerClient.pauseContainerCmd(dynamoDb.containerId).exec()
        try {
            return action()
        } finally {
            dynamoDb.dockerClient.unpauseContainerCmd(dynamoDb.containerId).exec()
        }
    }

    private fun cart(member: Member) = call(HttpMethod.GET, "/api/user/cart", member)

    private fun add(member: Member, productId: Long, quantity: Int) =
        call(HttpMethod.POST, "/api/user/cart/items", member, """{"productId":$productId,"quantity":$quantity}""")

    private fun call(
        method: HttpMethod,
        path: String,
        member: Member?,
        body: String? = null,
        idempotencyKey: String? = null
    ): MockHttpServletResponse = mockMvc.request(method, path) {
        member?.let { header("Authorization", "Bearer ${tokens.createAccessToken(it.id, it.email, "USER")}") }
        idempotencyKey?.let { header("Idempotency-Key", it) }
        body?.let {
            contentType = MediaType.APPLICATION_JSON
            content = it
        }
    }.andReturn().response

    private fun json(response: MockHttpServletResponse): JsonNode = objectMapper.readTree(response.getContentAsString(Charsets.UTF_8))

    private fun command(member: Member) = CheckoutCommand(member.id, ADDRESS, "mock:success", "cart-${UUID.randomUUID()}")

    private fun newMember(): Member {
        val email = "cart-${UUID.randomUUID()}@example.test"
        jdbcTemplate.update("INSERT INTO users (email, password_hash, name, role) VALUES (?, ?, 'Test', 'USER')", email, PASSWORD_HASH)
        return Member(requireNotNull(jdbcTemplate.queryForObject("SELECT id FROM users WHERE email = ?", Long::class.java, email)), email)
    }

    private fun newProduct(): Long = productRepository.create(Product(null, "cart-${UUID.randomUUID()}", 1_000, STOCK, null, null, true))

    companion object {
        private const val STOCK = 10
        private const val PASSWORD = "correct horse battery"
        private val PASSWORD_HASH: String = BCryptPasswordEncoder(4).encode(PASSWORD)
        private val ADDRESS = ShippingAddress("山田 太郎", "100-0001", "東京都", "千代田区", "千代田1-1", null, "0312345678")

        @Container
        @ServiceConnection
        @JvmField
        val mariaDb = MariaDBContainer<Nothing>("mariadb:10.11")

        @Container
        @ServiceConnection(name = "redis")
        @JvmField
        val redis = GenericContainer<Nothing>("redis:7").apply { withExposedPorts(6379) }

        @Container
        @JvmField
        val dynamoDb = LocalDynamoDb()

        private val credentialsFile: Path = Files.createTempDirectory("cart-credentials").resolve("credentials.json")

        /** Replaced as the host does it: a new file, then a rename. */
        private fun writeCredentials(expiration: Instant = Instant.now() + Duration.ofHours(1)) {
            val content = mapOf(
                "AccessKeyId" to "localtest", "SecretAccessKey" to "localtest-secret",
                "SessionToken" to "localtest-token", "Expiration" to expiration.toString()
            )
            val next = Files.writeString(credentialsFile.resolveSibling("next"), ObjectMapper().writeValueAsString(content))
            Files.move(next, credentialsFile, StandardCopyOption.ATOMIC_MOVE)
        }

        @JvmStatic
        @DynamicPropertySource
        fun dynamoDb(registry: DynamicPropertyRegistry) {
            // The API starts without this file; each test finds a valid one (validCredentials).
            check(!Files.exists(credentialsFile))
            registry.add("app.aws.credentials-file") { credentialsFile.toString() }
            registry.add("app.cart.dynamodb.table") { dynamoDb.settings.table }
            registry.add("app.cart.dynamodb.region") { dynamoDb.settings.region }
            registry.add("app.cart.dynamodb.endpoint") { dynamoDb.settings.endpoint }
        }

        @JvmStatic
        @BeforeAll
        fun createTable() = dynamoDb.createTable()

        @JvmStatic
        @AfterAll
        fun removeCredentials() {
            Files.deleteIfExists(credentialsFile)
            Files.deleteIfExists(credentialsFile.parent)
        }
    }
}
