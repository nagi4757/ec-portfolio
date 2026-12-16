package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.checkout.application.CheckoutCommand
import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckout
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.common.error.RefundNotEligibleException
import com.nagi4757.ec.api.order.domain.model.ShippingAddress
import com.nagi4757.ec.api.order.domain.repository.OrderRepository
import com.nagi4757.ec.api.payment.application.ChargePaymentRequest
import com.nagi4757.ec.api.payment.application.ChargePaymentResult
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
import com.nagi4757.ec.api.payment.application.PaymentGateway
import com.nagi4757.ec.api.payment.application.ProviderRefundCreateResult
import com.nagi4757.ec.api.payment.application.ProviderRefundListResult
import com.nagi4757.ec.api.payment.application.ProviderRefundStatus
import com.nagi4757.ec.api.payment.application.RefundPaymentRequest
import com.nagi4757.ec.api.payment.application.RefundPaymentResult
import com.nagi4757.ec.api.payment.domain.repository.PaymentAttemptRepository
import com.nagi4757.ec.api.payment.infra.MockPaymentGateway
import com.nagi4757.ec.api.product.domain.model.Product
import com.nagi4757.ec.api.product.domain.repository.ProductRepository
import com.nagi4757.ec.api.refund.application.PaymentFlowRefundService
import com.nagi4757.ec.api.refund.application.RefundCommand
import com.nagi4757.ec.api.refund.application.RefundCoordinator
import com.nagi4757.ec.api.refund.application.RefundFinalizeService
import com.nagi4757.ec.api.refund.application.RefundOutcome
import com.nagi4757.ec.api.refund.application.RefundReconcileCommand
import com.nagi4757.ec.api.refund.application.RefundReconcileService
import com.nagi4757.ec.api.refund.application.RefundRequestService
import com.nagi4757.ec.api.refund.application.RefundResult
import com.nagi4757.ec.api.refund.application.RefundResultService
import com.nagi4757.ec.api.refund.application.RefundRouting
import com.nagi4757.ec.api.refund.domain.repository.RefundAttemptRepository
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.BeforeEach
import org.junit.jupiter.api.Tag
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.ValueSource
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.beans.factory.support.DefaultListableBeanFactory
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.test.context.TestConfiguration
import org.springframework.boot.testcontainers.service.connection.ServiceConnection
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Primary
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.test.context.ActiveProfiles
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.MariaDBContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import java.util.UUID
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Full refunds of PAY.JP charges (ADR-004 B4) against real MariaDB and Redis, with a
 * scripted provider in place of PAY.JP.
 *
 * Each case pays an order through the payment-flow checkout first, so the charge,
 * its flow and the refund all carry the ids the server really stored. What the
 * refund may do is then decided by database facts: the send claim, the stored refund
 * id, R2's conditional writes and R3's order lock.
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
class PaymentFlowRefundIntegrationTest @Autowired constructor(
    private val jdbcTemplate: JdbcTemplate,
    private val productRepository: ProductRepository,
    private val cartRepository: CartRepository,
    private val orderRepository: OrderRepository,
    private val paymentAttemptRepository: PaymentAttemptRepository,
    private val refundAttemptRepository: RefundAttemptRepository,
    private val checkout: PaymentFlowCheckoutService,
    private val refunds: RefundCoordinator,
    private val reconcileService: RefundReconcileService,
    private val resultService: RefundResultService,
    private val finalizeService: RefundFinalizeService,
    private val provider: ScriptedPaymentFlowProvider
) {
    @BeforeEach
    fun reset() = provider.reset()

    @Test
    fun `V17 applied and the database refuses an unknown request state`() {
        val paid = paidOrder()
        provider.lostRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(refundCommand(paid))

        assertThrows<org.springframework.dao.DataIntegrityViolationException> {
            jdbcTemplate.update("UPDATE refund_attempts SET provider_request_state = 'OTHER' WHERE order_id = ?", paid.orderId)
        }

        cleanup(paid)
    }

    @Test
    fun `a full refund is sent with the server's own key and metadata, recorded, and the order cancelled`() {
        val paid = paidOrder(stock = 5, quantity = 2)
        val command = refundCommand(paid)

        val result = refunds.refund(command)

        assertThat(result.outcome).isEqualTo(RefundOutcome.REFUNDED)
        val row = refundRow(paid)
        val sent = provider.refundCreates.single()
        assertThat(row["status"]).isEqualTo("REFUNDED")
        assertThat(row["external_refund_id"]).isEqualTo(provider.refundsOf(paid.flowId).single().id)
        assertThat(row["provider_request_key"] as String).startsWith("ec-pr-").isNotEqualTo(command.idempotencyKey)
        assertThat(sent.idempotencyKey).isEqualTo(row["provider_request_key"])
        assertThat(sent.paymentFlowId).isEqualTo(paid.flowId)
        assertThat(sent.amountJpy).isEqualTo(2_000)
        assertThat(sent.orderId).isEqualTo(paid.orderId)
        assertThat(sent.paymentAttemptId).isEqualTo(paid.chargeId)
        assertThat(sent.refundAttemptId).isEqualTo((row["id"] as Number).toLong())
        // The flow was checked before any money moved.
        assertThat(provider.gets).contains(paid.flowId)
        assertThat(orderStatus(paid)).isEqualTo("CANCELLED")
        assertThat(stockOf(paid)).isEqualTo(5)

        // The same key again: settled, so nothing is sent or looked up.
        provider.gets.clear()
        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.REFUNDED)
        assertThat(provider.refundCreates).hasSize(1)
        assertThat(provider.gets).isEmpty()
        assertThat(provider.refundGets).isEmpty()
        assertThat(provider.refundListings).isEmpty()
        assertThat(stockOf(paid)).isEqualTo(5)

        cleanup(paid)
    }

    @Test
    fun `concurrent requests with one key send one refund`() {
        val paid = paidOrder()
        val command = refundCommand(paid)
        val release = CountDownLatch(1)
        provider.refundGate = release
        val pool = Executors.newFixedThreadPool(3)
        try {
            val first = pool.submit<RefundResult> { refunds.refund(command) }
            assertThat(provider.refundEntered.await(10, TimeUnit.SECONDS)).isTrue()

            val others = List(2) { pool.submit<RefundResult> { refunds.refund(command) } }
                .map { it.get(20, TimeUnit.SECONDS) }
            assertThat(others).allMatch { it.outcome == RefundOutcome.PENDING_CONFIRMATION }

            release.countDown()
            assertThat(first.get(20, TimeUnit.SECONDS).outcome).isEqualTo(RefundOutcome.REFUNDED)
            assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.REFUNDED)
            assertThat(provider.refundCreates).hasSize(1)
            assertThat(provider.refundsOf(paid.flowId)).hasSize(1)
            assertThat(stockOf(paid)).isEqualTo(5)
        } finally {
            pool.shutdownNow()
        }

        cleanup(paid)
    }

    @Test
    fun `a refund whose answer was lost is found on its flow and not requested again`() {
        val paid = paidOrder()
        val command = refundCommand(paid)
        provider.lostRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
        assertThat(refundRow(paid)["provider_request_state"]).isEqualTo("RESENDABLE")
        assertThat(orderStatus(paid)).isEqualTo("REFUND_PENDING")

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.REFUNDED)

        assertThat(provider.refundCreates).hasSize(1)
        assertThat(refundRow(paid)["external_refund_id"]).isEqualTo(provider.refundsOf(paid.flowId).single().id)
        assertThat(orderStatus(paid)).isEqualTo("CANCELLED")
        assertThat(stockOf(paid)).isEqualTo(5)

        cleanup(paid)
    }

    @Test
    fun `a refund the provider made before R2 could record it is recovered by reconciliation`() {
        val paid = paidOrder()
        provider.afterRefundCreated = { throw IllegalStateException("process stopped before R2") }

        assertThrows<IllegalStateException> { refunds.refund(refundCommand(paid)) }
        assertThat(refundRow(paid)["status"]).isEqualTo("PENDING")
        assertThat(refundRow(paid)["external_refund_id"]).isNull()
        assertThat(refundRow(paid)["provider_request_state"]).isEqualTo("SENT")

        provider.afterRefundCreated = {}
        // The operator path, without the customer's key.
        val recovered = refunds.reconcile(RefundReconcileCommand(orderId = paid.orderId, userId = null))

        assertThat(recovered.outcome).isEqualTo(RefundOutcome.REFUNDED)
        assertThat(provider.refundCreates).hasSize(1)
        assertThat(refundRow(paid)["external_refund_id"]).isEqualTo(provider.refundsOf(paid.flowId).single().id)
        assertThat(orderStatus(paid)).isEqualTo("CANCELLED")
        assertThat(stockOf(paid)).isEqualTo(5)

        cleanup(paid)
    }

    @Test
    fun `R2 recorded and R3 failed, and the retry finishes without the provider`() {
        val paid = paidOrder(stock = 5, quantity = 2)
        val command = refundCommand(paid)
        jdbcTemplate.execute(
            """
            CREATE TRIGGER fail_refund_r3 BEFORE UPDATE ON orders FOR EACH ROW
            BEGIN
                IF NEW.id = ${paid.orderId} AND NEW.status = 'CANCELLED' THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'R3 fails in this test';
                END IF;
            END
            """.trimIndent()
        )
        try {
            assertThrows<Exception> { refunds.refund(command) }
        } finally {
            jdbcTemplate.execute("DROP TRIGGER IF EXISTS fail_refund_r3")
        }
        assertThat(refundRow(paid)["status"]).isEqualTo("REFUNDED")
        assertThat(orderStatus(paid)).isEqualTo("REFUND_PENDING")
        assertThat(stockOf(paid)).isEqualTo(3)
        provider.gets.clear()

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.REFUNDED)

        assertThat(provider.refundCreates).hasSize(1)
        assertThat(provider.gets + provider.refundGets + provider.refundListings).isEmpty()
        assertThat(orderStatus(paid)).isEqualTo("CANCELLED")
        assertThat(stockOf(paid)).isEqualTo(5)

        cleanup(paid)
    }

    @Test
    fun `after a 500 nothing is requested again, and only our refund found on the flow settles it`() {
        val paid = paidOrder()
        val command = refundCommand(paid)
        provider.nextRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = false)

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(refundRow(paid)["provider_request_state"]).isEqualTo("BLOCKED")
        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(refunds.reconcile(RefundReconcileCommand(paid.orderId, null)).outcome)
            .isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(provider.refundCreates).hasSize(1)
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")

        // The 500 had in fact refunded: the refund carries exactly our metadata.
        provider.injectRefund(ourRefund(paid, id = "pyr_after500", status = ProviderRefundStatus.SUCCEEDED))

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.REFUNDED)
        assertThat(provider.refundCreates).hasSize(1)
        assertThat(refundRow(paid)["external_refund_id"]).isEqualTo("pyr_after500")
        assertThat(stockOf(paid)).isEqualTo(5)

        cleanup(paid)
    }

    @Test
    fun `a re-send refused after a lost answer fails nothing and may be sent again`() {
        val paid = paidOrder()
        val command = refundCommand(paid)
        // The answer to the original request is lost; nothing was refunded.
        provider.nextRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(command)

        repeat(2) {
            provider.nextRefundAnswers += ProviderRefundCreateResult.Rejected("invalid_request_error")

            assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)

            assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
            assertThat(refundRow(paid)["provider_request_state"]).isEqualTo("RESENDABLE")
            assertThat(orderStatus(paid)).isEqualTo("REFUND_PENDING")
            assertThat(stockOf(paid)).isEqualTo(4)
        }

        // The provider answers again: the same key, one refund.
        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.REFUNDED)
        assertThat(provider.refundCreates.map { it.idempotencyKey }.distinct()).hasSize(1)
        assertThat(provider.refundCreates).hasSize(4)
        assertThat(provider.refundsOf(paid.flowId)).hasSize(1)
        assertThat(stockOf(paid)).isEqualTo(5)

        cleanup(paid)
    }

    @ParameterizedTest(name = "{0}")
    @ValueSource(strings = ["unauthorized", "forbidden"])
    fun `a re-send refused for the credentials stays unknown and is never sent again`(code: String) {
        val paid = paidOrder()
        val command = refundCommand(paid)
        // The answer to the original request is lost.
        provider.nextRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(command)
        provider.nextRefundAnswers += ProviderRefundCreateResult.Rejected(code, credentialsRefused = true)

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
        assertThat(refundRow(paid)["provider_request_state"]).isEqualTo("BLOCKED")

        // More requests from the customer and the operator only look; none is sent.
        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(refunds.reconcile(RefundReconcileCommand(paid.orderId, null)).outcome)
            .isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(provider.refundCreates).hasSize(2)
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
        assertThat(orderStatus(paid)).isEqualTo("REFUND_PENDING")
        assertThat(stockOf(paid)).isEqualTo(4)

        // The original had in fact refunded: a lookup still finds it.
        provider.injectRefund(ourRefund(paid, id = "pyr_beforeAuth", status = ProviderRefundStatus.SUCCEEDED))

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.REFUNDED)
        assertThat(provider.refundCreates).hasSize(2)
        assertThat(refundRow(paid)["external_refund_id"]).isEqualTo("pyr_beforeAuth")
        assertThat(stockOf(paid)).isEqualTo(5)

        cleanup(paid)
    }

    @Test
    fun `a refusal of the original request fails the refund and is not requested again`() {
        val paid = paidOrder()
        val command = refundCommand(paid)
        provider.nextRefundAnswers += ProviderRefundCreateResult.Rejected("invalid_request_error")

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.FAILED)

        assertThat(refundRow(paid)["status"]).isEqualTo("FAILED")
        assertThat(refundRow(paid)["provider_request_state"]).isEqualTo("BLOCKED")
        assertThat(orderStatus(paid)).isEqualTo("PENDING")
        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.FAILED)
        assertThat(provider.refundCreates).hasSize(1)

        cleanup(paid)
    }

    @Test
    fun `a refund list that cannot be read or is not complete sends nothing`() {
        val paid = paidOrder()
        val command = refundCommand(paid)
        provider.nextRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(command)

        provider.refundLookupAvailable = false
        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        provider.refundLookupAvailable = true
        provider.refundListOverride = ProviderRefundListResult.Found(emptyList(), hasMore = true)
        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)

        assertThat(provider.refundCreates).hasSize(1)
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
        assertThat(refundRow(paid)["provider_request_state"]).isEqualTo("RESENDABLE")

        cleanup(paid)
    }

    @Test
    fun `past 23 hours nothing is requested again, and time alone fails nothing`() {
        val paid = paidOrder()
        val command = refundCommand(paid)
        provider.nextRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(command)
        assertThat(refundRow(paid)["provider_request_state"]).isEqualTo("RESENDABLE")
        jdbcTemplate.update(
            "UPDATE refund_attempts SET provider_request_sent_at = CURRENT_TIMESTAMP(6) - INTERVAL 24 HOUR WHERE order_id = ?",
            paid.orderId
        )

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)

        assertThat(provider.refundCreates).hasSize(1)
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
        assertThat(orderStatus(paid)).isEqualTo("REFUND_PENDING")

        cleanup(paid)
    }

    @Test
    fun `two refunds of this attempt, or someone else's refund on the flow, stop everything`() {
        val paid = paidOrder()
        val command = refundCommand(paid)
        provider.lostRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(command)
        provider.injectRefund(ourRefund(paid, id = "pyr_twin", status = ProviderRefundStatus.SUCCEEDED))

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")

        // One of ours again, but also a dashboard refund that may have moved money.
        provider.tamperRefund("pyr_twin") { it.copy(refundAttemptId = null, requestKey = null) }
        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)

        assertThat(provider.refundCreates).hasSize(1)
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
        assertThat(refundRow(paid)["external_refund_id"]).isNull()
        assertThat(orderStatus(paid)).isEqualTo("REFUND_PENDING")

        cleanup(paid)
    }

    @Test
    fun `a found refund that fails a check changes nothing`() {
        listOf<(ScriptedRefund) -> ScriptedRefund>(
            { it.copy(amount = it.amount - 1) },
            { it.copy(paymentFlowId = "pfw_someone_else") },
            { it.copy(orderId = "0") },
            { it.copy(paymentAttemptId = "0") },
            { it.copy(requestKey = "ec-pr-from-another-database") },
            { it.copy(liveMode = true) }
        ).forEach { tamper ->
            provider.reset()
            val paid = paidOrder()
            val command = refundCommand(paid)
            provider.lostRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
            refunds.refund(command)
            // Still filed under this attempt (and this flow, for the listing), but wrong.
            val ours = provider.refundsOf(paid.flowId).single()
            provider.tamperRefund(ours.id) { tamper(it).copy(paymentFlowId = it.paymentFlowId) }
            if (tamper(ours).paymentFlowId != ours.paymentFlowId) {
                // A refund id recorded earlier and read back for another flow.
                jdbcTemplate.update("UPDATE refund_attempts SET external_refund_id = ? WHERE order_id = ?", ours.id, paid.orderId)
                provider.tamperRefund(ours.id) { tamper(it) }
            }

            assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
            assertThat(provider.refundCreates).hasSize(1)
            assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
            assertThat(orderStatus(paid)).isEqualTo("REFUND_PENDING")

            cleanup(paid)
        }
    }

    @Test
    fun `a created refund that fails a check is held and never requested again`() {
        val paid = paidOrder()
        val command = refundCommand(paid)
        provider.afterRefundCreated = { refund -> provider.tamperRefund(refund.id) { it.copy(liveMode = true) } }

        assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
        assertThat(refundRow(paid)["provider_request_state"]).isEqualTo("BLOCKED")
        provider.afterRefundCreated = {}
        refunds.refund(command)

        assertThat(provider.refundCreates).hasSize(1)
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")

        cleanup(paid)
    }

    @Test
    fun `a flow that no longer matches the charge, such as its currency, is not refunded`() {
        val paid = paidOrder()
        provider.tamper(paid.flowId) { it.copy(currency = "usd") }

        assertThat(refunds.refund(refundCommand(paid)).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)

        assertThat(provider.refundCreates).isEmpty()
        assertThat(refundRow(paid)["status"]).isEqualTo("PENDING")
        assertThat(refundRow(paid)["provider_request_state"]).isNull()
        assertThat(orderStatus(paid)).isEqualTo("REFUND_PENDING")

        cleanup(paid)
    }

    @Test
    fun `pending and requires_action are not refunds yet, and a later lookup by id settles them`() {
        listOf(ProviderRefundStatus.PENDING, ProviderRefundStatus.REQUIRES_ACTION).forEach { status ->
            provider.reset()
            val paid = paidOrder()
            val command = refundCommand(paid)
            provider.refundStatusOnCreate = status

            assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
            val refundId = provider.refundsOf(paid.flowId).single().id
            assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
            assertThat(refundRow(paid)["external_refund_id"]).isEqualTo(refundId)
            assertThat(orderStatus(paid)).isEqualTo("REFUND_PENDING")
            assertThat(stockOf(paid)).isEqualTo(4)

            provider.setRefundStatus(refundId, ProviderRefundStatus.SUCCEEDED)
            assertThat(refunds.refund(command).outcome).isEqualTo(RefundOutcome.REFUNDED)

            assertThat(provider.refundGets).containsExactly(refundId)
            assertThat(provider.refundCreates).hasSize(1)
            assertThat(stockOf(paid)).isEqualTo(5)

            cleanup(paid)
        }
    }

    @Test
    fun `a refund the provider reports failed or canceled puts the order back`() {
        val paid = paidOrder()
        provider.refundStatusOnCreate = ProviderRefundStatus.FAILED

        assertThat(refunds.refund(refundCommand(paid)).outcome).isEqualTo(RefundOutcome.FAILED)
        assertThat(refundRow(paid)["status"]).isEqualTo("FAILED")
        assertThat(orderStatus(paid)).isEqualTo("PENDING")
        assertThat(stockOf(paid)).isEqualTo(4)

        // An unresolved refund may fail too, but only on the refund object's word.
        provider.refundStatusOnCreate = ProviderRefundStatus.PENDING
        val second = refundCommand(paid)
        refunds.refund(second)
        val pending = provider.refundsOf(paid.flowId).single { it.status == ProviderRefundStatus.PENDING }
        assertThat(refundRow(paid)["status"]).isEqualTo("UNKNOWN")
        provider.setRefundStatus(pending.id, ProviderRefundStatus.CANCELED)

        assertThat(refunds.refund(second).outcome).isEqualTo(RefundOutcome.FAILED)
        assertThat(refundRow(paid)["status"]).isEqualTo("FAILED")
        assertThat(orderStatus(paid)).isEqualTo("PENDING")
        assertThat(stockOf(paid)).isEqualTo(4)

        cleanup(paid)
    }

    @Test
    fun `a second full refund is refused, and already_refunded is never read as success`() {
        val paid = paidOrder()
        assertThat(refunds.refund(refundCommand(paid)).outcome).isEqualTo(RefundOutcome.REFUNDED)
        assertThrows<RefundNotEligibleException> { refunds.refund(refundCommand(paid)) }
        assertThat(provider.refundCreates).hasSize(1)

        // Another order whose flow was refunded outside this application.
        val other = paidOrder()
        provider.injectRefund(
            ScriptedRefund(id = "pyr_dashboard", paymentFlowId = other.flowId, amount = 1_000, status = ProviderRefundStatus.SUCCEEDED)
        )

        assertThat(refunds.refund(refundCommand(other)).outcome).isEqualTo(RefundOutcome.PENDING_CONFIRMATION)
        assertThat(refundRow(other)["status"]).isEqualTo("UNKNOWN")
        assertThat(refundRow(other)["provider_request_state"]).isEqualTo("BLOCKED")
        assertThat(orderStatus(other)).isEqualTo("REFUND_PENDING")
        assertThat(stockOf(other)).isEqualTo(4)

        cleanup(paid)
        cleanup(other)
    }

    @Test
    fun `with PAY_JP not configured, a PAY_JP charge is never refunded through the mock gateway`() {
        val gateway = RecordingGateway()
        val mockOnly = RefundRouting(DefaultListableBeanFactory().getBeanProvider(PaymentFlowRefundService::class.java))
        val coordinator = RefundCoordinator(
            requestService = RefundRequestService(orderRepository, paymentAttemptRepository, refundAttemptRepository, mockOnly),
            reconcileService = reconcileService,
            resultService = resultService,
            finalizeService = finalizeService,
            refundAttemptRepository = refundAttemptRepository,
            paymentAttemptRepository = paymentAttemptRepository,
            orderRepository = orderRepository,
            paymentGateway = gateway,
            refundRouting = mockOnly
        )

        // A new refund is refused before the order is touched.
        val paid = paidOrder()
        assertThrows<RefundNotEligibleException> { coordinator.refund(refundCommand(paid)) }
        assertThat(orderStatus(paid)).isEqualTo("PENDING")
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM refund_attempts WHERE order_id = ?", Int::class.java, paid.orderId))
            .isZero()

        // A refund already under way stays as it is.
        provider.lostRefundAnswers += ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        refunds.refund(refundCommand(paid))
        val before = refundRow(paid)
        assertThat(coordinator.reconcile(RefundReconcileCommand(paid.orderId, null)).outcome)
            .isEqualTo(RefundOutcome.PENDING_CONFIRMATION)

        assertThat(gateway.refunds).isEmpty()
        assertThat(refundRow(paid)).isEqualTo(before)
        assertThat(orderStatus(paid)).isEqualTo("REFUND_PENDING")

        cleanup(paid)
    }

    // --- helpers -----------------------------------------------------------------

    private data class Paid(val userId: Long, val productId: Long, val orderId: Long, val flowId: String, val chargeId: Long)

    /** An order paid through the payment-flow checkout: T1, flow, server lookup, T2 / T3. */
    private fun paidOrder(stock: Int = 5, quantity: Int = 1): Paid {
        val userId = newUser()
        val productId = productRepository.create(
            Product(
                id = null,
                name = "payment-flow-refund-${UUID.randomUUID()}",
                price = 1_000L,
                stockQuantity = stock,
                imageUrl = null,
                description = null,
                active = true
            )
        )
        cartRepository.increment(userId, productId, quantity)
        val started = checkout.start(
            CheckoutCommand(
                userId = userId,
                shippingAddress = SHIPPING_ADDRESS,
                paymentMethodId = "payjp",
                idempotencyKey = "checkout-${UUID.randomUUID()}"
            )
        ) as PaymentFlowCheckout.AwaitingPayment
        val orderId = requireNotNull(started.order.id)
        provider.setStatus(started.paymentFlowId, PaymentFlowStatus.SUCCEEDED, amountReceived = 1_000L * quantity)
        val settled = checkout.refresh(userId, orderId) as PaymentFlowCheckout.Settled
        check(settled.result.outcome == CheckoutOutcome.PAID)
        val chargeId = requireNotNull(paymentAttemptRepository.findByOrderId(orderId)?.id)
        provider.gets.clear()
        return Paid(userId, productId, orderId, started.paymentFlowId, chargeId)
    }

    private fun refundCommand(paid: Paid) =
        RefundCommand(orderId = paid.orderId, userId = paid.userId, idempotencyKey = "refund-${UUID.randomUUID()}")

    /** A refund carrying exactly the metadata this application sends for the order's newest attempt. */
    private fun ourRefund(paid: Paid, id: String, status: ProviderRefundStatus): ScriptedRefund {
        val row = refundRow(paid)
        return ScriptedRefund(
            id = id,
            paymentFlowId = paid.flowId,
            amount = (row["amount_jpy"] as Number).toLong(),
            status = status,
            orderId = paid.orderId.toString(),
            paymentAttemptId = paid.chargeId.toString(),
            refundAttemptId = (row["id"] as Number).toString(),
            requestKey = row["provider_request_key"] as String
        )
    }

    private fun refundRow(paid: Paid): Map<String, Any?> = jdbcTemplate.queryForMap(
        "SELECT * FROM refund_attempts WHERE order_id = ? ORDER BY id DESC LIMIT 1",
        paid.orderId
    )

    private fun orderStatus(paid: Paid): String? =
        jdbcTemplate.queryForObject("SELECT status FROM orders WHERE id = ?", String::class.java, paid.orderId)

    private fun stockOf(paid: Paid): Int? =
        jdbcTemplate.queryForObject("SELECT stock_quantity FROM products WHERE id = ?", Int::class.java, paid.productId)

    private fun newUser(): Long {
        jdbcTemplate.update(
            "INSERT INTO users (email, password_hash, name, role) VALUES (?, 'x', 'Test', 'USER')",
            "payment-flow-refund-${UUID.randomUUID()}@example.test"
        )
        return requireNotNull(jdbcTemplate.queryForObject("SELECT LAST_INSERT_ID()", Long::class.java))
    }

    private fun cleanup(paid: Paid) {
        cartRepository.clear(paid.userId)
        jdbcTemplate.update("DELETE FROM refund_attempts WHERE order_id = ?", paid.orderId)
        jdbcTemplate.update("DELETE FROM payment_attempts WHERE order_id = ?", paid.orderId)
        jdbcTemplate.update("DELETE FROM order_items WHERE order_id = ?", paid.orderId)
        jdbcTemplate.update("DELETE FROM orders WHERE id = ?", paid.orderId)
        jdbcTemplate.update("DELETE FROM users WHERE id = ?", paid.userId)
        jdbcTemplate.update("DELETE FROM products WHERE id = ?", paid.productId)
    }

    /** Fails the test if anything is ever sent to it. */
    private class RecordingGateway : PaymentGateway {
        val refunds = CopyOnWriteArrayList<RefundPaymentRequest>()

        override fun charge(request: ChargePaymentRequest): ChargePaymentResult = error("not used")

        override fun refund(request: RefundPaymentRequest): RefundPaymentResult {
            refunds += request
            error("a PAY.JP charge reached the mock gateway")
        }
    }

    @TestConfiguration
    class Providers {
        @Bean
        @Primary
        fun scriptedPaymentFlowProvider() = ScriptedPaymentFlowProvider()

        /** Mock charges still refund through the gateway; PAY.JP ones never do. */
        @Bean
        fun mockGateway(): PaymentGateway = MockPaymentGateway()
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
