package com.nagi4757.ec.api.integration

import com.fasterxml.jackson.module.kotlin.jacksonObjectMapper
import com.nagi4757.ec.api.ApiApplication
import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.checkout.application.CheckoutCommand
import com.nagi4757.ec.api.checkout.application.CheckoutCoordinator
import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.checkout.application.CheckoutReservationService
import com.nagi4757.ec.api.checkout.application.CheckoutSettlement
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckout
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.checkout.application.PaymentResultService
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.PaymentIdempotencyConflictException
import com.nagi4757.ec.api.common.error.PaymentMethodProviderMismatchException
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import com.nagi4757.ec.api.payment.application.PaymentGateway
import com.nagi4757.ec.api.payment.infra.MockPaymentGateway
import org.springframework.beans.factory.support.DefaultListableBeanFactory
import com.nagi4757.ec.api.order.domain.model.ShippingAddress
import com.nagi4757.ec.api.order.domain.repository.OrderRepository
import com.nagi4757.ec.api.payment.application.PaymentFlowCancelResult
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowPageResult
import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider
import com.nagi4757.ec.api.payment.domain.repository.PaymentAttemptRepository
import com.nagi4757.ec.api.payment.infra.payjp.PayjpPaymentFlowProvider
import com.nagi4757.ec.api.payment.infra.payjp.PayjpProperties
import com.nagi4757.ec.api.product.domain.model.Product
import com.nagi4757.ec.api.product.domain.repository.ProductRepository
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.BeforeEach
import org.junit.jupiter.api.Tag
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.junit.jupiter.api.extension.ExtendWith
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.beans.factory.config.BeanDefinitionCustomizer
import org.springframework.boot.builder.SpringApplicationBuilder
import org.springframework.boot.context.TypeExcludeFilter
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.test.context.TestComponent
import org.springframework.boot.test.context.TestConfiguration
import org.springframework.boot.test.system.CapturedOutput
import org.springframework.boot.test.system.OutputCaptureExtension
import org.springframework.boot.testcontainers.service.connection.ServiceConnection
import org.springframework.context.ApplicationContextInitializer
import org.springframework.context.ConfigurableApplicationContext
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Primary
import org.springframework.context.support.GenericApplicationContext
import org.springframework.core.type.classreading.MetadataReader
import org.springframework.core.type.classreading.MetadataReaderFactory
import org.springframework.dao.DataIntegrityViolationException
import org.springframework.http.HttpMethod
import org.springframework.http.HttpStatus
import org.springframework.http.MediaType
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.mock.http.client.MockClientHttpRequest
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.web.client.ExpectedCount.once
import org.springframework.test.web.client.MockRestServiceServer
import org.springframework.test.web.client.match.MockRestRequestMatchers.method
import org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo
import org.springframework.test.web.client.response.MockRestResponseCreators.withStatus
import org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess
import org.springframework.transaction.support.TransactionTemplate
import org.springframework.web.client.RestClient
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.MariaDBContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import java.util.UUID
import java.util.function.Supplier
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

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
        "app.payment.payjp.secret-key=" + "sk_" + "test_integrationdummy",
        // Some cases scan one attempt's flow list several times to test the paging
        // itself; the per-attempt scan limit has its own tests.
        "app.payment.payjp.limits.flow-scan-per-minute=1000"
    ]
)
@ActiveProfiles("integration-test")
@ExtendWith(OutputCaptureExtension::class)
class PaymentFlowCheckoutIntegrationTest @Autowired constructor(
    private val jdbcTemplate: JdbcTemplate,
    private val productRepository: ProductRepository,
    private val cartRepository: CartRepository,
    private val checkout: PaymentFlowCheckoutService,
    private val gatewayCheckout: CheckoutCoordinator,
    private val provider: ScriptedPaymentFlowProvider,
    private val reservationService: CheckoutReservationService,
    private val paymentResultService: PaymentResultService,
    private val settlement: CheckoutSettlement,
    private val paymentAttemptRepository: PaymentAttemptRepository,
    private val orderRepository: OrderRepository,
    private val limiter: ProviderCallLimiter,
    private val transactions: TransactionTemplate
) {
    @BeforeEach
    fun reset() = provider.reset()

    @Test
    fun `V16 stores the provider, defaults old rows to mock and refuses unknown values`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)

        assertThat(attemptRow(orderId)["provider"]).isEqualTo("payjp")
        assertThat(jdbcTemplate.queryForObject("SELECT DEFAULT(provider) FROM payment_attempts LIMIT 1", String::class.java))
            .isEqualTo("mock")
        assertThrows<DataIntegrityViolationException> {
            jdbcTemplate.update("UPDATE payment_attempts SET provider = 'other' WHERE order_id = ?", orderId)
        }
        assertThrows<DataIntegrityViolationException> {
            jdbcTemplate.update("UPDATE payment_attempts SET provider_request_state = 'OTHER' WHERE order_id = ?", orderId)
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
    fun `concurrent starts for one attempt send one create, and the others wait for its outcome`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        val release = CountDownLatch(1)
        provider.createGate = release
        val pool = Executors.newFixedThreadPool(3)
        try {
            val first = pool.submit<PaymentFlowCheckout> { checkout.start(command) }
            assertThat(provider.createEntered.await(10, TimeUnit.SECONDS)).isTrue()

            // The send is claimed: concurrent requests do not send the same key again.
            val others = List(2) { pool.submit<PaymentFlowCheckout> { checkout.start(command) } }
                .map { it.get(20, TimeUnit.SECONDS) }
            assertThat(others).allMatch { it is PaymentFlowCheckout.Pending }
            assertThat(provider.creates).hasSize(1)

            release.countDown()
            val handedOut = first.get(20, TimeUnit.SECONDS) as PaymentFlowCheckout.AwaitingPayment
            val later = checkout.start(command) as PaymentFlowCheckout.AwaitingPayment

            assertThat(later.paymentFlowId).isEqualTo(handedOut.paymentFlowId)
            assertThat(provider.creates).hasSize(1)
            assertThat(provider.flowCount()).isEqualTo(1)
            assertThat(attemptRow(requireNotNull(handedOut.order.id))["external_payment_id"])
                .isEqualTo(handedOut.paymentFlowId)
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
        assertThat(attemptRow(orderIdOf(command.idempotencyKey))["provider_request_state"]).isEqualTo("RESENDABLE")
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

        // Resendable by its answer, but the provider may no longer keep the key.
        assertThat(attemptRow(orderId)["provider_request_state"]).isEqualTo("RESENDABLE")
        assertThat(checkout.start(command)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        assertThat(provider.creates).hasSize(1)
        assertThat(stockOf(productId)).isEqualTo(4)

        cleanup(userId, productId)
    }

    @Test
    fun `a 500 blocks the create for good, and the same checkout key sends nothing again`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        val (service, payjp) = checkoutOverHttp()
        payjp.expect(once(), requestTo("$PAYJP/v2/payment_flows"))
            .andRespond(withStatus(HttpStatus.INTERNAL_SERVER_ERROR).body(errorJson(500, "internal_error")).contentType(MediaType.APPLICATION_JSON))
        // The status call may only look: one page of flows, with nothing of ours.
        payjp.expect(once(), requestTo("$PAYJP/v2/payment_flows?limit=100"))
            .andExpect(method(HttpMethod.GET))
            .andRespond(withSuccess("""{"object": "list", "has_more": false, "data": []}""", MediaType.APPLICATION_JSON))

        assertThat(service.start(command)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        val orderId = orderIdOf(command.idempotencyKey)
        val key = attemptRow(orderId)["provider_request_key"]

        // The customer presses again, twice; the status is checked. Nothing is sent.
        assertThat(service.start(command)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        assertThat(service.start(command)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        assertThat(service.refresh(userId, orderId)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)

        payjp.verify()
        assertThat(attemptRow(orderId)["provider_request_state"]).isEqualTo("BLOCKED")
        assertThat(attemptRow(orderId)["provider_request_key"]).isEqualTo(key)
        assertThat(attemptRow(orderId)["status"]).isEqualTo("PENDING")
        assertThat(stockOf(productId)).isEqualTo(4)

        cleanup(userId, productId)
    }

    @Test
    fun `idempotency_conflict blocks the create as well`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        val (service, payjp) = checkoutOverHttp()
        payjp.expect(once(), requestTo("$PAYJP/v2/payment_flows"))
            .andRespond(withStatus(HttpStatus.CONFLICT).body(errorJson(409, "idempotency_conflict")).contentType(MediaType.APPLICATION_JSON))

        assertThat(service.start(command)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        assertThat(service.start(command)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)

        payjp.verify()
        assertThat(attemptRow(orderIdOf(command.idempotencyKey))["provider_request_state"]).isEqualTo("BLOCKED")
        assertThat(stockOf(productId)).isEqualTo(4)

        cleanup(userId, productId)
    }

    @Test
    fun `a resendable answer keeps the same-key contract`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        val (service, payjp) = checkoutOverHttp()
        val keys = CopyOnWriteArrayList<String>()
        payjp.expect(once(), requestTo("$PAYJP/v2/payment_flows"))
            .andRespond { request ->
                keys += requireNotNull(request.headers.getFirst("Idempotency-Key"))
                withStatus(HttpStatus.SERVICE_UNAVAILABLE).createResponse(request)
            }
        payjp.expect(once(), requestTo("$PAYJP/v2/payment_flows"))
            .andRespond { request ->
                keys += requireNotNull(request.headers.getFirst("Idempotency-Key"))
                withSuccess(echoedFlowJson((request as MockClientHttpRequest).bodyAsString), MediaType.APPLICATION_JSON)
                    .createResponse(request)
            }

        assertThat(service.start(command)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        val orderId = orderIdOf(command.idempotencyKey)
        assertThat(attemptRow(orderId)["provider_request_state"]).isEqualTo("RESENDABLE")
        val started = service.start(command) as PaymentFlowCheckout.AwaitingPayment

        payjp.verify()
        assertThat(keys).hasSize(2)
        assertThat(keys.distinct()).containsExactly(attemptRow(orderId)["provider_request_key"] as String)
        assertThat(attemptRow(orderId)["external_payment_id"]).isEqualTo(started.paymentFlowId)

        cleanup(userId, productId)
    }

    @Test
    fun `concurrent requests neither send while one is in flight nor undo a block`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        val release = CountDownLatch(1)
        provider.createGate = release
        provider.nextCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        val pool = Executors.newFixedThreadPool(3)
        try {
            val first = pool.submit<PaymentFlowCheckout> { checkout.start(command) }
            assertThat(provider.createEntered.await(10, TimeUnit.SECONDS)).isTrue()
            val attemptId = (attemptRow(orderIdOf(command.idempotencyKey))["id"] as Number).toLong()

            val whileInFlight = List(2) { pool.submit<PaymentFlowCheckout> { checkout.start(command) } }
                .map { it.get(20, TimeUnit.SECONDS) }
            release.countDown()
            assertThat(first.get(20, TimeUnit.SECONDS)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
            assertThat(whileInFlight).allMatch { it is PaymentFlowCheckout.Pending }

            // A stale caller that still believes its own send may be repeated.
            paymentAttemptRepository.markProviderRequestResendable(attemptId)
            val afterwards = List(3) { pool.submit<PaymentFlowCheckout> { checkout.start(command) } }
                .map { it.get(20, TimeUnit.SECONDS) }

            assertThat(afterwards).allMatch { it is PaymentFlowCheckout.Pending }
            assertThat(provider.creates).hasSize(1)
            assertThat(attemptRow(orderIdOf(command.idempotencyKey))["provider_request_state"]).isEqualTo("BLOCKED")
            assertThat(stockOf(productId)).isEqualTo(4)
        } finally {
            pool.shutdownNow()
        }

        cleanup(userId, productId)
    }

    @Test
    fun `after a restart, a blocked create and a send that never recorded its answer stay unsent`() {
        val (blockedUser, blockedProduct) = customerWithCart(stock = 5, quantity = 1)
        val (crashedUser, crashedProduct) = customerWithCart(stock = 5, quantity = 1)
        val blocked = command(blockedUser)
        val crashed = command(crashedUser)
        provider.nextCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        checkout.start(blocked)
        // The process dies inside the provider call: no answer is ever recorded.
        provider.onCreate = { throw IllegalStateException("process stopped") }
        assertThrows<IllegalStateException> { checkout.start(crashed) }
        assertThat(attemptRow(orderIdOf(crashed.idempotencyKey))["provider_request_state"]).isEqualTo("SENT")

        restartedApplication().use { restarted ->
            val service = restarted.getBean(PaymentFlowCheckoutService::class.java)
            val restartedProvider = restarted.getBean(ScriptedPaymentFlowProvider::class.java)

            assertThat(service.start(blocked)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
            assertThat(service.start(crashed)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
            assertThat(restartedProvider.creates).isEmpty()
        }
        assertThat(attemptRow(orderIdOf(blocked.idempotencyKey))["provider_request_state"]).isEqualTo("BLOCKED")
        assertThat(attemptRow(orderIdOf(crashed.idempotencyKey))["provider_request_state"]).isEqualTo("SENT")

        cleanup(blockedUser, blockedProduct)
        cleanup(crashedUser, crashedProduct)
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
    fun `a new key with a mock method is refused before anything is reserved or sent`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)

        // A store built for the mock payment, against an API at PAY.JP (#195).
        val refused = assertThrows<PaymentMethodProviderMismatchException> {
            checkout.start(command.copy(paymentMethodId = "mock:success"))
        }
        assertThat(refused.errorCode).isEqualTo(ApiErrorCode.VALIDATION_FAILED)
        assertThat(refused.errorCode.status.value()).isEqualTo(400)
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM payment_attempts WHERE idempotency_key = ?",
            Int::class.java, command.idempotencyKey)).isZero()
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM orders WHERE user_id = ?", Int::class.java, userId))
            .isZero()
        assertThat(stockOf(productId)).isEqualTo(5)
        assertThat(provider.creates).isEmpty()
        assertThat(provider.gets).isEmpty()

        // Nothing was stored under the key: the PAY.JP method then starts the payment.
        val started = checkout.start(command) as PaymentFlowCheckout.AwaitingPayment
        assertThat(attemptRow(requireNotNull(started.order.id))["provider"]).isEqualTo("payjp")
        assertThat(provider.creates).hasSize(1)

        cleanup(userId, productId)
    }

    @Test
    fun `two accounts that send one key at the same time leave no key in the log`(output: CapturedOutput) {
        val (owner, ownersProduct) = customerWithCart(stock = 5, quantity = 1)
        val (other, othersProduct) = customerWithCart(stock = 5, quantity = 1)
        val command = command(owner)

        val refused = transactions.loseInsertRace(
            jdbcTemplate,
            "payment_attempts",
            first = { reservationService.reserve(command, PaymentProvider.PAYJP) },
            second = { runCatching { checkout.start(command.copy(userId = other)) }.exceptionOrNull() }
        )

        assertThat(refused).isInstanceOf(PaymentIdempotencyConflictException::class.java)
        assertThat(stockOf(othersProduct)).isEqualTo(5)
        assertThat(output).contains("was claimed concurrently").doesNotContain(command.idempotencyKey)

        cleanup(owner, ownersProduct)
        cleanup(other, othersProduct)
    }

    @Test
    fun `the gateway checkout refuses a key opened with the payment flow`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        val started = checkout.start(command) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)

        // As if the provider were switched back to the mock while this flow is open.
        val mockGateway = DefaultListableBeanFactory()
            .apply { registerSingleton("mockGateway", MockPaymentGateway()) }
            .getBeanProvider(PaymentGateway::class.java)
        val switchedBack = CheckoutCoordinator(reservationService, paymentResultService, settlement, paymentAttemptRepository, mockGateway)
        assertThrows<PaymentIdempotencyConflictException> { switchedBack.checkout(command) }
        // With PAY.JP configured there is no gateway, and the gateway checkout stops
        // before T1, so it reserves nothing.
        val (otherUser, otherProduct) = customerWithCart(stock = 5, quantity = 1)
        assertThrows<IllegalStateException> { gatewayCheckout.checkout(command(otherUser)) }
        assertThat(stockOf(otherProduct)).isEqualTo(5)
        cleanup(otherUser, otherProduct)

        assertThat(attemptRow(orderId)["status"]).isEqualTo("PENDING")
        assertThat(attemptRow(orderId)["external_payment_id"]).isEqualTo(started.paymentFlowId)
        assertThat(stockOf(productId)).isEqualTo(4)

        cleanup(userId, productId)
    }

    @Test
    fun `a flow whose create answer was lost is found by its create key and stored, without its secret`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        // The provider created the flow; what came back was a 500.
        provider.lostCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        assertThat(checkout.start(command)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        val orderId = orderIdOf(command.idempotencyKey)
        // Newer flows of other attempts push it to the third page.
        provider.flowPageSize = 1
        repeat(2) { provider.injectFlow(ScriptedFlow(provider.creates.single().copy(idempotencyKey = "ec-pa-other-$it"))) }

        val found = checkout.refresh(userId, orderId) as PaymentFlowCheckout.AwaitingPayment

        assertThat(found.clientSecret).describedAs("a status call never hands out the secret").isNull()
        assertThat(provider.flowListings.get()).isEqualTo(3)
        assertThat(attemptRow(orderId)["external_payment_id"]).isEqualTo(found.paymentFlowId)
        assertThat(provider.creates).hasSize(1)
        // The next start looks the stored flow up and hands it out; still no create.
        val resumed = checkout.start(command) as PaymentFlowCheckout.AwaitingPayment
        assertThat(resumed.paymentFlowId).isEqualTo(found.paymentFlowId)
        assertThat(resumed.clientSecret?.value).isEqualTo(provider.secretOf(found.paymentFlowId))
        assertThat(provider.creates).hasSize(1)

        cleanup(userId, productId)
    }

    @Test
    fun `a lost flow beyond the scanned pages is not found and nothing changes`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        provider.lostCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        checkout.start(command)
        val orderId = orderIdOf(command.idempotencyKey)
        provider.flowPageSize = 1
        repeat(3) { provider.injectFlow(ScriptedFlow(provider.creates.single().copy(idempotencyKey = "ec-pa-other-$it"))) }

        assertThat(checkout.refresh(userId, orderId)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)

        assertThat(provider.flowListings.get()).isEqualTo(3)
        assertThat(attemptRow(orderId)["external_payment_id"]).isNull()
        assertThat(attemptRow(orderId)["status"]).isEqualTo("PENDING")
        assertThat(stockOf(productId)).isEqualTo(4)

        cleanup(userId, productId)
    }

    @Test
    fun `two flows with the create key, or one that fails a check, are left for an operator`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        provider.lostCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        checkout.start(command)
        val orderId = orderIdOf(command.idempotencyKey)
        val lost = provider.creates.single()

        val twin = provider.injectFlow(ScriptedFlow(lost))
        assertThat(checkout.refresh(userId, orderId)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        assertThat(attemptRow(orderId)["external_payment_id"]).isNull()

        // Only one left, but its amount is not the attempt's.
        provider.tamper(twin) { it.copy(metadataRequestKey = "ec-pa-retired") }
        provider.tamper(provider.flowsCarrying(lost.idempotencyKey).single()) { it.copy(amount = 999) }
        assertThat(checkout.refresh(userId, orderId)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        assertThat(attemptRow(orderId)["external_payment_id"]).isNull()
        assertThat(attemptRow(orderId)["status"]).isEqualTo("PENDING")
        assertThat(stockOf(productId)).isEqualTo(4)

        cleanup(userId, productId)
    }

    @Test
    fun `a flow list that cannot be paged through adopts nothing`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        provider.lostCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        checkout.start(command)
        val orderId = orderIdOf(command.idempotencyKey)
        val lost = provider.flowsCarrying(provider.creates.single().idempotencyKey).single()
        provider.flowPageSize = 1
        provider.injectFlow(ScriptedFlow(provider.creates.single().copy(idempotencyKey = "ec-pa-other")))

        // The second page promises more but is empty.
        provider.flowPageOverride = { after -> if (after == null) null else PaymentFlowPageResult.Found(emptyList(), hasMore = true) }
        assertThat(checkout.refresh(userId, orderId)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        // The second page repeats the first.
        provider.flowPageOverride = { after -> if (after == null) null else provider.listFlowsUnscripted(null) }
        assertThat(checkout.refresh(userId, orderId)).isInstanceOf(PaymentFlowCheckout.Pending::class.java)

        assertThat(attemptRow(orderId)["external_payment_id"]).isNull()
        provider.flowPageOverride = { null }
        assertThat((checkout.refresh(userId, orderId) as PaymentFlowCheckout.AwaitingPayment).paymentFlowId).isEqualTo(lost)

        cleanup(userId, productId)
    }

    @Test
    fun `a create re-send refused after a lost answer closes the attempt, and its lost flow is never handed out`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        // The original created a flow; its answer was lost.
        provider.lostCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = true)
        checkout.start(command)
        val orderId = orderIdOf(command.idempotencyKey)
        provider.nextCreateAnswers += PaymentFlowCreateResult.Rejected("unauthorized")

        val closed = checkout.start(command) as PaymentFlowCheckout.Settled

        assertThat(closed.result.outcome).isEqualTo(CheckoutOutcome.FAILED)
        assertThat(stockOf(productId)).isEqualTo(5)
        assertThat((checkout.refresh(userId, orderId) as PaymentFlowCheckout.Settled).result.outcome)
            .isEqualTo(CheckoutOutcome.FAILED)
        assertThat(provider.flowListings.get()).isZero()
        assertThat(attemptRow(orderId)["external_payment_id"]).isNull()
        assertThat(provider.gets).isEmpty()

        cleanup(userId, productId)
    }

    @Test
    fun `a closed attempt is not reopened by a flow found later`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        provider.lostCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        checkout.start(command)
        val orderId = orderIdOf(command.idempotencyKey)
        // No flow is stored, so no secret can have left: the customer may close it.
        assertThat((checkout.cancel(userId, orderId) as PaymentFlowCheckout.Settled).result.outcome)
            .isEqualTo(CheckoutOutcome.FAILED)

        val after = checkout.refresh(userId, orderId) as PaymentFlowCheckout.Settled

        assertThat(after.result.outcome).isEqualTo(CheckoutOutcome.FAILED)
        assertThat(provider.flowListings.get()).isZero()
        assertThat(attemptRow(orderId)["external_payment_id"]).isNull()
        assertThat(stockOf(productId)).isEqualTo(5)

        cleanup(userId, productId)
    }

    @Test
    fun `resume hands the same flow out again, for its owner only, and pays it again after a decline`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)

        // A reload: the page has only the order id.
        val resumed = checkout.resume(userId, orderId) as PaymentFlowCheckout.AwaitingPayment
        assertThat(resumed.paymentFlowId).isEqualTo(started.paymentFlowId)
        assertThat(resumed.clientSecret?.value).isEqualTo(provider.secretOf(started.paymentFlowId))
        assertThrows<ResourceNotFoundException> { checkout.resume(newUser(), orderId) }

        // 3-D Secure failed; the flow takes another card.
        provider.setStatus(started.paymentFlowId, PaymentFlowStatus.REQUIRES_PAYMENT_METHOD)
        val again = checkout.resume(userId, orderId) as PaymentFlowCheckout.AwaitingPayment
        assertThat(again.paymentFlowId).isEqualTo(started.paymentFlowId)
        assertThat(again.clientSecret).isNotNull()
        assertThat(stockOf(productId)).isEqualTo(4)

        provider.setStatus(started.paymentFlowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        assertThat((checkout.resume(userId, orderId) as PaymentFlowCheckout.Settled).result.outcome)
            .isEqualTo(CheckoutOutcome.PAID)
        assertThat(provider.creates).hasSize(1)

        cleanup(userId, productId)
    }

    @Test
    fun `resume sends a create only when the send state allows it`() {
        val (userId, productId) = customerWithCart(stock = 5, quantity = 1)
        val command = command(userId)
        provider.nextCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = true)
        checkout.start(command)
        val orderId = orderIdOf(command.idempotencyKey)

        // Resendable: the same key again, and the flow is handed out.
        val resumed = checkout.resume(userId, orderId) as PaymentFlowCheckout.AwaitingPayment
        assertThat(provider.creates.map { it.idempotencyKey }.distinct()).hasSize(1)
        assertThat(resumed.clientSecret).isNotNull()

        // Blocked: nothing is sent.
        val (otherUser, otherProduct) = customerWithCart(stock = 5, quantity = 1)
        val other = command(otherUser)
        provider.nextCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        checkout.start(other)
        val sent = provider.creates.size
        assertThat(checkout.resume(otherUser, orderIdOf(other.idempotencyKey)))
            .isInstanceOf(PaymentFlowCheckout.Pending::class.java)
        assertThat(provider.creates).hasSize(sent)

        cleanup(userId, productId)
        cleanup(otherUser, otherProduct)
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

    /** The same service, talking HTTP to a stub of the PAY.JP API. */
    private fun checkoutOverHttp(): Pair<PaymentFlowCheckoutService, MockRestServiceServer> {
        val builder = RestClient.builder().baseUrl(PAYJP)
        val server = MockRestServiceServer.bindTo(builder).build()
        val service = PaymentFlowCheckoutService(
            reservationService,
            paymentResultService,
            settlement,
            paymentAttemptRepository,
            orderRepository,
            PayjpPaymentFlowProvider(builder.build(), liveMode = false),
            limiter,
            PayjpProperties()
        )
        return service to server
    }

    /** A flow as PAY.JP returns it, tied to the request by the metadata it was sent. */
    private fun echoedFlowJson(requestBody: String): String {
        val metadata = jacksonObjectMapper().readTree(requestBody)["metadata"]
        return """
            {
              "id": "pfw_http${UUID.randomUUID().toString().replace("-", "").take(24)}",
              "object": "payment_flow",
              "livemode": false,
              "amount": 1000,
              "amount_received": null,
              "currency": "jpy",
              "capture_method": "automatic",
              "status": "requires_payment_method",
              "client_secret": "pfw_http_secret_integration",
              "metadata": $metadata
            }
        """.trimIndent()
    }

    private fun errorJson(status: Int, code: String) = """{"status": $status, "code": "$code", "title": "t"}"""

    /**
     * A second application on the same database and Redis, as after a restart: new
     * beans, new connections, no memory of the first. Test configurations of other
     * test classes are left out of its component scan, as a test context does.
     */
    private fun restartedApplication(): ConfigurableApplicationContext =
        SpringApplicationBuilder(ApiApplication::class.java)
            .profiles("integration-test")
            .initializers(
                ApplicationContextInitializer<ConfigurableApplicationContext> { context ->
                    context.beanFactory.registerSingleton("excludeTestComponents", ExcludeTestComponents())
                    (context as GenericApplicationContext).apply {
                        registerBean(
                            ScriptedPaymentFlowProvider::class.java,
                            Supplier { ScriptedPaymentFlowProvider() },
                            BeanDefinitionCustomizer { it.isPrimary = true }
                        )
                    }
                }
            )
            // Command-line arguments outrank the profile's app.payment.provider=mock.
            .run(
                "--spring.datasource.url=${mariaDb.jdbcUrl}",
                "--spring.datasource.username=${mariaDb.username}",
                "--spring.datasource.password=${mariaDb.password}",
                "--spring.data.redis.host=${redis.host}",
                "--spring.data.redis.port=${redis.getMappedPort(6379)}",
                "--server.port=0",
                "--app.payment.provider=payjp",
                "--app.payment.payjp.secret-key=" + "sk_" + "test_integrationdummy"
            )

    private class ExcludeTestComponents : TypeExcludeFilter() {
        override fun match(reader: MetadataReader, factory: MetadataReaderFactory): Boolean =
            reader.annotationMetadata.hasAnnotation(TestComponent::class.java.name) ||
                reader.annotationMetadata.hasMetaAnnotation(TestComponent::class.java.name)
    }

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
        // No PaymentGateway: with PAY.JP none is bound, as on a developer machine.
        @Bean
        @Primary
        fun scriptedPaymentFlowProvider() = ScriptedPaymentFlowProvider()
    }

    companion object {
        private const val PAYJP = "https://api.pay.jp"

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
