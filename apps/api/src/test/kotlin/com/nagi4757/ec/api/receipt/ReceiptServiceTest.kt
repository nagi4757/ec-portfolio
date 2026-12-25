package com.nagi4757.ec.api.receipt

import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.ApplicationException
import com.nagi4757.ec.api.order.domain.model.Order
import com.nagi4757.ec.api.order.domain.model.OrderItem
import com.nagi4757.ec.api.order.domain.model.OrderStatus
import com.nagi4757.ec.api.order.domain.repository.OrderRepository
import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentAttemptStatus
import com.nagi4757.ec.api.payment.domain.repository.PaymentAttemptRepository
import com.nagi4757.ec.api.receipt.application.ReceiptLink
import com.nagi4757.ec.api.receipt.application.ReceiptRenderer
import com.nagi4757.ec.api.receipt.application.ReceiptService
import com.nagi4757.ec.api.receipt.application.ReceiptStorage
import com.nagi4757.ec.api.receipt.application.ReceiptStorageException
import com.nagi4757.ec.api.receipt.domain.model.Receipt
import com.nagi4757.ec.api.receipt.domain.model.ReceiptLanguage
import com.nagi4757.ec.api.refund.domain.model.RefundAttempt
import com.nagi4757.ec.api.refund.domain.model.RefundAttemptStatus
import com.nagi4757.ec.api.refund.domain.repository.RefundAttemptRepository
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.EnumSource
import org.mockito.Mockito.mock
import org.mockito.Mockito.verifyNoInteractions
import org.mockito.Mockito.`when`
import java.time.Instant
import java.time.LocalDateTime
import java.util.concurrent.ConcurrentHashMap

class ReceiptServiceTest {
    private val orders = mock(OrderRepository::class.java)
    private val payments = mock(PaymentAttemptRepository::class.java)
    private val refunds = mock(RefundAttemptRepository::class.java)
    private val users = mock(UserRepository::class.java)
    private val rendered = mutableListOf<Receipt>()
    private val renderer = ReceiptRenderer { receipt, _ -> rendered += receipt; byteArrayOf(1) }
    private val storage = MemoryStorage()
    private val service = ReceiptService(orders, payments, refunds, users, renderer, storage)
    private val settledAt = LocalDateTime.of(2026, 12, 23, 15, 30)

    private fun order(status: OrderStatus): Order {
        val order = Order(
            id = ORDER, userId = OWNER, status = status, totalAmount = 3_000, createdAt = settledAt.minusMinutes(1),
            items = listOf(OrderItem(1, ORDER, 9, "注文時の商品名", 1_500, 2, 3_000))
        )
        `when`(orders.findByIdAndUserId(ORDER, OWNER)).thenReturn(order)
        `when`(users.findById(OWNER)).thenReturn(User(OWNER, "member@example.test", null, "会員", UserRole.USER))
        return order
    }

    private fun payment(status: PaymentAttemptStatus = PaymentAttemptStatus.SUCCESS) = PaymentAttempt(
        id = 5, idempotencyKey = "k", requestFingerprint = "a".repeat(64), amountJpy = 3_000, status = status,
        externalPaymentId = "pay", orderId = ORDER, createdAt = settledAt, updatedAt = settledAt
    )

    private fun paid() {
        `when`(payments.findSuccessfulByOrderId(ORDER)).thenReturn(payment())
        `when`(payments.findById(5)).thenReturn(payment())
    }

    private fun refunded(status: RefundAttemptStatus) {
        `when`(refunds.findLatestByOrderId(ORDER)).thenReturn(
            RefundAttempt(
                id = 7, idempotencyKey = "r", requestFingerprint = "b".repeat(64), orderId = ORDER, paymentAttemptId = 5, amountJpy = 3_000,
                status = status, externalRefundId = "ref", orderStatusBefore = OrderStatus.PENDING, createdAt = settledAt, updatedAt = settledAt.plusHours(1)
            )
        )
    }

    private fun issue() = service.issue(OWNER, ORDER, ReceiptLanguage.JA)

    private fun refusal(block: () -> Unit): ApiErrorCode = assertThrows<ApplicationException> { block() }.errorCode

    @ParameterizedTest
    @EnumSource(OrderStatus::class, names = ["PENDING", "PREPARING", "SHIPPED", "DELIVERED"])
    fun `a paid order has a receipt with the stored lines and the times in Japan`(status: OrderStatus) {
        val order = order(status)
        paid()

        assertThat(service.isAvailableFor(order)).isTrue()
        issue()

        val receipt = rendered.single()
        assertThat(receipt.memberName).isEqualTo("会員")
        assertThat(receipt.lines.single().name).isEqualTo("注文時の商品名")
        assertThat(receipt.paidAt.toString()).isEqualTo("2026-12-24T00:30+09:00[Asia/Tokyo]")
        assertThat(receipt.refund).isNull()
    }

    @Test
    fun `an order cancelled by a completed refund has a receipt that says so, at a key of its own`() {
        order(OrderStatus.PENDING)
        paid()
        issue()
        val order = order(OrderStatus.CANCELLED)
        refunded(RefundAttemptStatus.REFUNDED)

        assertThat(service.isAvailableFor(order)).isTrue()
        issue()

        assertThat(rendered.last().refund?.amount).isEqualTo(3_000)
        assertThat(rendered.last().refund?.refundedAt.toString()).startsWith("2026-12-24T01:30+09:00")
        assertThat(storage.stored).hasSize(2)
    }

    @ParameterizedTest
    @EnumSource(OrderStatus::class, names = ["LEGACY_UNPAID", "PAYMENT_PENDING", "REFUND_PENDING", "CANCELLED"])
    fun `an order never paid, or with an unresolved payment or refund, has none`(status: OrderStatus) {
        val order = order(status)
        paid()
        refunded(RefundAttemptStatus.UNKNOWN)

        assertThat(service.isAvailableFor(order)).isFalse()
        assertThat(refusal { issue() }).isEqualTo(ApiErrorCode.RECEIPT_NOT_AVAILABLE)
        assertThat(rendered).isEmpty()
    }

    @Test
    fun `a paid status without a recorded charge has none`() {
        assertThat(service.isAvailableFor(order(OrderStatus.PENDING))).isFalse()
    }

    @Test
    fun `another member's order is not found, and nothing is made`() {
        order(OrderStatus.PENDING)
        paid()

        assertThat(refusal { service.issue(OWNER + 1, ORDER, ReceiptLanguage.JA) }).isEqualTo(ApiErrorCode.ORDER_NOT_FOUND)
        assertThat(storage.stored).isEmpty()
    }

    @Test
    fun `without a storage no order has a receipt and the payment is not even read`() {
        val order = order(OrderStatus.PENDING)
        val off = ReceiptService(orders, payments, refunds, users, renderer, storage = null)

        assertThat(off.isAvailableFor(order)).isFalse()
        assertThat(refusal { off.issue(OWNER, ORDER, ReceiptLanguage.JA) }).isEqualTo(ApiErrorCode.RECEIPT_NOT_AVAILABLE)
        verifyNoInteractions(payments, refunds)
    }

    @Test
    fun `repeating a request makes the PDF once, and each language has its own`() {
        order(OrderStatus.PENDING)
        paid()

        val first = issue()
        assertThat(issue().url).isEqualTo(first.url)
        assertThat(rendered).hasSize(1)

        service.issue(OWNER, ORDER, ReceiptLanguage.KO)
        assertThat(storage.stored.keys).hasSize(2).allMatch { Regex("receipts/v1/$ORDER/(ja|ko)-[0-9a-f]{64}\\.pdf").matches(it) }
    }

    @Test
    fun `any storage failure answers temporarily unavailable`() {
        order(OrderStatus.PENDING)
        paid()
        listOf("exists", "store", "link").forEach { step ->
            storage.stored.clear()
            storage.failing = step
            assertThat(refusal { issue() }).describedAs(step).isEqualTo(ApiErrorCode.RECEIPT_TEMPORARILY_UNAVAILABLE)
        }
    }

    private class MemoryStorage : ReceiptStorage {
        val stored = ConcurrentHashMap<String, ByteArray>()
        var failing: String? = null

        private fun answer(step: String) {
            if (failing == step) throw ReceiptStorageException("$step failed: AccessDenied")
        }

        override fun exists(key: String): Boolean { answer("exists"); return stored.containsKey(key) }
        override fun storeIfAbsent(key: String, pdf: ByteArray) { answer("store"); stored.putIfAbsent(key, pdf) }
        override fun link(key: String, fileName: String): ReceiptLink { answer("link"); return ReceiptLink("https://storage.test/$key?$fileName", Instant.MAX) }
    }

    private companion object {
        const val ORDER = 42L
        const val OWNER = 3L
    }
}
