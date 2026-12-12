package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.checkout.application.CheckoutCommand
import com.nagi4757.ec.api.checkout.application.CheckoutCoordinator
import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckout
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.common.error.PaymentIdempotencyConflictException
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import com.nagi4757.ec.api.order.domain.model.ShippingAddress
import com.nagi4757.ec.api.payment.application.ClientSecret
import com.nagi4757.ec.api.payment.application.CreatePaymentFlowRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowCancelResult
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowLookupResult
import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.PaymentFlowSnapshot
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
import com.nagi4757.ec.api.payment.application.PaymentGateway
import com.nagi4757.ec.api.payment.infra.MockPaymentGateway
import com.nagi4757.ec.api.product.domain.model.Product
import com.nagi4757.ec.api.product.domain.repository.ProductRepository
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.BeforeEach
import org.junit.jupiter.api.Tag
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.test.context.TestConfiguration
import org.springframework.boot.testcontainers.service.connection.ServiceConnection
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Primary
import org.springframework.dao.DataIntegrityViolationException
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.test.context.ActiveProfiles
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.MariaDBContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * The payment-flow checkout (ADR-004) against real MariaDB and Redis, with a scripted
 * provider in place of PAY.JP.
 *
 * The fences that matter here are database facts: the conditional writes that store a
 * flow id or close an attempt, the order transitions, and the stock. The races are
 * driven with latches inside the provider call, which is exactly where a real request
 * waits on the network.
 */
@Tag("integration")
@Testcontainers
@SpringBootTest(
    properties = [
        "app.payment.provider=payjp",
        // Shaped like a test key, valid for nothing; the provider bean is replaced.
        "app.payment.payjp.secret-key=" + "sk_" + "test_integrationdummy"
    ]
)
@ActiveProfiles("integration-test")
class PaymentFlowCheckoutIntegrationTest @Autowired constructor(
    private val jdbcTemplate: JdbcTemplate,
    private val productRepository: ProductRepository,
    private val cartRepository: CartRepository,
    private val checkout: PaymentFlowCheckoutService,
    private val gatewayCheckout: CheckoutCoordinator,
    private val provider: ScriptedPaymentFlowProvider
) {
    @BeforeEach
    fun reset() = provider.reset()

    @Test
    fun `V16 stores the provider, defaults old rows to mock and refuses an unknown provider`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)

        assertThat(attemptRow(orderId)["provider"]).isEqualTo("payjp")
        assertThat(jdbcTemplate.queryForObject("SELECT DEFAULT(provider) FROM payment_attempts LIMIT 1", String::class.java))
            .isEqualTo("mock")
        assertThrows<DataIntegrityViolationException> {
            jdbcTemplate.update("UPDATE payment_attempts SET provider = 'other' WHERE order_id = ?", orderId)
        }

        cleanup(userId, productId)
    }

    @Test
    fun `start records the create key before sending and hands the flow out once its id is stored`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 2)
        provider.onCreate = { request ->
            // What the database held while the request was on the wire.
            provider.seenAtSend += jdbcTemplate.queryForMap(
                "SELECT provider_request_key, provider_request_sent_at, external_payment_id FROM payment_attempts WHERE id = ?",
                request.paymentAttemptId
            )
        }

        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment

        val atSend = provider.seenAtSend.single()
        assertThat(atSend["provider_request_key"] as String).startsWith("ec-pa-")
        assertThat(atSend["provider_request_sent_at"]).isNotNull()
        assertThat(atSend["external_payment_id"]).isNull()
        val row = attemptRow(requireNotNull(started.order.id))
        assertThat(row["external_payment_id"]).isEqualTo(started.paymentFlowId)
        assertThat(row["status"]).isEqualTo("PENDING")
        assertThat(started.clientSecret?.value).isEqualTo(provider.secretOf(started.paymentFlowId))
        assertThat(stockOf(productId)).isEqualTo(3)

        cleanup(userId, productId)
    }

    @Test
    fun `a repeated start looks the stored flow up and never creates a second one`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)

        val first = checkout.start(command) as PaymentFlowCheckout.AwaitingPayment
        val second = checkout.start(command) as PaymentFlowCheckout.AwaitingPayment

        assertThat(second.paymentFlowId).isEqualTo(first.paymentFlowId)
        assertThat(second.clientSecret?.value).isEqualTo(first.clientSecret?.value)
        assertThat(provider.creates).hasSize(1)
        assertThat(provider.gets).containsExactly(first.paymentFlowId)

        cleanup(userId, productId)
    }

    @Test
    fun `concurrent starts for one attempt send one key and hand out only that flow`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        val release = CountDownLatch(1)
        provider.createGate = release
        val pool = Executors.newFixedThreadPool(2)
        try {
            val calls = List(2) { pool.submit<PaymentFlowCheckout> { checkout.start(command) } }
            // Both requests are inside the provider call, or one is still waiting for
            // the user lock behind the other; either way nothing is stored yet.
            assertThat(provider.createEntered.await(10, TimeUnit.SECONDS)).isTrue()
            release.countDown()
            val results = calls.map { it.get(20, TimeUnit.SECONDS) }

            val handedOut = results.filterIsInstance<PaymentFlowCheckout.AwaitingPayment>()
            assertThat(handedOut).hasSize(2)
            assertThat(handedOut.map { it.paymentFlowId }.distinct()).hasSize(1)
            assertThat(provider.creates.map { it.idempotencyKey }.distinct()).hasSize(1)
            assertThat(provider.flowCount()).isEqualTo(1)
            assertThat(attemptRow(requireNotNull(handedOut.first().order.id))["external_payment_id"])
                .isEqualTo(handedOut.first().paymentFlowId)
            assertThat(stockOf(productId)).isEqualTo(4)
        } finally {
            pool.shutdownNow()
        }

        cleanup(userId, productId)
    }

    @Test
    fun `a create answer that arrives after the attempt was closed is never handed out`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 2)
        val command = command(userId)
        val release = CountDownLatch(1)
        provider.createGate = release
        val pool = Executors.newSingleThreadExecutor()
        try {
            val late = pool.submit<PaymentFlowCheckout> { checkout.start(command) }
            assertThat(provider.createEntered.await(10, TimeUnit.SECONDS)).isTrue()
            val orderId = orderIdOf(command.idempotencyKey)

            // The customer gives up while the create is still on the wire. No flow is
            // stored, so no secret can have left: the attempt closes outright.
            val cancelled = checkout.cancel(userId, orderId) as PaymentFlowCheckout.Settled
            assertThat(cancelled.result.outcome).isEqualTo(CheckoutOutcome.FAILED)
            assertThat(stockOf(productId)).isEqualTo(5)

            release.countDown()
            val result = late.get(20, TimeUnit.SECONDS)

            assertThat(result).isInstanceOf(PaymentFlowCheckout.Settled::class.java)
            assertThat(attemptRow(orderId)["external_payment_id"]).isNull()
            assertThat(attemptRow(orderId)["status"]).isEqualTo("FAILED")
            assertThat(provider.cancels).hasSize(1)
            assertThat(provider.statusOf(provider.cancels.single())).isEqualTo(PaymentFlowStatus.CANCELED)
            assertThat(stockOf(productId)).isEqualTo(5)
        } finally {
            pool.shutdownNow()
        }

        cleanup(userId, productId)
    }

    @Test
    fun `refresh settles a succeeded flow from the server lookup, once`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 2)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)
        provider.setStatus(started.paymentFlowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 2_000)

        val first = checkout.refresh(userId, orderId) as PaymentFlowCheckout.Settled
        val second = checkout.refresh(userId, orderId) as PaymentFlowCheckout.Settled

        assertThat(first.result.outcome).isEqualTo(CheckoutOutcome.PAID)
        assertThat(second.result.outcome).isEqualTo(CheckoutOutcome.PAID)
        assertThat(orderStatus(orderId)).isEqualTo("PENDING")
        assertThat(attemptRow(orderId)["status"]).isEqualTo("SUCCESS")
        assertThat(stockOf(productId)).isEqualTo(3)
        assertThat(cartRepository.findAll(userId)).isEmpty()

        cleanup(userId, productId)
    }

    @Test
    fun `an unsettled flow, requires_payment_method included, keeps the order and its stock`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)

        listOf(
            PaymentFlowStatus.REQUIRES_PAYMENT_METHOD,
            PaymentFlowStatus.REQUIRES_ACTION,
            PaymentFlowStatus.PROCESSING,
            PaymentFlowStatus.REQUIRES_CAPTURE,
            PaymentFlowStatus.UNKNOWN
        ).forEach { status ->
            provider.setStatus(started.paymentFlowId, status)
            val result = checkout.refresh(userId, orderId)
            if (status.isPayableInBrowser()) {
                result as PaymentFlowCheckout.AwaitingPayment
                assertThat(result.clientSecret).describedAs("a status lookup never carries the secret").isNull()
            } else {
                assertThat(result).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
            }
            assertThat(orderStatus(orderId)).isEqualTo("PAYMENT_PENDING")
            assertThat(attemptRow(orderId)["status"]).isEqualTo("PENDING")
            assertThat(stockOf(productId)).isEqualTo(4)
        }

        cleanup(userId, productId)
    }

    @Test
    fun `a flow that fails the server checks changes nothing`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)

        listOf<(ScriptedFlow) -> ScriptedFlow>(
            { it.copy(status = PaymentFlowStatus.SUCCEEDED, amountReceived = 999) },
            { it.copy(status = PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000, liveMode = true) },
            { it.copy(status = PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000, amount = 1) },
            { it.copy(status = PaymentFlowStatus.CANCELED, metadataRequestKey = "ec-pa-from-another-database") }
        ).forEach { tamper ->
            // Each case starts from the flow as created, so it fails exactly one check.
            provider.tamper(started.paymentFlowId) { tamper(ScriptedFlow(it.request)) }
            assertThat(checkout.refresh(userId, orderId)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
            assertThat(attemptRow(orderId)["status"]).isEqualTo("PENDING")
            assertThat(orderStatus(orderId)).isEqualTo("PAYMENT_PENDING")
            assertThat(stockOf(productId)).isEqualTo(4)
        }

        cleanup(userId, productId)
    }

    @Test
    fun `cancel returns the stock only when the lookup shows the flow canceled`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 2)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)

        val result = checkout.cancel(userId, orderId) as PaymentFlowCheckout.Settled

        assertThat(result.result.outcome).isEqualTo(CheckoutOutcome.FAILED)
        assertThat(provider.cancels).containsExactly(started.paymentFlowId)
        assertThat(orderStatus(orderId)).isEqualTo("CANCELLED")
        assertThat(attemptRow(orderId)["status"]).isEqualTo("FAILED")
        assertThat(stockOf(productId)).isEqualTo(5)

        cleanup(userId, productId)
    }

    @Test
    fun `cancel records a payment that completed first and keeps the stock sold`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 2)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)
        // The browser's confirm won the race: the cancel is refused, the flow is paid.
        provider.setStatus(started.paymentFlowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 2_000)

        val result = checkout.cancel(userId, orderId) as PaymentFlowCheckout.Settled

        assertThat(result.result.outcome).isEqualTo(CheckoutOutcome.PAID)
        assertThat(orderStatus(orderId)).isEqualTo("PENDING")
        assertThat(attemptRow(orderId)["status"]).isEqualTo("SUCCESS")
        assertThat(stockOf(productId)).isEqualTo(3)

        cleanup(userId, productId)
    }

    @Test
    fun `cancel whose answer cannot be confirmed keeps everything held`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)
        provider.setStatus(started.paymentFlowId, PaymentFlowStatus.REQUIRES_ACTION)
        provider.cancelAnswer = PaymentFlowCancelResult.UNKNOWN
        provider.lookupAvailable = false

        assertThat(checkout.cancel(userId, orderId)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        assertThat(orderStatus(orderId)).isEqualTo("PAYMENT_PENDING")
        assertThat(attemptRow(orderId)["status"]).isEqualTo("PENDING")
        assertThat(stockOf(productId)).isEqualTo(4)

        cleanup(userId, productId)
    }

    @Test
    fun `an unknown create keeps the stock and is re-sent with the same key`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        provider.nextCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = true)

        assertThat(checkout.start(command)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        assertThat(stockOf(productId)).isEqualTo(4)
        val retried = checkout.start(command) as PaymentFlowCheckout.AwaitingPayment

        assertThat(provider.creates.map { it.idempotencyKey }.distinct()).hasSize(1)
        assertThat(provider.creates).hasSize(2)
        assertThat(attemptRow(requireNotNull(retried.order.id))["external_payment_id"]).isEqualTo(retried.paymentFlowId)

        cleanup(userId, productId)
    }

    @Test
    fun `past the resend window nothing is sent and the stock stays held`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        provider.nextCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = true)
        checkout.start(command)
        val orderId = orderIdOf(command.idempotencyKey)
        jdbcTemplate.update(
            "UPDATE payment_attempts SET provider_request_sent_at = CURRENT_TIMESTAMP(6) - INTERVAL 24 HOUR WHERE order_id = ?",
            orderId
        )

        assertThat(checkout.start(command)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        assertThat(provider.creates).hasSize(1)
        assertThat(stockOf(productId)).isEqualTo(4)

        cleanup(userId, productId)
    }

    @Test
    fun `a refused create closes the attempt and returns the stock`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        provider.nextCreateAnswers += PaymentFlowCreateResult.Rejected("invalid_param")

        val result = checkout.start(command) as PaymentFlowCheckout.Settled

        assertThat(result.result.outcome).isEqualTo(CheckoutOutcome.FAILED)
        assertThat(attemptRow(orderIdOf(command.idempotencyKey))["status"]).isEqualTo("FAILED")
        assertThat(stockOf(productId)).isEqualTo(5)

        cleanup(userId, productId)
    }

    @Test
    fun `the gateway checkout refuses a key opened with the payment flow`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        val started = checkout.start(command) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)

        // As if the provider were switched back to the mock while this flow is open.
        assertThrows<PaymentIdempotencyConflictException> { gatewayCheckout.checkout(command) }
        assertThat(attemptRow(orderId)["status"]).isEqualTo("PENDING")
        assertThat(attemptRow(orderId)["external_payment_id"]).isEqualTo(started.paymentFlowId)
        assertThat(stockOf(productId)).isEqualTo(4)

        cleanup(userId, productId)
    }

    @Test
    fun `another customer's order is not found`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val otherUser = newUser()

        assertThrows<ResourceNotFoundException> { checkout.refresh(otherUser, requireNotNull(started.order.id)) }
        assertThrows<ResourceNotFoundException> { checkout.cancel(otherUser, requireNotNull(started.order.id)) }
        assertThat(provider.cancels).isEmpty()

        jdbcTemplate.update("DELETE FROM users WHERE id = ?", otherUser)
        cleanup(userId, productId)
    }

    // --- helpers -----------------------------------------------------------------

    private fun customerWithCart(stock: Int, quantity: Int): Pair<Long, Long> {
        val userId = newUser()
        val productId = productRepository.create(
            Product(
                id = null,
                name = "payment-flow-${UUID.randomUUID()}",
                price = 1_000L,
                stockQuantity = stock,
                imageUrl = null,
                description = null,
                active = true
            )
        )
        cartRepository.increment(userId, productId, quantity)
        return userId to productId
    }

    private fun command(userId: Long) = CheckoutCommand(
        userId = userId,
        shippingAddress = SHIPPING_ADDRESS,
        paymentMethodId = "payjp",
        idempotencyKey = "checkout-${UUID.randomUUID()}"
    )

    private fun orderIdOf(idempotencyKey: String): Long = requireNotNull(
        jdbcTemplate.queryForObject(
            "SELECT order_id FROM payment_attempts WHERE idempotency_key = ?",
            Long::class.java,
            idempotencyKey
        )
    )

    private fun attemptRow(orderId: Long): Map<String, Any?> =
        jdbcTemplate.queryForMap("SELECT * FROM payment_attempts WHERE order_id = ?", orderId)

    private fun orderStatus(orderId: Long): String? =
        jdbcTemplate.queryForObject("SELECT status FROM orders WHERE id = ?", String::class.java, orderId)

    private fun stockOf(productId: Long): Int? =
        jdbcTemplate.queryForObject("SELECT stock_quantity FROM products WHERE id = ?", Int::class.java, productId)

    private fun newUser(): Long {
        jdbcTemplate.update(
            "INSERT INTO users (email, password_hash, name, role) VALUES (?, 'x', 'Test', 'USER')",
            "payment-flow-${UUID.randomUUID()}@example.test"
        )
        return requireNotNull(jdbcTemplate.queryForObject("SELECT LAST_INSERT_ID()", Long::class.java))
    }

    private fun cleanup(userId: Long, productId: Long) {
        cartRepository.clear(userId)
        jdbcTemplate.update(
            "DELETE FROM payment_attempts WHERE order_id IN (SELECT id FROM orders WHERE user_id = ?)",
            userId
        )
        jdbcTemplate.update(
            "DELETE FROM order_items WHERE order_id IN (SELECT id FROM orders WHERE user_id = ?)",
            userId
        )
        jdbcTemplate.update("DELETE FROM orders WHERE user_id = ?", userId)
        jdbcTemplate.update("DELETE FROM users WHERE id = ?", userId)
        jdbcTemplate.update("DELETE FROM products WHERE id = ?", productId)
    }

    @TestConfiguration
    class Providers {
        @Bean
        @Primary
        fun scriptedPaymentFlowProvider() = ScriptedPaymentFlowProvider()

        /** Refunds are the next step; the existing refund path keeps its mock here. */
        @Bean
        fun refundGateway(): PaymentGateway = MockPaymentGateway()
    }

    companion object {
        private val SHIPPING_ADDRESS = ShippingAddress(
            recipientName = "山田 太郎",
            postalCode = "100-0001",
            prefecture = "東京都",
            city = "千代田区",
            addressLine1 = "千代田1-1",
            addressLine2 = null,
            phoneNumber = "03-1234-5678"
        )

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
    }
}

data class ScriptedFlow(
    val request: CreatePaymentFlowRequest,
    val status: PaymentFlowStatus = PaymentFlowStatus.REQUIRES_PAYMENT_METHOD,
    val amount: Long = request.amountJpy,
    val amountReceived: Long? = null,
    val liveMode: Boolean = false,
    val metadataRequestKey: String = request.idempotencyKey
)

/**
 * A provider that behaves like PAY.JP did in test mode: the same key replays the same
 * flow, a cancel moves an unsettled flow to canceled and is refused otherwise, and a
 * lookup returns the flow with its client secret.
 */
class ScriptedPaymentFlowProvider : PaymentFlowProvider {
    override val liveMode = false

    val creates = CopyOnWriteArrayList<CreatePaymentFlowRequest>()
    val gets = CopyOnWriteArrayList<String>()
    val cancels = CopyOnWriteArrayList<String>()
    val seenAtSend = CopyOnWriteArrayList<Map<String, Any?>>()
    val nextCreateAnswers = CopyOnWriteArrayList<PaymentFlowCreateResult>()

    @Volatile var onCreate: (CreatePaymentFlowRequest) -> Unit = {}
    @Volatile var createGate: CountDownLatch? = null
    @Volatile var createEntered = CountDownLatch(1)
    @Volatile var cancelAnswer: PaymentFlowCancelResult? = null
    @Volatile var lookupAvailable = true

    private val flows = ConcurrentHashMap<String, ScriptedFlow>()
    private val flowByKey = ConcurrentHashMap<String, String>()
    private val sequence = AtomicInteger()

    fun reset() {
        creates.clear(); gets.clear(); cancels.clear(); seenAtSend.clear(); nextCreateAnswers.clear()
        onCreate = {}; createGate = null; createEntered = CountDownLatch(1)
        cancelAnswer = null; lookupAvailable = true
        flows.clear(); flowByKey.clear()
    }

    fun flowCount() = flows.size
    fun statusOf(id: String) = flows.getValue(id).status
    fun secretOf(id: String) = "${id}_secret_scripted"
    fun setStatus(id: String, status: PaymentFlowStatus, amountReceived: Long? = null) =
        tamper(id) { it.copy(status = status, amountReceived = amountReceived) }
    fun tamper(id: String, change: (ScriptedFlow) -> ScriptedFlow) {
        flows.computeIfPresent(id) { _, flow -> change(flow) }
    }

    override fun create(request: CreatePaymentFlowRequest): PaymentFlowCreateResult {
        creates += request
        onCreate(request)
        createEntered.countDown()
        createGate?.let { check(it.await(15, TimeUnit.SECONDS)) { "the test never released the create" } }
        if (nextCreateAnswers.isNotEmpty()) return nextCreateAnswers.removeAt(0)
        val id = flowByKey.computeIfAbsent(request.idempotencyKey) {
            "pfw_scripted${sequence.incrementAndGet()}".also { flows[it] = ScriptedFlow(request) }
        }
        return PaymentFlowCreateResult.Created(snapshot(id))
    }

    override fun get(paymentFlowId: String): PaymentFlowLookupResult {
        gets += paymentFlowId
        if (!lookupAvailable || !flows.containsKey(paymentFlowId)) return PaymentFlowLookupResult.Unavailable
        return PaymentFlowLookupResult.Found(snapshot(paymentFlowId))
    }

    override fun cancel(paymentFlowId: String, idempotencyKey: String): PaymentFlowCancelResult {
        cancels += paymentFlowId
        cancelAnswer?.let { return it }
        val flow = flows[paymentFlowId] ?: return PaymentFlowCancelResult.REFUSED
        if (flow.status == PaymentFlowStatus.SUCCEEDED || flow.status == PaymentFlowStatus.CANCELED) {
            return PaymentFlowCancelResult.REFUSED
        }
        flows[paymentFlowId] = flow.copy(status = PaymentFlowStatus.CANCELED)
        return PaymentFlowCancelResult.ACCEPTED
    }

    private fun snapshot(id: String): PaymentFlowSnapshot {
        val flow = flows.getValue(id)
        return PaymentFlowSnapshot(
            id = id,
            liveMode = flow.liveMode,
            amount = flow.amount,
            amountReceived = flow.amountReceived,
            currency = "jpy",
            captureMethod = "automatic",
            status = flow.status,
            metadataOrderId = flow.request.orderId.toString(),
            metadataPaymentAttemptId = flow.request.paymentAttemptId.toString(),
            metadataRequestKey = flow.metadataRequestKey,
            clientSecret = ClientSecret(secretOf(id))
        )
    }
}
