package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.ApiApplication
import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.checkout.application.CheckoutCommand
import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckout
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.common.error.NewPaymentsSuspendedException
import com.nagi4757.ec.api.common.error.TooManyRequestsException
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import com.nagi4757.ec.api.order.domain.model.ShippingAddress
import com.nagi4757.ec.api.payment.application.CreatePaymentFlowRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowCancelResult
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
import com.nagi4757.ec.api.payment.application.ProviderCallLimit
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import com.nagi4757.ec.api.payment.application.ProviderRefundCreateResult
import com.nagi4757.ec.api.payment.application.ProviderRefundStatus
import com.nagi4757.ec.api.payment.infra.payjp.PayjpProperties
import com.nagi4757.ec.api.payment.infra.payjp.RedisProviderCallLimiter
import com.nagi4757.ec.api.product.domain.model.Product
import com.nagi4757.ec.api.product.domain.repository.ProductRepository
import com.nagi4757.ec.api.reconciliation.application.PayjpEventProcessor
import com.nagi4757.ec.api.reconciliation.application.PayjpWebhookReceiver
import com.nagi4757.ec.api.reconciliation.application.ReconciliationJobs
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEventStatus
import com.nagi4757.ec.api.reconciliation.domain.repository.OpenPayjpAttempts
import com.nagi4757.ec.api.reconciliation.domain.repository.ReconciliationQueue
import com.nagi4757.ec.api.reconciliation.domain.repository.WebhookEventRepository
import com.nagi4757.ec.api.refund.application.RefundCommand
import com.nagi4757.ec.api.refund.application.RefundCoordinator
import com.nagi4757.ec.api.refund.application.RefundOutcome
import com.nagi4757.ec.api.refund.application.RefundReconcileCommand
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
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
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
import org.springframework.data.redis.core.RedisCallback
import org.springframework.data.redis.core.StringRedisTemplate
import org.springframework.http.MediaType
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.ResultActionsDsl
import org.springframework.test.web.servlet.post
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.MariaDBContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.function.Supplier

/**
 * Webhook receipt, the durable inbox, the automatic reconciliation and the provider
 * call limits (ADR-004 B5 / B7) against real MariaDB and Redis, with a scripted
 * provider in place of PAY.JP.
 *
 * The jobs are not scheduled in tests; each case runs them itself. The limiter's
 * clock is the test's: every case starts in a fresh minute, so windows are exact.
 */
@Tag("integration")
@Testcontainers
@ExtendWith(OutputCaptureExtension::class)
@AutoConfigureMockMvc
@SpringBootTest(
    properties = [
        "app.payment.provider=payjp",
        // Shaped like a test key, valid for nothing; the provider bean is replaced.
        "app.payment.payjp.secret-key=" + "sk_" + "test_integrationdummy",
        "app.payment.payjp.webhook-token=" + PayjpWebhookReconciliationIntegrationTest.TOKEN
    ]
)
@ActiveProfiles("integration-test")
class PayjpWebhookReconciliationIntegrationTest @Autowired constructor(
    private val mockMvc: MockMvc,
    private val jdbcTemplate: JdbcTemplate,
    private val redisTemplate: StringRedisTemplate,
    private val productRepository: ProductRepository,
    private val cartRepository: CartRepository,
    private val checkout: PaymentFlowCheckoutService,
    private val refunds: RefundCoordinator,
    private val jobs: ReconciliationJobs,
    private val processor: PayjpEventProcessor,
    private val inbox: WebhookEventRepository,
    private val queue: ReconciliationQueue,
    private val limiter: ProviderCallLimiter,
    private val properties: PayjpProperties,
    private val provider: ScriptedPaymentFlowProvider,
    private val clock: MutableClock,
    private val tokens: JwtTokenProvider
) {
    @BeforeEach
    fun reset() {
        provider.reset()
        clock.advance(Duration.ofMinutes(1))
        redisTemplate.delete(PAUSE_KEY)
        // This class owns its database: start every case without other cases' rows,
        // which the jobs would otherwise pick up.
        listOf("payjp_webhook_events", "refund_attempts", "payment_attempts", "order_items", "orders")
            .forEach { jdbcTemplate.update("DELETE FROM $it") }
    }

    // --- receipt ---------------------------------------------------------------------

    @Test
    fun `a delivery without the token, or with another one, is refused before its body is read`() {
        val body = delivery(newEventId(), "payment_flow.succeeded", "pfw_any")

        assertThat(deliver(body, token = null)).isEqualTo(401)
        assertThat(deliver(body, token = "x".repeat(TOKEN.length))).isEqualTo(401)
        assertThat(deliver(body, token = TOKEN.dropLast(1))).isEqualTo(401)
        // Even a malformed or oversized body is answered 401 without the token.
        assertThat(deliver("{", token = null)).isEqualTo(401)
        assertThat(deliver(oversized(), token = "wrong")).isEqualTo(401)

        assertThat(inboxCount()).isZero()
    }

    @Test
    fun `an oversized or unreadable body is refused and nothing is stored`() {
        assertThat(deliver(oversized())).isEqualTo(413)
        assertThat(deliver("{")).isEqualTo(400)
        assertThat(deliver("""{"id":"evnt_1","type":"payment_flow.succeeded"}""")).describedAs("no livemode").isEqualTo(400)
        assertThat(deliver(delivery("evnt_not valid", "payment_flow.succeeded", "pfw_any"))).isEqualTo(400)
        assertThat(deliver(delivery(newEventId(), "payment_flow.succeeded", "pfw_'; DROP"))).isEqualTo(400)

        assertThat(inboxCount()).isZero()
    }

    @Test
    fun `an answer lost after the commit, the redelivery is answered 2xx, stored once and processed once`() {
        val order = awaitingPayment()
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)

        assertThat(deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))).isEqualTo(200)
        // PAY.JP never saw that answer and sends the same event again, twice.
        assertThat(deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))).isEqualTo(200)
        assertThat(deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))).isEqualTo(200)

        assertThat(inboxCount()).isEqualTo(1)
        assertThat(jobs.processInbox()).isEqualTo(1)
        assertThat(jobs.processInbox()).isZero()
        assertThat(provider.eventGets).containsExactly(eventId)
        assertThat(inboxRow(eventId)["status"]).isEqualTo("DONE")
        assertThat(orderStatus(order.orderId)).isEqualTo(PAID_ORDER)
    }

    @Test
    fun `a failed inbox commit is answered 500, stores nothing, and PAY JP's retry is stored`() {
        val eventId = newEventId()
        jdbcTemplate.execute(
            """
            CREATE TRIGGER fail_inbox_insert BEFORE INSERT ON payjp_webhook_events FOR EACH ROW
            BEGIN
                IF NEW.event_id = '$eventId' THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The inbox insert fails in this test';
                END IF;
            END
            """.trimIndent()
        )
        try {
            assertThat(deliver(delivery(eventId, "payment_flow.succeeded", "pfw_any"))).isEqualTo(500)
            assertThat(inboxCount()).isZero()
        } finally {
            jdbcTemplate.execute("DROP TRIGGER IF EXISTS fail_inbox_insert")
        }

        assertThat(deliver(delivery(eventId, "payment_flow.succeeded", "pfw_any"))).isEqualTo(200)
        assertThat(inboxRow(eventId)["status"]).isEqualTo("PENDING")
    }

    @Test
    fun `another mode and a type that changes nothing are stored as IGNORED and never looked up`() {
        val live = newEventId()
        val action = newEventId()

        assertThat(deliver(delivery(live, "payment_flow.succeeded", "pfw_any", liveMode = true))).isEqualTo(200)
        assertThat(deliver(delivery(action, "payment_flow.requires_action", "pfw_any"))).isEqualTo(200)

        assertThat(inboxRow(live)).containsEntry("status", "IGNORED").containsEntry("last_error", "livemode")
        assertThat(inboxRow(action)).containsEntry("status", "IGNORED").containsEntry("last_error", "unhandled_type")
        assertThat(jobs.processInbox()).isZero()
        assertThat(provider.eventGets + provider.gets).isEmpty()
    }

    @Test
    fun `neither the token nor the flow's client secret is stored or logged`(output: CapturedOutput) {
        val order = awaitingPayment()
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)
        val secret = provider.secretOf(order.flowId)

        assertThat(deliver(delivery(eventId, "payment_flow.succeeded", order.flowId, clientSecret = secret))).isEqualTo(200)
        assertThat(deliver(delivery(newEventId(), "payment_flow.succeeded", order.flowId), token = TOKEN + "x")).isEqualTo(401)
        jobs.processInbox()

        assertThat(output.all).contains(eventId)
        assertThat(output.all).doesNotContain(TOKEN).doesNotContain(secret)
        val stored = jdbcTemplate.queryForList("SELECT * FROM payjp_webhook_events").joinToString { it.values.toString() }
        assertThat(stored).doesNotContain(secret).doesNotContain(TOKEN)
        assertThat(jdbcTemplate.queryForList("SELECT * FROM payment_attempts").toString()).doesNotContain(secret)
    }

    // --- processing ------------------------------------------------------------------

    @Test
    fun `a paid flow's event is acted on only after PAY JP's copy of it and the flow confirm it`() {
        val order = awaitingPayment(stock = 5, quantity = 2)
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 2_000)
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)
        deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))

        assertThat(jobs.processInbox()).isEqualTo(1)

        assertThat(inboxRow(eventId)).containsEntry("status", "DONE").containsEntry("attempts", 1)
        assertThat(provider.eventGets).containsExactly(eventId)
        assertThat(provider.gets).contains(order.flowId)
        assertThat(orderStatus(order.orderId)).isEqualTo(PAID_ORDER)
        assertThat(attemptRow(order.orderId)["status"]).isEqualTo("SUCCESS")
        assertThat(stockOf(order.productId)).isEqualTo(3)
        assertThat(provider.creates).hasSize(1)
        assertThat(provider.cancels).isEmpty()
    }

    @Test
    fun `a forged event id, or a copy about another resource, changes nothing`() {
        val order = awaitingPayment()
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        val forged = newEventId()
        val other = awaitingPayment()
        val elsewhere = publishedEvent("payment_flow.succeeded", other.flowId)
        val mode = newEventId().also {
            provider.publishEvent(it, "payment_flow.succeeded", order.flowId, liveMode = true)
        }
        deliver(delivery(forged, "payment_flow.succeeded", order.flowId))
        deliver(delivery(elsewhere, "payment_flow.succeeded", order.flowId))
        deliver(delivery(mode, "payment_flow.succeeded", order.flowId))
        provider.gets.clear()

        assertThat(jobs.processInbox()).isEqualTo(3)

        assertThat(inboxRow(forged)).containsEntry("status", "IGNORED").containsEntry("last_error", "event_not_found")
        assertThat(inboxRow(elsewhere)).containsEntry("status", "IGNORED").containsEntry("last_error", "event_mismatch")
        assertThat(inboxRow(mode)).containsEntry("status", "IGNORED").containsEntry("last_error", "livemode")
        assertThat(provider.gets).isEmpty()
        assertThat(orderStatus(order.orderId)).isEqualTo("PAYMENT_PENDING")
        assertThat(orderStatus(other.orderId)).isEqualTo("PAYMENT_PENDING")
    }

    @Test
    fun `events in reverse order, succeeded before created adopts the lost flow once, and the late created needs no call`() {
        val lost = lostCreate()
        provider.setStatus(lost.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        val succeeded = publishedEvent("payment_flow.succeeded", lost.flowId)
        val created = publishedEvent("payment_flow.created", lost.flowId)

        deliver(delivery(succeeded, "payment_flow.succeeded", lost.flowId))
        assertThat(jobs.processInbox()).isEqualTo(1)
        assertThat(attemptRow(lost.orderId)).containsEntry("external_payment_id", lost.flowId).containsEntry("status", "SUCCESS")
        assertThat(orderStatus(lost.orderId)).isEqualTo(PAID_ORDER)

        deliver(delivery(created, "payment_flow.created", lost.flowId))
        assertThat(jobs.processInbox()).isEqualTo(1)

        assertThat(inboxRow(created)["status"]).isEqualTo("DONE")
        assertThat(provider.eventGets).containsExactly(succeeded)
        assertThat(provider.creates).hasSize(1)
        assertThat(provider.cancels).isEmpty()
    }

    @Test
    fun `a created event before the payment stores a lost flow without handing it out or cancelling it`() {
        val lost = lostCreate()
        val created = publishedEvent("payment_flow.created", lost.flowId)
        deliver(delivery(created, "payment_flow.created", lost.flowId))

        assertThat(jobs.processInbox()).isEqualTo(1)

        assertThat(inboxRow(created)["status"]).isEqualTo("DONE")
        assertThat(attemptRow(lost.orderId)).containsEntry("external_payment_id", lost.flowId).containsEntry("status", "PENDING")
        assertThat(orderStatus(lost.orderId)).isEqualTo("PAYMENT_PENDING")
        assertThat(provider.cancels).isEmpty()
    }

    @Test
    fun `flows and refunds of orders this database does not have are ignored and change nothing`() {
        val order = awaitingPayment()
        // Another database's flow naming an attempt id that exists here, with its own key.
        val foreign = provider.injectFlow(
            ScriptedFlow(CreatePaymentFlowRequest(1_000, "ec-pa-other-database", order.orderId, order.attemptId))
        )
        val unknown = provider.injectFlow(ScriptedFlow(CreatePaymentFlowRequest(1_000, "ec-pa-unknown", 999_999, 999_999)))
        provider.injectRefund(ScriptedRefund("pyr_foreign", foreign, 1_000, ProviderRefundStatus.SUCCEEDED, refundAttemptId = "999999"))
        val events = listOf(
            "payment_flow.succeeded" to foreign,
            "payment_flow.created" to unknown,
            "refund.created" to "pyr_foreign"
        ).map { (type, resource) ->
            publishedEvent(type, resource).also { deliver(delivery(it, type, resource)) }
        }

        assertThat(jobs.processInbox()).isEqualTo(3)

        events.forEach { eventId ->
            assertThat(inboxRow(eventId)).containsEntry("status", "IGNORED").containsEntry("last_error", "not_ours")
        }
        assertThat(attemptRow(order.orderId)).containsEntry("external_payment_id", order.flowId).containsEntry("status", "PENDING")
        assertThat(provider.cancels + provider.refundCreates.map { it.idempotencyKey }).isEmpty()
    }

    @Test
    fun `an unavailable lookup is retried later with a growing delay, and the event gives up after the attempt limit`() {
        val order = awaitingPayment()
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)
        deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))
        provider.eventLookupAvailable = false

        assertThat(jobs.processInbox()).isEqualTo(1)
        assertThat(inboxRow(eventId)).containsEntry("status", "PENDING").containsEntry("attempts", 1)
            .containsEntry("last_error", "event_unavailable")
        assertThat(secondsUntilNextAttempt(eventId)).isBetween(25L, 31L)
        // Not due yet: nothing is asked again.
        assertThat(jobs.processInbox()).isZero()
        assertThat(provider.eventGets).hasSize(1)

        // The third attempt waits 2 x 2 x the base.
        jdbcTemplate.update("UPDATE payjp_webhook_events SET attempts = 2, next_attempt_at = CURRENT_TIMESTAMP(6) WHERE event_id = ?", eventId)
        jobs.processInbox()
        assertThat(secondsUntilNextAttempt(eventId)).isBetween(115L, 121L)

        val last = properties.jobs.inboxMaxAttempts - 1
        jdbcTemplate.update("UPDATE payjp_webhook_events SET attempts = ?, next_attempt_at = CURRENT_TIMESTAMP(6) WHERE event_id = ?", last, eventId)
        assertThat(jobs.processInbox()).isEqualTo(1)
        assertThat(inboxRow(eventId)).containsEntry("status", "FAILED").containsEntry("attempts", last + 1)
        assertThat(jobs.processInbox()).isZero()
        assertThat(orderStatus(order.orderId)).isEqualTo("PAYMENT_PENDING")
    }

    @Test
    fun `a worker that died after its claim leaves the event to a later one, also after a restart`() {
        val order = awaitingPayment()
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)
        deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))
        // The claim commits, then the process dies before any work.
        assertThat(inbox.claim(requireNotNull(inbox.findByEventId(eventId)), Duration.ofSeconds(30), properties.jobs.inboxMaxAttempts)).isTrue()

        assertThat(jobs.processInbox()).describedAs("not before the claim's delay").isZero()
        jdbcTemplate.update("UPDATE payjp_webhook_events SET next_attempt_at = CURRENT_TIMESTAMP(6) WHERE event_id = ?", eventId)

        restartedApplication().use { restarted ->
            assertThat(restarted.getBean(ReconciliationJobs::class.java).processInbox()).isEqualTo(1)
        }

        assertThat(inboxRow(eventId)).containsEntry("status", "DONE").containsEntry("attempts", 2)
        assertThat(orderStatus(order.orderId)).isEqualTo(PAID_ORDER)
    }

    @Test
    fun `concurrent workers process each event once`() {
        val orders = (1..4).map { awaitingPayment() }
        val events = orders.map { order ->
            provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
            publishedEvent("payment_flow.succeeded", order.flowId).also {
                deliver(delivery(it, "payment_flow.succeeded", order.flowId))
            }
        }

        val (first, second) = race({ jobs.processInbox() }, { jobs.processInbox() })

        assertThat(first.getOrThrow() + second.getOrThrow()).isEqualTo(4)
        assertThat(provider.eventGets).containsExactlyInAnyOrderElementsOf(events)
        events.forEach { assertThat(inboxRow(it)).containsEntry("status", "DONE").containsEntry("attempts", 1) }
        orders.forEach { assertThat(orderStatus(it.orderId)).isEqualTo(PAID_ORDER) }
    }

    @Test
    fun `a status call racing the webhook records the payment once`() {
        val order = awaitingPayment(stock = 5, quantity = 2)
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 2_000)
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)
        deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))

        val (status, webhook) = race({ checkout.refresh(order.userId, order.orderId) }, { jobs.processInbox() })

        assertThat((status.getOrThrow() as PaymentFlowCheckout.Settled).result.outcome).isEqualTo(CheckoutOutcome.PAID)
        assertThat(webhook.getOrThrow()).isEqualTo(1)
        assertThat(inboxRow(eventId)["status"]).isEqualTo("DONE")
        assertThat(orderStatus(order.orderId)).isEqualTo(PAID_ORDER)
        assertThat(attemptRow(order.orderId)["status"]).isEqualTo("SUCCESS")
        assertThat(stockOf(order.productId)).isEqualTo(3)
        assertThat(cartRepository.findAll(order.userId)).isEmpty()
    }

    @Test
    fun `a cancel racing a confirmed payment keeps the payment, and a canceled event after a cancel restores nothing twice`() {
        val paid = awaitingPayment(stock = 5, quantity = 1)
        provider.setStatus(paid.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        val succeeded = publishedEvent("payment_flow.succeeded", paid.flowId)
        deliver(delivery(succeeded, "payment_flow.succeeded", paid.flowId))

        val (cancel, webhook) = race({ checkout.cancel(paid.userId, paid.orderId) }, { jobs.processInbox() })

        assertThat((cancel.getOrThrow() as PaymentFlowCheckout.Settled).result.outcome).isEqualTo(CheckoutOutcome.PAID)
        assertThat(webhook.getOrThrow()).isEqualTo(1)
        assertThat(orderStatus(paid.orderId)).isEqualTo(PAID_ORDER)
        assertThat(stockOf(paid.productId)).isEqualTo(4)

        val cancelled = awaitingPayment(stock = 5, quantity = 2)
        assertThat((checkout.cancel(cancelled.userId, cancelled.orderId) as PaymentFlowCheckout.Settled).result.outcome)
            .isEqualTo(CheckoutOutcome.FAILED)
        assertThat(stockOf(cancelled.productId)).isEqualTo(5)
        val statusAfterCancel = orderStatus(cancelled.orderId)
        val canceledEvent = publishedEvent("payment_flow.canceled", cancelled.flowId)
        deliver(delivery(canceledEvent, "payment_flow.canceled", cancelled.flowId))

        assertThat(jobs.processInbox()).isEqualTo(1)

        assertThat(inboxRow(canceledEvent)["status"]).isEqualTo("DONE")
        assertThat(provider.eventGets).doesNotContain(canceledEvent)
        assertThat(orderStatus(cancelled.orderId)).isEqualTo(statusAfterCancel)
        assertThat(stockOf(cancelled.productId)).isEqualTo(5)
    }

    // --- refund events ---------------------------------------------------------------

    @Test
    fun `a refund event finds a refund whose answer was lost, and sends nothing`() {
        val paid = paidOrder(stock = 5, quantity = 2)
        provider.lostRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(refundCommand(paid))
        val refundId = provider.refundsOf(paid.flowId).single().id
        assertThat(refundRow(paid.orderId)["external_refund_id"]).isNull()
        val eventId = publishedEvent("refund.created", refundId)
        deliver(delivery(eventId, "refund.created", refundId, objectType = "payment_refund"))

        assertThat(jobs.processInbox()).isEqualTo(1)

        assertThat(inboxRow(eventId)["status"]).isEqualTo("DONE")
        assertThat(refundRow(paid.orderId)).containsEntry("status", "REFUNDED").containsEntry("external_refund_id", refundId)
        assertThat(orderStatus(paid.orderId)).isEqualTo("CANCELLED")
        assertThat(stockOf(paid.productId)).isEqualTo(5)
        assertThat(provider.refundCreates).hasSize(1)
    }

    @Test
    fun `a refund event racing an operator reconcile refunds once and sends nothing more`() {
        val paid = paidOrder(stock = 5, quantity = 2)
        provider.lostRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(refundCommand(paid))
        val refundId = provider.refundsOf(paid.flowId).single().id
        val eventId = publishedEvent("refund.created", refundId)
        deliver(delivery(eventId, "refund.created", refundId))

        val (webhook, operator) = race(
            { jobs.processInbox() },
            { refunds.reconcile(RefundReconcileCommand(paid.orderId, null)) }
        )

        assertThat(webhook.getOrThrow()).isEqualTo(1)
        assertThat(operator.getOrThrow().outcome).isEqualTo(RefundOutcome.REFUNDED)
        assertThat(provider.refundCreates).hasSize(1)
        assertThat(refundRow(paid.orderId)["status"]).isEqualTo("REFUNDED")
        assertThat(orderStatus(paid.orderId)).isEqualTo("CANCELLED")
        assertThat(stockOf(paid.productId)).isEqualTo(5)
    }

    // --- reconciliation --------------------------------------------------------------

    @Test
    fun `a payment made while the server was stopped is recovered after the restart without any webhook`() {
        val order = awaitingPayment(stock = 5, quantity = 1)
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        // Paid on Friday night; the server comes back on Monday. PAY.JP's three retries
        // ended long before, so no event is in the inbox.
        ageAttempts(Duration.ofDays(3))

        restartedApplication().use { restarted ->
            assertThat(restarted.getBean(ReconciliationJobs::class.java).reconcileOpenAttempts()).isEqualTo(1)
        }

        assertThat(orderStatus(order.orderId)).isEqualTo(PAID_ORDER)
        assertThat(attemptRow(order.orderId)).containsEntry("status", "SUCCESS").containsEntry("reconcile_checks", 1)
        assertThat(provider.eventGets).isEmpty()
        assertThat(provider.creates).hasSize(1)
        assertThat(provider.cancels).isEmpty()
    }

    @Test
    fun `a lost create is found and adopted by reconciliation, and never created again or cancelled`() {
        val lost = lostCreate()
        ageAttempts(Duration.ofMinutes(10))

        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(1)

        assertThat(attemptRow(lost.orderId)).containsEntry("external_payment_id", lost.flowId).containsEntry("status", "PENDING")
        assertThat(provider.creates).hasSize(1)
        assertThat(provider.cancels).isEmpty()
    }

    @Test
    fun `an abandoned flow is checked with a growing delay up to the limit, and time alone never fails it`() {
        val order = awaitingPayment(stock = 5, quantity = 1)
        ageAttempts(Duration.ofMinutes(10))
        provider.gets.clear()

        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(1)
        assertThat(attemptRow(order.orderId)["reconcile_checks"]).isEqualTo(1)
        assertThat(secondsUntilNextCheck(order.orderId)).isBetween(175L, 181L)
        assertThat(jobs.reconcileOpenAttempts()).describedAs("not due yet").isZero()
        assertThat(provider.gets).hasSize(1)

        // The fourth check waits 2 x 2 x 2 x the base.
        jdbcTemplate.update("UPDATE payment_attempts SET reconcile_checks = 3, reconcile_next_at = NULL WHERE order_id = ?", order.orderId)
        jobs.reconcileOpenAttempts()
        assertThat(secondsUntilNextCheck(order.orderId)).isBetween(1435L, 1441L)

        // The last check, then never again.
        val max = properties.jobs.reconcileMaxChecks
        jdbcTemplate.update("UPDATE payment_attempts SET reconcile_checks = ?, reconcile_next_at = NULL WHERE order_id = ?", max - 1, order.orderId)
        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(1)
        jdbcTemplate.update("UPDATE payment_attempts SET reconcile_next_at = NULL WHERE order_id = ?", order.orderId)
        assertThat(jobs.reconcileOpenAttempts()).isZero()

        assertThat(attemptRow(order.orderId)).containsEntry("status", "PENDING").containsEntry("reconcile_checks", max)
        assertThat(orderStatus(order.orderId)).isEqualTo("PAYMENT_PENDING")
        assertThat(stockOf(order.productId)).isEqualTo(4)
        assertThat(provider.cancels).isEmpty()
        assertThat(provider.creates).hasSize(1)
    }

    @Test
    fun `an attempt younger than the minimum age, or never sent, is not checked`() {
        val sent = awaitingPayment()
        // T1 committed and the process stopped before the send claim: nothing to find.
        val never = awaitingPayment()
        jdbcTemplate.update(
            """
            UPDATE payment_attempts
            SET external_payment_id = NULL, provider_request_key = NULL,
                provider_request_sent_at = NULL, provider_request_state = NULL
            WHERE id = ?
            """.trimIndent(),
            never.attemptId
        )
        provider.gets.clear()

        assertThat(jobs.reconcileOpenAttempts()).describedAs("too young").isZero()
        ageAttempts(Duration.ofMinutes(10))
        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(1)

        assertThat(provider.gets).containsExactly(sent.flowId)
        assertThat(attemptRow(never.orderId)["reconcile_checks"]).isEqualTo(0)
    }

    @Test
    fun `T3 failed after T2, and reconciliation finalises the order from the stored outcome, without PAY JP`() {
        val order = awaitingPayment(stock = 5, quantity = 1)
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        jdbcTemplate.execute(
            """
            CREATE TRIGGER fail_checkout_t3 BEFORE UPDATE ON orders FOR EACH ROW
            BEGIN
                IF NEW.id = ${order.orderId} AND OLD.status = 'PAYMENT_PENDING' AND NEW.status = '$PAID_ORDER' THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'T3 fails in this test';
                END IF;
            END
            """.trimIndent()
        )
        try {
            assertThrows<Exception> { checkout.refresh(order.userId, order.orderId) }
        } finally {
            jdbcTemplate.execute("DROP TRIGGER IF EXISTS fail_checkout_t3")
        }
        assertThat(attemptRow(order.orderId)["status"]).isEqualTo("SUCCESS")
        assertThat(orderStatus(order.orderId)).isEqualTo("PAYMENT_PENDING")
        ageAttempts(Duration.ofMinutes(10))
        provider.gets.clear()

        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(1)

        assertThat(orderStatus(order.orderId)).isEqualTo(PAID_ORDER)
        assertThat(provider.gets + provider.eventGets).isEmpty()
        assertThat(jobs.reconcileOpenAttempts()).isZero()
    }

    @Test
    fun `a refund whose answer was lost is found by reconciliation, and R3 left undone is finished without PAY JP`() {
        val lost = paidOrder(stock = 5, quantity = 2)
        provider.lostRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(refundCommand(lost))
        val r3 = paidOrder(stock = 5, quantity = 1)
        jdbcTemplate.execute(
            """
            CREATE TRIGGER fail_reconcile_r3 BEFORE UPDATE ON orders FOR EACH ROW
            BEGIN
                IF NEW.id = ${r3.orderId} AND NEW.status = 'CANCELLED' THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'R3 fails in this test';
                END IF;
            END
            """.trimIndent()
        )
        try {
            assertThrows<Exception> { refunds.refund(refundCommand(r3)) }
        } finally {
            jdbcTemplate.execute("DROP TRIGGER IF EXISTS fail_reconcile_r3")
        }
        assertThat(orderStatus(r3.orderId)).isEqualTo("REFUND_PENDING")
        ageAttempts(Duration.ofMinutes(10))
        provider.refundGets.clear(); provider.refundListings.clear()

        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(2)

        assertThat(refundRow(lost.orderId)["status"]).isEqualTo("REFUNDED")
        assertThat(orderStatus(lost.orderId)).isEqualTo("CANCELLED")
        assertThat(stockOf(lost.productId)).isEqualTo(5)
        assertThat(orderStatus(r3.orderId)).isEqualTo("CANCELLED")
        assertThat(stockOf(r3.productId)).isEqualTo(5)
        assertThat(provider.refundListings).containsExactly(lost.flowId)
        assertThat(provider.refundCreates).hasSize(2)
    }

    @Test
    fun `after a 500, after 23 hours, or after a 401 or 403 refusal, reconciliation never sends a refund`() {
        // A 500: nothing was created, the request may be sent again only by a person.
        val failed = paidOrder()
        provider.nextRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(refundCommand(failed))
        // The same, its send claimed a day ago.
        val old = paidOrder()
        provider.nextRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(refundCommand(old))
        jdbcTemplate.update(
            "UPDATE refund_attempts SET provider_request_sent_at = CURRENT_TIMESTAMP(6) - INTERVAL 24 HOUR WHERE order_id = ?",
            old.orderId
        )
        // A re-send refused for the credentials.
        val blocked = paidOrder()
        val blockedCommand = refundCommand(blocked)
        provider.nextRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(blockedCommand)
        provider.nextRefundAnswers += ProviderRefundCreateResult.Rejected("unauthorized", credentialsRefused = true)
        refunds.refund(blockedCommand)
        assertThat(refundRow(blocked.orderId)["provider_request_state"]).isEqualTo("BLOCKED")
        val sent = provider.refundCreates.size
        ageAttempts(Duration.ofMinutes(10))

        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(3)

        assertThat(provider.refundCreates).hasSize(sent)
        listOf(failed, old, blocked).forEach {
            assertThat(refundRow(it.orderId)["status"]).isIn("PENDING", "UNKNOWN")
            assertThat(orderStatus(it.orderId)).isEqualTo("REFUND_PENDING")
            assertThat(refundRow(it.orderId)["reconcile_checks"]).isEqualTo(1)
        }
        assertThat(refundRow(blocked.orderId)["provider_request_state"]).isEqualTo("BLOCKED")
    }

    // --- retry limits, leases and operator recovery ------------------------------------

    @Test
    fun `the attempt limit holds in the query and the claim, and a last attempt that died ends FAILED once its lease ends`() {
        val order = awaitingPayment()
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)
        deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))
        val max = properties.jobs.inboxMaxAttempts
        jdbcTemplate.update("UPDATE payjp_webhook_events SET attempts = ? WHERE event_id = ?", max - 1, eventId)
        // The last allowed attempt is claimed, then the process dies.
        assertThat(inbox.claim(requireNotNull(inbox.findByEventId(eventId)), properties.jobs.claimLease, max)).isTrue()
        assertThat(inbox.findDue(10, max)).isEmpty()

        assertThat(jobs.processInbox()).describedAs("its lease still runs").isZero()
        assertThat(inboxRow(eventId)["status"]).isEqualTo("PENDING")
        jdbcTemplate.update("UPDATE payjp_webhook_events SET next_attempt_at = CURRENT_TIMESTAMP(6) WHERE event_id = ?", eventId)
        // Even a stale copy of the row cannot be claimed past the limit.
        assertThat(inbox.claim(requireNotNull(inbox.findByEventId(eventId)), properties.jobs.claimLease, max)).isFalse()

        restartedApplication().use { restarted ->
            assertThat(restarted.getBean(ReconciliationJobs::class.java).processInbox()).isZero()
        }

        assertThat(inboxRow(eventId)).containsEntry("status", "FAILED").containsEntry("attempts", max)
            .containsEntry("last_error", "attempts_exhausted")
        assertThat(provider.eventGets).isEmpty()
        // The event is only a prompt: the payment itself is still recovered by reconciliation.
        assertThat(orderStatus(order.orderId)).isEqualTo("PAYMENT_PENDING")
        ageAttempts(Duration.ofMinutes(10))
        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(1)
        assertThat(orderStatus(order.orderId)).isEqualTo(PAID_ORDER)
    }

    @Test
    fun `a worker overtaken after its lease cannot overwrite the newer claim, and its late work records nothing twice`() {
        val order = awaitingPayment(stock = 5, quantity = 2)
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 2_000)
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)
        deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))
        val max = properties.jobs.inboxMaxAttempts
        // Worker A claims attempt 1 and stalls longer than its lease.
        val seenByA = requireNotNull(inbox.findByEventId(eventId))
        assertThat(inbox.claim(seenByA, properties.jobs.claimLease, max)).isTrue()
        jdbcTemplate.update("UPDATE payjp_webhook_events SET next_attempt_at = CURRENT_TIMESTAMP(6) WHERE event_id = ?", eventId)
        // Worker B claims attempt 2 and is still working on it.
        val seenByB = requireNotNull(inbox.findByEventId(eventId))
        assertThat(inbox.claim(seenByB, properties.jobs.claimLease, max)).isTrue()
        val heldUntil = inboxRow(eventId)["next_attempt_at"]

        // A wakes up: its work goes through the same idempotent writes, and its result is fenced off.
        processor.process(seenByA)
        assertThat(inbox.finish(seenByA.id, 1, WebhookEventStatus.IGNORED, "late")).isFalse()
        assertThat(inbox.recordRetry(seenByA.id, 1, "late", Duration.ofSeconds(1))).isFalse()
        assertThat(inboxRow(eventId)).containsEntry("status", "PENDING").containsEntry("attempts", 2)
            .containsEntry("last_error", null).containsEntry("next_attempt_at", heldUntil)

        // B finishes; its claim is still the latest.
        assertThat(processor.process(seenByB).status).isEqualTo(WebhookEventStatus.DONE)
        assertThat(inbox.finish(seenByB.id, 2, WebhookEventStatus.DONE, null)).isTrue()

        assertThat(inboxRow(eventId)).containsEntry("status", "DONE").containsEntry("attempts", 2)
        assertThat(orderStatus(order.orderId)).isEqualTo(PAID_ORDER)
        assertThat(stockOf(order.productId)).isEqualTo(3)
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM payment_attempts WHERE order_id = ?", Int::class.java, order.orderId))
            .isEqualTo(1)
    }

    @Test
    fun `a last check lost to a crash or to an unavailable lookup is recovered by the operator's check, without any create or cancel`() {
        val crashed = awaitingPayment()
        provider.setStatus(crashed.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        val refused = awaitingPayment()
        provider.setStatus(refused.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
        ageAttempts(Duration.ofMinutes(10))
        val max = properties.jobs.reconcileMaxChecks
        // The last check was claimed, then the process died.
        jdbcTemplate.update("UPDATE payment_attempts SET reconcile_checks = ? WHERE id = ?", max, crashed.attemptId)
        // The last check ran while the lookups were refused.
        jdbcTemplate.update("UPDATE payment_attempts SET reconcile_checks = ? WHERE id = ?", max - 1, refused.attemptId)
        provider.lookupAvailable = false
        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(1)
        provider.lookupAvailable = true

        assertThat(jobs.reconcileOpenAttempts()).describedAs("automation is done with both").isZero()
        assertThat(orderStatus(crashed.orderId)).isEqualTo("PAYMENT_PENDING")
        assertThat(orderStatus(refused.orderId)).isEqualTo("PAYMENT_PENDING")

        listOf(crashed, refused).forEach { order ->
            val checked = checkout.reconcileForOperator(order.orderId) as PaymentFlowCheckout.Settled
            assertThat(checked.result.outcome).isEqualTo(CheckoutOutcome.PAID)
            assertThat(orderStatus(order.orderId)).isEqualTo(PAID_ORDER)
            assertThat(attemptRow(order.orderId)["reconcile_checks"]).isEqualTo(max)
        }
        assertThat(provider.creates).hasSize(2)
        assertThat(provider.cancels).isEmpty()
    }

    @Test
    fun `the operator's check of an open flow hands out no secret, cancels nothing, and counts per order`() {
        val order = awaitingPayment()
        val limit = properties.limits.operatorOrderPerMinute

        repeat(limit) {
            val open = checkout.reconcileForOperator(order.orderId) as PaymentFlowCheckout.AwaitingPayment
            assertThat(open.clientSecret).isNull()
        }
        assertThrows<TooManyRequestsException> { checkout.reconcileForOperator(order.orderId) }
        assertThrows<com.nagi4757.ec.api.common.error.ResourceNotFoundException> { checkout.reconcileForOperator(999_999) }

        assertThat(provider.cancels).isEmpty()
        assertThat(attemptRow(order.orderId)["status"]).isEqualTo("PENDING")
        assertThat(stockOf(order.productId)).isEqualTo(4)
    }

    @Test
    fun `a refund whose automatic checks ran out is recovered by the operator's refund reconcile, sending nothing`() {
        val paid = paidOrder(stock = 5, quantity = 1)
        provider.lostRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(refundCommand(paid))
        ageAttempts(Duration.ofMinutes(10))
        jdbcTemplate.update("UPDATE refund_attempts SET reconcile_checks = ? WHERE order_id = ?", properties.jobs.reconcileMaxChecks, paid.orderId)

        assertThat(jobs.reconcileOpenAttempts()).isZero()
        assertThat(refunds.reconcile(RefundReconcileCommand(paid.orderId, null)).outcome).isEqualTo(RefundOutcome.REFUNDED)

        assertThat(provider.refundCreates).hasSize(1)
        assertThat(orderStatus(paid.orderId)).isEqualTo("CANCELLED")
        assertThat(stockOf(paid.productId)).isEqualTo(5)
    }

    // --- drain -----------------------------------------------------------------------

    @Test
    fun `while PAY JP drains, a new checkout is refused before anything is reserved and every open order still pays, cancels, refunds and recovers`(
        output: CapturedOutput
    ) {
        val toPay = awaitingPayment()
        val toCancel = awaitingPayment(stock = 5, quantity = 2)
        val toRefund = paidOrder()
        // A checkout whose create may be sent again with its key: the key is stored.
        val resendUser = newUser()
        cartRepository.increment(resendUser, newProduct(stock = 5), 1)
        provider.nextCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = true)
        val resendCommand = command(resendUser)
        checkout.start(resendCommand)
        val newcomer = newUser()
        val newcomerProduct = newProduct(stock = 5)
        cartRepository.increment(newcomer, newcomerProduct, 1)
        val creates = provider.creates.size

        restartedApplication("--app.payment.payjp.new-checkouts-enabled=false").use { drained ->
            val drainedCheckout = drained.getBean(PaymentFlowCheckoutService::class.java)
            val drainedJobs = drained.getBean(ReconciliationJobs::class.java)

            assertThrows<NewPaymentsSuspendedException> { drainedCheckout.start(command(newcomer)) }
            // A store already switched back to the mock gets the same answer (#195).
            assertThrows<NewPaymentsSuspendedException> {
                drainedCheckout.start(command(newcomer).copy(paymentMethodId = "mock:success"))
            }
            assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM orders WHERE user_id = ?", Int::class.java, newcomer)).isZero()
            assertThat(stockOf(newcomerProduct)).isEqualTo(5)
            assertThat(provider.creates).hasSize(creates)

            // A stored key continues its own order: the create goes again with that key, once.
            assertThat(drainedCheckout.start(resendCommand)).isInstanceOf(PaymentFlowCheckout.AwaitingPayment::class.java)
            assertThat(provider.creates).hasSize(creates + 1)
            assertThat(provider.creates.last().idempotencyKey).isEqualTo(provider.creates[creates - 1].idempotencyKey)

            // A cancelled flow settles as FAILED, as without the drain.
            val cancelled = drainedCheckout.cancel(toCancel.userId, toCancel.orderId) as PaymentFlowCheckout.Settled
            assertThat(cancelled.result.outcome).isEqualTo(CheckoutOutcome.FAILED)
            assertThat(orderStatus(toCancel.orderId)).isEqualTo("CANCELLED")
            assertThat(stockOf(toCancel.productId)).isEqualTo(5)
            assertThat(drained.getBean(RefundCoordinator::class.java).refund(refundCommand(toRefund)).outcome)
                .isEqualTo(RefundOutcome.REFUNDED)

            provider.setStatus(toPay.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
            val eventId = publishedEvent("payment_flow.succeeded", toPay.flowId)
            drained.getBean(PayjpWebhookReceiver::class.java).receive(delivery(eventId, "payment_flow.succeeded", toPay.flowId).toByteArray())
            assertThat(drainedJobs.processInbox()).isEqualTo(1)
            assertThat(orderStatus(toPay.orderId)).isEqualTo(PAID_ORDER)

            drainedJobs.reconcileOpenAttempts()
            assertThat(output).contains("PAY.JP drain: 1 payment and 0 refund attempts are still open")
            drainedCheckout.cancel(resendUser, orderIdOf(resendCommand))
            drainedJobs.reconcileOpenAttempts()
            assertThat(output).contains("PAY.JP drain: no open payment or refund attempt is left")
        }
        assertThat(provider.refundCreates).hasSize(1)
    }

    @Test
    fun `while PAY JP drains, the operator closes an abandoned flow and an attempt never sent, a payment made first stays paid, and the drain completes`(
        output: CapturedOutput
    ) {
        val abandoned = awaitingPayment(stock = 5, quantity = 2)
        // T1 committed and the process stopped before the send claim: nothing was ever sent.
        val neverSent = awaitingPayment(stock = 5, quantity = 1)
        jdbcTemplate.update(
            """
            UPDATE payment_attempts
            SET external_payment_id = NULL, provider_request_key = NULL,
                provider_request_sent_at = NULL, provider_request_state = NULL
            WHERE id = ?
            """.trimIndent(),
            neverSent.attemptId
        )
        val paidFirst = awaitingPayment(stock = 5, quantity = 1)
        ageAttempts(Duration.ofMinutes(10))
        val creates = provider.creates.size

        restartedApplication("--app.payment.payjp.new-checkouts-enabled=false").use { drained ->
            val drainedCheckout = drained.getBean(PaymentFlowCheckoutService::class.java)
            val drainedJobs = drained.getBean(ReconciliationJobs::class.java)

            // Neither ends on its own: the checks leave an unpaid flow open, and an attempt never sent is not checked.
            drainedJobs.reconcileOpenAttempts()
            assertThat(output).contains("PAY.JP drain: 3 payment and 0 refund attempts are still open")
            assertThat(orderStatus(abandoned.orderId)).isEqualTo("PAYMENT_PENDING")
            assertThat(orderStatus(neverSent.orderId)).isEqualTo("PAYMENT_PENDING")

            // The customer pays in the browser just before the operator's close reaches PAY.JP.
            provider.setStatus(paidFirst.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000)
            provider.cancels.clear()
            provider.gets.clear()

            val closedNeverSent = drainedCheckout.closeForOperator(neverSent.orderId) as PaymentFlowCheckout.Settled
            assertThat(closedNeverSent.result.outcome).isEqualTo(CheckoutOutcome.FAILED)
            assertThat(provider.cancels + provider.gets).describedAs("nothing to end at PAY.JP").isEmpty()

            val closedAbandoned = drainedCheckout.closeForOperator(abandoned.orderId) as PaymentFlowCheckout.Settled
            assertThat(closedAbandoned.result.outcome).isEqualTo(CheckoutOutcome.FAILED)

            val closedPaid = drainedCheckout.closeForOperator(paidFirst.orderId) as PaymentFlowCheckout.Settled
            assertThat(closedPaid.result.outcome).isEqualTo(CheckoutOutcome.PAID)

            // Cancelled at PAY.JP, then decided from its lookup: stock returns only from `canceled`.
            assertThat(provider.cancels).containsExactly(abandoned.flowId, paidFirst.flowId)
            assertThat(provider.gets).contains(abandoned.flowId, paidFirst.flowId)
            assertThat(orderStatus(abandoned.orderId)).isEqualTo("CANCELLED")
            assertThat(stockOf(abandoned.productId)).isEqualTo(5)
            assertThat(orderStatus(neverSent.orderId)).isEqualTo("CANCELLED")
            assertThat(stockOf(neverSent.productId)).isEqualTo(5)
            assertThat(orderStatus(paidFirst.orderId)).isEqualTo(PAID_ORDER)
            assertThat(stockOf(paidFirst.productId)).isEqualTo(4)
            assertThat(attemptRow(paidFirst.orderId)["status"]).isEqualTo("SUCCESS")

            // A second close of a settled payment sends nothing and changes nothing.
            val again = drainedCheckout.closeForOperator(abandoned.orderId) as PaymentFlowCheckout.Settled
            assertThat(again.result.outcome).isEqualTo(CheckoutOutcome.FAILED)
            assertThat(provider.cancels).hasSize(2)
            assertThat(stockOf(abandoned.productId)).isEqualTo(5)

            drainedJobs.reconcileOpenAttempts()
            assertThat(output).contains("PAY.JP drain: no open payment or refund attempt is left")
        }
        assertThat(provider.creates).hasSize(creates)
    }

    @Test
    fun `the operator's close counts against the order's operator limit and needs a PAY JP order`() {
        val order = awaitingPayment()
        val limit = properties.limits.operatorOrderPerMinute

        repeat(limit) { checkout.reconcileForOperator(order.orderId) }
        assertThrows<TooManyRequestsException> { checkout.closeForOperator(order.orderId) }
        assertThrows<com.nagi4757.ec.api.common.error.ResourceNotFoundException> { checkout.closeForOperator(999_999) }

        assertThat(provider.cancels).isEmpty()
        assertThat(attemptRow(order.orderId)["status"]).isEqualTo("PENDING")
        assertThat(stockOf(order.productId)).isEqualTo(4)
    }

    @Test
    fun `over HTTP only an administrator closes a payment, and a refused request sends nothing and changes nothing`() {
        val order = awaitingPayment(stock = 5, quantity = 1)
        provider.gets.clear()
        provider.cancels.clear()

        closeOverHttp(order.orderId, token = null).andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("UNAUTHORIZED") }
        }
        // Not even the customer who owns the order: closing it is an operator's call.
        closeOverHttp(order.orderId, tokens.createAccessToken(order.userId, "customer@example.test", "USER")).andExpect {
            status { isForbidden() }
            jsonPath("$.code") { value("ACCESS_DENIED") }
        }
        assertThat(provider.cancels).isEmpty()
        assertThat(provider.gets).isEmpty()
        assertThat(orderStatus(order.orderId)).isEqualTo("PAYMENT_PENDING")
        assertThat(attemptRow(order.orderId)["status"]).isEqualTo("PENDING")
        assertThat(stockOf(order.productId)).isEqualTo(4)

        closeOverHttp(order.orderId, adminToken()).andExpect {
            status { isOk() }
            jsonPath("$.outcome") { value("CANCELLED") }
        }
        assertThat(provider.cancels).containsExactly(order.flowId)
        assertThat(orderStatus(order.orderId)).isEqualTo("CANCELLED")
        assertThat(attemptRow(order.orderId)["status"]).isEqualTo("FAILED")
        assertThat(stockOf(order.productId)).isEqualTo(5)
    }

    @Test
    fun `two closes of one order at once restore its stock once, and a second close later changes nothing`() {
        val admin = adminToken()
        val order = awaitingPayment(stock = 5, quantity = 2)

        val (first, second) = race({ closeStatus(order.orderId, admin) }, { closeStatus(order.orderId, admin) })

        assertThat(listOf(first.getOrThrow(), second.getOrThrow())).containsOnly(200 to "CANCELLED")
        assertThat(orderStatus(order.orderId)).isEqualTo("CANCELLED")
        assertThat(attemptRow(order.orderId)["status"]).isEqualTo("FAILED")
        assertThat(stockOf(order.productId)).isEqualTo(5)

        val cancelsBefore = provider.cancels.size
        assertThat(closeStatus(order.orderId, admin)).isEqualTo(200 to "CANCELLED")
        assertThat(provider.cancels).hasSize(cancelsBefore)
        assertThat(stockOf(order.productId)).isEqualTo(5)
    }

    @Test
    fun `a close racing the webhook of a payment made first keeps it paid and restores nothing`() {
        val admin = adminToken()
        val paid = awaitingPayment(stock = 5, quantity = 2)
        provider.setStatus(paid.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 2_000)
        val succeeded = publishedEvent("payment_flow.succeeded", paid.flowId)
        deliver(delivery(succeeded, "payment_flow.succeeded", paid.flowId))

        val (close, webhook) = race({ closeStatus(paid.orderId, admin) }, { jobs.processInbox() })

        assertThat(close.getOrThrow()).isEqualTo(200 to "PAID")
        assertThat(webhook.getOrThrow()).isEqualTo(1)
        assertThat(orderStatus(paid.orderId)).isEqualTo(PAID_ORDER)
        assertThat(attemptRow(paid.orderId)["status"]).isEqualTo("SUCCESS")
        assertThat(stockOf(paid.productId)).isEqualTo(3)
    }

    @Test
    fun `a close whose outcome cannot be confirmed is 202 and restores nothing, and the close after PAY JP answers restores once`() {
        val admin = adminToken()
        val order = awaitingPayment(stock = 5, quantity = 1)
        provider.cancelAnswer = PaymentFlowCancelResult.UNKNOWN
        provider.lookupAvailable = false

        closeOverHttp(order.orderId, admin).andExpect { status { isAccepted() } }
        assertThat(orderStatus(order.orderId)).isEqualTo("PAYMENT_PENDING")
        assertThat(attemptRow(order.orderId)["status"]).isEqualTo("PENDING")
        assertThat(stockOf(order.productId)).isEqualTo(4)

        // PAY.JP did cancel it; the operator's next close finds that out.
        provider.cancelAnswer = null
        provider.lookupAvailable = true
        provider.setStatus(order.flowId, PaymentFlowStatus.CANCELED)
        assertThat(closeStatus(order.orderId, admin)).isEqualTo(200 to "CANCELLED")
        assertThat(closeStatus(order.orderId, admin)).isEqualTo(200 to "CANCELLED")
        assertThat(orderStatus(order.orderId)).isEqualTo("CANCELLED")
        assertThat(stockOf(order.productId)).isEqualTo(5)
    }

    @Test
    fun `with the mock provider the close does not exist, also for an administrator over HTTP, and nothing is sent`() {
        val open = awaitingPayment()
        provider.gets.clear()
        provider.cancels.clear()

        val status = restartedApplication(provider = "mock").use { app ->
            val port = requireNotNull(app.environment.getProperty("local.server.port"))
            val request = HttpRequest.newBuilder(URI("http://127.0.0.1:$port/api/admin/orders/${open.orderId}/payment/cancel"))
                .header("Authorization", "Bearer ${adminToken()}")
                .POST(HttpRequest.BodyPublishers.noBody())
                .build()
            HttpClient.newHttpClient().send(request, HttpResponse.BodyHandlers.discarding()).statusCode()
        }

        assertThat(status).isEqualTo(404)
        assertThat(provider.cancels).isEmpty()
        assertThat(provider.gets).isEmpty()
        assertThat(attemptRow(open.orderId)["status"]).isEqualTo("PENDING")
        assertThat(orderStatus(open.orderId)).isEqualTo("PAYMENT_PENDING")
    }

    @Test
    fun `switching to the mock while PAY JP attempts are open says so at startup and changes nothing`(output: CapturedOutput) {
        val open = awaitingPayment()

        restartedApplication(provider = "mock").use { }

        assertThat(output).contains("1 PAY.JP payment and 0 refund attempts are open while the provider is the mock")
        assertThat(attemptRow(open.orderId)["status"]).isEqualTo("PENDING")
        assertThat(orderStatus(open.orderId)).isEqualTo("PAYMENT_PENDING")
    }

    // --- limits ----------------------------------------------------------------------

    @Test
    fun `during a PAY JP pause nothing new reaches PAY JP, and afterwards each request continues once with its own key`() {
        // A create answered 429 earlier: it may go again with the same key.
        val resendUser = newUser()
        cartRepository.increment(resendUser, newProduct(stock = 5), 1)
        provider.nextCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = true)
        val resendCommand = command(resendUser)
        checkout.start(resendCommand)
        val resendOrder = orderIdOf(resendCommand)
        assertThat(attemptRow(resendOrder)["provider_request_state"]).isEqualTo("RESENDABLE")
        val paid = paidOrder()
        val newcomer = newUser()
        val newcomerProduct = newProduct(stock = 5)
        cartRepository.increment(newcomer, newcomerProduct, 1)
        val creates = provider.creates.size

        limiter.pause(Duration.ofMinutes(2))
        // The production provider is wrapped by the lookup budget, which the pause
        // refuses (LookupBudgetedPaymentFlowProviderTest); this test's provider is not
        // wrapped, so its lookups are made unavailable for the pause instead.
        provider.lookupAvailable = false

        // Customers are refused at the door, before anything is reserved or sent.
        assertThrows<TooManyRequestsException> { checkout.start(command(newcomer)) }
        assertThrows<TooManyRequestsException> { checkout.resume(resendUser, resendOrder) }
        // A new refund is not limited at the door, but its flow check cannot run: nothing is sent.
        assertThat(refunds.refund(refundCommand(paid)).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(provider.creates).hasSize(creates)
        assertThat(provider.refundCreates).isEmpty()
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM orders WHERE user_id = ?", Int::class.java, newcomer)).isZero()
        assertThat(stockOf(newcomerProduct)).isEqualTo(5)
        assertThat(jdbcTemplate.queryForMap("SELECT status, provider_request_state FROM refund_attempts WHERE order_id = ?", paid.orderId))
            .containsEntry("status", "PENDING").containsEntry("provider_request_state", null)
        // What a drain waits for: the unsent create and the unsent refund, whatever their age.
        assertThat(queue.openAttempts()).isEqualTo(OpenPayjpAttempts(payments = 1, refunds = 1))

        redisTemplate.delete(PAUSE_KEY)
        provider.lookupAvailable = true

        assertThat(checkout.resume(resendUser, resendOrder)).isInstanceOf(PaymentFlowCheckout.AwaitingPayment::class.java)
        assertThat(provider.creates).hasSize(creates + 1)
        assertThat(provider.creates.last().idempotencyKey).isEqualTo(attemptRow(resendOrder)["provider_request_key"])
        assertThat(refunds.reconcile(RefundReconcileCommand(paid.orderId, null)).outcome).isEqualTo(RefundOutcome.REFUNDED)
        assertThat(provider.refundCreates).hasSize(1)
        assertThat(queue.openAttempts()).isEqualTo(OpenPayjpAttempts(payments = 1, refunds = 0))
    }

    @Test
    fun `a Valkey restart forgets the counts and the pause, while the database claims still keep each item to one worker`() {
        val order = awaitingPayment()
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)
        deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))
        assertThat(inbox.claim(requireNotNull(inbox.findByEventId(eventId)), properties.jobs.claimLease, properties.jobs.inboxMaxAttempts)).isTrue()
        repeat(properties.limits.automaticPerMinute) { limiter.tryAcquire(ProviderCallLimit.AUTOMATIC, "all") }
        assertThat(limiter.tryAcquire(ProviderCallLimit.AUTOMATIC, "all")).isFalse()
        limiter.pause(Duration.ofMinutes(5))

        // Valkey keeps nothing on disk on the Demo: a restart, or a host switch, starts empty.
        redisTemplate.execute(RedisCallback<Any?> { connection -> connection.serverCommands().flushAll(); null })

        assertThat(limiter.tryAcquire(ProviderCallLimit.AUTOMATIC, "all")).isTrue()
        // The claim lives in the database: its lease still holds the event.
        assertThat(jobs.processInbox()).isZero()
        assertThat(inboxRow(eventId)).containsEntry("status", "PENDING").containsEntry("attempts", 1)
        assertThat(provider.eventGets).isEmpty()
    }

    @Test
    fun `PAY JP's Retry-After pauses every limited call on every task, and a shorter one never cuts it short`() {
        val order = awaitingPayment()
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)
        deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))

        limiter.pause(Duration.ofMinutes(2))
        limiter.pause(Duration.ofSeconds(1))

        assertThat(requireNotNull(redisTemplate.getExpire(PAUSE_KEY))).isGreaterThan(100L)
        assertThrows<TooManyRequestsException> { checkout.refresh(order.userId, order.orderId) }
        assertThat(jobs.processInbox()).isZero()
        val restarted = RedisProviderCallLimiter(redisTemplate, properties.limits, clock)
        ProviderCallLimit.entries.forEach { assertThat(restarted.tryAcquire(it, "any")).describedAs(it.name).isFalse() }
        assertThat(provider.gets + provider.eventGets).isEmpty()
        // Receipt does not depend on the limiter: a delivery is still stored.
        assertThat(deliver(delivery(newEventId(), "payment_flow.succeeded", order.flowId))).isEqualTo(200)

        redisTemplate.delete(PAUSE_KEY)
        checkout.refresh(order.userId, order.orderId)
        assertThat(jobs.processInbox()).isEqualTo(2)
    }

    @Test
    fun `the shared lookup budget counts in ten-second windows, so a window boundary lets through at most a third of a minute's budget`() {
        val perWindow = (properties.limits.providerLookupsPerMinute + 5) / 6

        repeat(perWindow) { assertThat(limiter.tryAcquire(ProviderCallLimit.PROVIDER_LOOKUP, "all")).isTrue() }
        assertThat(limiter.tryAcquire(ProviderCallLimit.PROVIDER_LOOKUP, "all")).isFalse()

        clock.advance(Duration.ofSeconds(10))
        repeat(perWindow) { assertThat(limiter.tryAcquire(ProviderCallLimit.PROVIDER_LOOKUP, "all")).isTrue() }
        assertThat(limiter.tryAcquire(ProviderCallLimit.PROVIDER_LOOKUP, "all")).isFalse()
    }

    @Test
    fun `a customer's status calls stop at the limit within the minute, without asking PAY JP, and resume in the next`() {
        val order = awaitingPayment()
        val limit = properties.limits.customerPerMinute
        // awaitingPayment's start already counted once.
        repeat(limit - 1) { checkout.refresh(order.userId, order.orderId) }
        provider.gets.clear()

        assertThrows<TooManyRequestsException> { checkout.refresh(order.userId, order.orderId) }
        assertThrows<TooManyRequestsException> { checkout.cancel(order.userId, order.orderId) }
        assertThat(provider.gets + provider.cancels).isEmpty()
        // Another customer has an allowance of their own.
        val other = awaitingPayment()
        checkout.refresh(other.userId, other.orderId)

        clock.advance(Duration.ofMinutes(1))
        checkout.refresh(order.userId, order.orderId)
        assertThat(provider.gets).isNotEmpty()
    }

    @Test
    fun `an operator's reconcile counts per order, and a customer's retry against their own limit`() {
        val paid = paidOrder()
        val command = refundCommand(paid)
        provider.lostRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(command)
        // The lookups fail, so the refund stays undecided and every call would ask again.
        provider.refundLookupAvailable = false
        val operatorLimit = properties.limits.operatorOrderPerMinute

        repeat(operatorLimit) { refunds.reconcile(RefundReconcileCommand(paid.orderId, null)) }
        assertThrows<TooManyRequestsException> { refunds.reconcile(RefundReconcileCommand(paid.orderId, null)) }
        // The customer's own limit is separate.
        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(provider.refundCreates).hasSize(1)
    }

    @Test
    fun `the automatic jobs stop at the shared limit, and the count survives a restart`() {
        val order = awaitingPayment()
        val eventId = publishedEvent("payment_flow.succeeded", order.flowId)
        deliver(delivery(eventId, "payment_flow.succeeded", order.flowId))
        ageAttempts(Duration.ofMinutes(10))
        // Other API tasks used this minute's allowance.
        redisTemplate.opsForValue().set(automaticKey(), properties.limits.automaticPerMinute.toString(), Duration.ofMinutes(2))

        assertThat(jobs.processInbox()).isZero()
        assertThat(jobs.reconcileOpenAttempts()).isZero()
        assertThat(inboxRow(eventId)["attempts"]).isEqualTo(0)
        assertThat(attemptRow(order.orderId)["reconcile_checks"]).isEqualTo(0)
        assertThat(provider.eventGets + provider.gets).isEmpty()
        // A new limiter, as after a restart, reads the same count.
        assertThat(RedisProviderCallLimiter(redisTemplate, properties.limits, clock).tryAcquire(ProviderCallLimit.AUTOMATIC, "all")).isFalse()

        clock.advance(Duration.ofMinutes(1))
        assertThat(jobs.processInbox()).isEqualTo(1)
    }

    @Test
    fun `a batch is bounded, and one run handles at most the batch size`() {
        repeat(properties.jobs.reconcileBatchSize + 2) { awaitingPayment() }
        ageAttempts(Duration.ofMinutes(10))

        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(properties.jobs.reconcileBatchSize)
        assertThat(jobs.reconcileOpenAttempts()).isEqualTo(2)
        assertThat(jobs.reconcileOpenAttempts()).isZero()
    }

    // --- helpers ---------------------------------------------------------------------

    private data class Order(val userId: Long, val productId: Long, val orderId: Long, val flowId: String, val attemptId: Long)

    /** A checkout handed its flow; the flow is still unpaid. */
    private fun awaitingPayment(stock: Int = 5, quantity: Int = 1): Order {
        val userId = newUser()
        val productId = newProduct(stock)
        cartRepository.increment(userId, productId, quantity)
        val started = checkout.start(command(userId)) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)
        return Order(userId, productId, orderId, started.paymentFlowId, attemptId(orderId))
    }

    /** A checkout whose create made a flow, but whose answer was lost: the attempt holds no flow. */
    private fun lostCreate(): Order {
        val userId = newUser()
        val productId = newProduct(stock = 5)
        cartRepository.increment(userId, productId, 1)
        provider.lostCreateAnswers += PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        val command = command(userId)
        checkout.start(command)
        val orderId = requireNotNull(
            jdbcTemplate.queryForObject("SELECT order_id FROM payment_attempts WHERE idempotency_key = ?", Long::class.java, command.idempotencyKey)
        )
        val flowId = provider.flowsCarrying(provider.creates.last().idempotencyKey).single()
        check(attemptRow(orderId)["external_payment_id"] == null)
        return Order(userId, productId, orderId, flowId, attemptId(orderId))
    }

    private fun paidOrder(stock: Int = 5, quantity: Int = 1): Order {
        val order = awaitingPayment(stock, quantity)
        provider.setStatus(order.flowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000L * quantity)
        check((checkout.refresh(order.userId, order.orderId) as PaymentFlowCheckout.Settled).result.outcome == CheckoutOutcome.PAID)
        provider.gets.clear()
        return order
    }

    private fun orderIdOf(command: CheckoutCommand): Long = requireNotNull(
        jdbcTemplate.queryForObject("SELECT order_id FROM payment_attempts WHERE idempotency_key = ?", Long::class.java, command.idempotencyKey)
    )

    private fun refundCommand(order: Order) =
        RefundCommand(orderId = order.orderId, userId = order.userId, idempotencyKey = "refund-${UUID.randomUUID()}")

    private fun command(userId: Long) = CheckoutCommand(
        userId = userId,
        shippingAddress = SHIPPING_ADDRESS,
        paymentMethodId = "payjp",
        idempotencyKey = "checkout-${UUID.randomUUID()}"
    )

    private fun newEventId() = "evnt_" + UUID.randomUUID().toString().replace("-", "").take(24)

    /** An event PAY.JP published, so that its copy can be read. */
    private fun publishedEvent(type: String, resourceId: String): String =
        newEventId().also { provider.publishEvent(it, type, resourceId) }

    /** A delivery shaped as PAY.JP sends it; [clientSecret] stands for the secret a flow event carries. */
    private fun delivery(
        eventId: String,
        type: String,
        resourceId: String,
        liveMode: Boolean = false,
        objectType: String = if (type.startsWith("refund.")) "payment_refund" else "payment_flow",
        clientSecret: String = "pfw_example_secret_scripted"
    ): String =
        """
        {"id":"$eventId","object":"event","livemode":$liveMode,"type":"$type","pending_webhooks":1,
         "created_at":"2026-12-13T00:00:00Z",
         "data":{"id":"$resourceId","object":"$objectType","amount":1000,"client_secret":"$clientSecret",
                 "metadata":{"ec_order_id":"1"}}}
        """.trimIndent()

    private fun oversized() = """{"id":"evnt_big","pad":"${"a".repeat(70_000)}"}"""

    private fun deliver(body: String, token: String? = TOKEN): Int {
        val request = post("/api/webhooks/payjp").contentType(MediaType.APPLICATION_JSON).content(body)
        token?.let { request.header("X-Payjp-Webhook-Token", it) }
        return mockMvc.perform(request).andReturn().response.status
    }

    private fun automaticKey() = "ec:payjp:limit:automatic:all:${clock.millis() / 60_000}"

    private fun closeOverHttp(orderId: Long, token: String?): ResultActionsDsl =
        mockMvc.post("/api/admin/orders/$orderId/payment/cancel") {
            token?.let { header("Authorization", "Bearer $it") }
        }

    /** The HTTP status and the outcome of an administrator's close. */
    private fun closeStatus(orderId: Long, token: String): Pair<Int, String?> {
        val response = closeOverHttp(orderId, token).andReturn().response
        val outcome = Regex("\"outcome\"\\s*:\\s*\"([A-Z_]+)\"").find(response.contentAsString)?.groupValues?.get(1)
        return response.status to outcome
    }

    private fun adminToken(): String {
        jdbcTemplate.update(
            "INSERT INTO users (email, password_hash, name, role) VALUES (?, 'x', 'Operator', 'ADMIN')",
            "payjp-operator-${UUID.randomUUID()}@example.test"
        )
        val adminId = requireNotNull(jdbcTemplate.queryForObject("SELECT LAST_INSERT_ID()", Long::class.java))
        return tokens.createAccessToken(adminId, "operator@example.test", "ADMIN")
    }

    private fun <A, B> race(first: () -> A, second: () -> B): Pair<Result<A>, Result<B>> {
        val pool = Executors.newFixedThreadPool(2)
        val start = CountDownLatch(1)
        try {
            val a = pool.submit<Result<A>> { start.await(); runCatching(first) }
            val b = pool.submit<Result<B>> { start.await(); runCatching(second) }
            start.countDown()
            return a.get(30, TimeUnit.SECONDS) to b.get(30, TimeUnit.SECONDS)
        } finally {
            pool.shutdownNow()
        }
    }

    private fun ageAttempts(age: Duration) {
        jdbcTemplate.update("UPDATE payment_attempts SET created_at = CURRENT_TIMESTAMP - INTERVAL ? SECOND", age.seconds)
        jdbcTemplate.update("UPDATE refund_attempts SET created_at = CURRENT_TIMESTAMP - INTERVAL ? SECOND", age.seconds)
    }

    private fun secondsUntilNextAttempt(eventId: String): Long = requireNotNull(
        jdbcTemplate.queryForObject(
            "SELECT TIMESTAMPDIFF(SECOND, CURRENT_TIMESTAMP(6), next_attempt_at) FROM payjp_webhook_events WHERE event_id = ?",
            Long::class.java,
            eventId
        )
    )

    private fun secondsUntilNextCheck(orderId: Long): Long = requireNotNull(
        jdbcTemplate.queryForObject(
            "SELECT TIMESTAMPDIFF(SECOND, CURRENT_TIMESTAMP(6), reconcile_next_at) FROM payment_attempts WHERE order_id = ?",
            Long::class.java,
            orderId
        )
    )

    private fun inboxCount(): Int = requireNotNull(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM payjp_webhook_events", Int::class.java))

    private fun inboxRow(eventId: String): Map<String, Any?> =
        jdbcTemplate.queryForMap("SELECT * FROM payjp_webhook_events WHERE event_id = ?", eventId)

    private fun attemptRow(orderId: Long): Map<String, Any?> =
        jdbcTemplate.queryForMap("SELECT * FROM payment_attempts WHERE order_id = ?", orderId)

    private fun attemptId(orderId: Long): Long = (attemptRow(orderId)["id"] as Number).toLong()

    private fun refundRow(orderId: Long): Map<String, Any?> =
        jdbcTemplate.queryForMap("SELECT * FROM refund_attempts WHERE order_id = ? ORDER BY id DESC LIMIT 1", orderId)

    private fun orderStatus(orderId: Long): String? =
        jdbcTemplate.queryForObject("SELECT status FROM orders WHERE id = ?", String::class.java, orderId)

    private fun stockOf(productId: Long): Int? =
        jdbcTemplate.queryForObject("SELECT stock_quantity FROM products WHERE id = ?", Int::class.java, productId)

    private fun newProduct(stock: Int): Long = productRepository.create(
        Product(
            id = null,
            name = "payjp-webhook-${UUID.randomUUID()}",
            price = 1_000L,
            stockQuantity = stock,
            imageUrl = null,
            description = null,
            active = true
        )
    )

    private fun newUser(): Long {
        jdbcTemplate.update(
            "INSERT INTO users (email, password_hash, name, role) VALUES (?, 'x', 'Test', 'USER')",
            "payjp-webhook-${UUID.randomUUID()}@example.test"
        )
        return requireNotNull(jdbcTemplate.queryForObject("SELECT LAST_INSERT_ID()", Long::class.java))
    }

    /**
     * The same application started again on the same database, Redis and PAY.JP (the
     * scripted provider is shared), as after a stop or a failover to another host.
     */
    /** Another API process on the same database, Valkey and provider, as after a restart or a config change. */
    private fun restartedApplication(vararg extra: String, provider: String = "payjp"): ConfigurableApplicationContext =
        SpringApplicationBuilder(ApiApplication::class.java)
            .profiles("integration-test")
            .initializers(
                ApplicationContextInitializer<ConfigurableApplicationContext> { context ->
                    context.beanFactory.registerSingleton("excludeTestComponents", ExcludeTestComponents())
                    (context as GenericApplicationContext).registerBean(
                        ScriptedPaymentFlowProvider::class.java,
                        Supplier { this.provider },
                        BeanDefinitionCustomizer { it.isPrimary = true }
                    )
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
                "--app.payment.provider=$provider",
                "--app.payment.payjp.secret-key=" + "sk_" + "test_integrationdummy",
                *extra
            )

    private class ExcludeTestComponents : TypeExcludeFilter() {
        override fun match(reader: MetadataReader, factory: MetadataReaderFactory): Boolean =
            reader.annotationMetadata.hasAnnotation(TestComponent::class.java.name) ||
                reader.annotationMetadata.hasMetaAnnotation(TestComponent::class.java.name)
    }

    /** The limiter's clock, moved only by the test. */
    class MutableClock : Clock() {
        @Volatile private var now: Instant = Instant.parse("2026-12-13T00:00:30Z")

        fun advance(by: Duration) {
            now = now.plus(by)
        }

        override fun getZone(): ZoneId = ZoneOffset.UTC

        override fun withZone(zone: ZoneId): Clock = this

        override fun instant(): Instant = now
    }

    @TestConfiguration
    class Providers {
        // No PaymentGateway: with PAY.JP none is bound, as on a developer machine.
        @Bean
        @Primary
        fun scriptedPaymentFlowProvider() = ScriptedPaymentFlowProvider()

        @Bean
        fun mutableClock() = MutableClock()

        @Bean
        @Primary
        fun testProviderCallLimiter(redis: StringRedisTemplate, properties: PayjpProperties, clock: MutableClock): ProviderCallLimiter =
            RedisProviderCallLimiter(redis, properties.limits, clock)
    }

    companion object {
        private const val PAUSE_KEY = "ec:payjp:pause"

        /** The order status T3 sets for a paid order: the start of fulfilment. */
        private const val PAID_ORDER = "PENDING"

        /** A webhook token for this test only: long enough, and shaped like no API key. */
        const val TOKEN = "whtok_" + "integrationdummy0001"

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
