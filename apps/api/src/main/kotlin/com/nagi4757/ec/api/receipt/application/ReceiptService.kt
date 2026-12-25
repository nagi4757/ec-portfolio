package com.nagi4757.ec.api.receipt.application

import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.ApplicationException
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import com.nagi4757.ec.api.order.domain.model.Order
import com.nagi4757.ec.api.order.domain.model.OrderStatus
import com.nagi4757.ec.api.order.domain.repository.OrderRepository
import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentAttemptStatus
import com.nagi4757.ec.api.payment.domain.repository.PaymentAttemptRepository
import com.nagi4757.ec.api.receipt.domain.model.Receipt
import com.nagi4757.ec.api.receipt.domain.model.ReceiptLanguage
import com.nagi4757.ec.api.receipt.domain.model.ReceiptLine
import com.nagi4757.ec.api.receipt.domain.model.ReceiptRefund
import com.nagi4757.ec.api.refund.domain.model.RefundAttempt
import com.nagi4757.ec.api.refund.domain.model.RefundAttemptStatus
import com.nagi4757.ec.api.refund.domain.repository.RefundAttemptRepository
import org.slf4j.LoggerFactory
import org.springframework.stereotype.Service
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.ZonedDateTime
import java.util.concurrent.Semaphore
import java.util.concurrent.TimeUnit

/**
 * Receipts of paid orders (#229), made when their owner asks for one. Checkout and
 * refunds know nothing of them, so a storage failure never touches an order.
 *
 * [storage] is absent unless `app.receipt.storage` names one (ReceiptConfig): then no
 * order has a receipt and nothing more is read.
 */
@Service
class ReceiptService(
    private val orderRepository: OrderRepository,
    private val paymentAttemptRepository: PaymentAttemptRepository,
    private val refundAttemptRepository: RefundAttemptRepository,
    private val userRepository: UserRepository,
    private val renderer: ReceiptRenderer,
    private val storage: ReceiptStorage?
) {
    /** A PDF holds the fonts in memory while it is made, so only a few are made at once. */
    private val rendering = Semaphore(MAX_CONCURRENT_RENDERINGS)

    fun isAvailableFor(order: Order): Boolean = storage != null && settlementOf(order) != null

    /**
     * A link to the receipt of the caller's own order; another member's order is not
     * found. Repeating the request, also concurrently, leads to the same PDF.
     */
    fun issue(userId: Long, orderId: Long, language: ReceiptLanguage): ReceiptLink {
        val order = orderRepository.findByIdAndUserId(orderId, userId)
            ?: throw ResourceNotFoundException(ApiErrorCode.ORDER_NOT_FOUND)
        val store = storage ?: throw ApplicationException(ApiErrorCode.RECEIPT_NOT_AVAILABLE)
        val settlement = settlementOf(order) ?: throw ApplicationException(ApiErrorCode.RECEIPT_NOT_AVAILABLE)
        val member = userRepository.findById(userId) ?: throw ResourceNotFoundException(ApiErrorCode.USER_NOT_FOUND)
        val receipt = receiptOf(orderId, order, member.name, settlement)
        val key = ReceiptKey.of(receipt, language)
        return try {
            if (!store.exists(key)) {
                store.storeIfAbsent(key, render(receipt, language))
            }
            store.link(key, "receipt-demo-$orderId.pdf")
        } catch (e: ReceiptStorageException) {
            log.warn("The receipt of order {} was not issued ({})", orderId, e.message)
            throw ApplicationException(ApiErrorCode.RECEIPT_TEMPORARILY_UNAVAILABLE)
        }
    }

    private data class Settlement(val payment: PaymentAttempt, val refund: RefundAttempt?)

    /**
     * The charge and, once cancelled, the completed refund behind the order; null when
     * there is nothing to certify: never paid, a payment or a refund still unresolved,
     * or an order cancelled because its payment did not succeed.
     */
    private fun settlementOf(order: Order): Settlement? {
        val orderId = order.id ?: return null
        return when (order.status) {
            OrderStatus.PENDING, OrderStatus.PREPARING, OrderStatus.SHIPPED, OrderStatus.DELIVERED ->
                paymentAttemptRepository.findSuccessfulByOrderId(orderId)?.let { Settlement(it, refund = null) }
            OrderStatus.CANCELLED -> {
                val refund = refundAttemptRepository.findLatestByOrderId(orderId)
                    ?.takeIf { it.status == RefundAttemptStatus.REFUNDED } ?: return null
                paymentAttemptRepository.findById(refund.paymentAttemptId)
                    ?.takeIf { it.status == PaymentAttemptStatus.SUCCESS }
                    ?.let { Settlement(it, refund) }
            }
            OrderStatus.LEGACY_UNPAID, OrderStatus.PAYMENT_PENDING, OrderStatus.REFUND_PENDING -> null
        }
    }

    private fun receiptOf(orderId: Long, order: Order, memberName: String, settlement: Settlement) = Receipt(
        orderId = orderId,
        memberName = memberName,
        orderedAt = order.createdAt?.inJapan(),
        // Once the order left PAYMENT_PENDING no statement rewrites its settled attempt, so its last
        // update is when it settled; the same holds for a refund and REFUND_PENDING.
        paidAt = settlement.payment.updatedAt?.inJapan(),
        lines = order.items.map { ReceiptLine(it.name, it.price, it.quantity, it.lineAmount) },
        totalAmount = order.totalAmount,
        refund = settlement.refund?.let { ReceiptRefund(it.updatedAt?.inJapan(), it.amountJpy) }
    )

    private fun render(receipt: Receipt, language: ReceiptLanguage): ByteArray {
        if (!rendering.tryAcquire(RENDERING_WAIT_SECONDS, TimeUnit.SECONDS)) {
            throw ReceiptStorageException("too many receipts are being made")
        }
        try {
            return renderer.render(receipt, language)
        } finally {
            rendering.release()
        }
    }

    private companion object {
        val log = LoggerFactory.getLogger(ReceiptService::class.java)
        const val MAX_CONCURRENT_RENDERINGS = 2
        const val RENDERING_WAIT_SECONDS = 2L
        val JAPAN: ZoneId = ZoneId.of("Asia/Tokyo")

        /** The database writes its times in UTC (CURRENT_TIMESTAMP); a receipt shows Japan's date. */
        fun LocalDateTime.inJapan(): ZonedDateTime = atOffset(ZoneOffset.UTC).atZoneSameInstant(JAPAN)
    }
}
